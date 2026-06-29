"""Translation worker for processing chapters."""

import os
import re
import json
import queue
import threading
import pypandoc
from PySide6.QtCore import QObject, Signal
from openai import OpenAI
from bs4 import BeautifulSoup

from ..providers import PROVIDERS
from .context_manager import ContextManager
from .context_filter import ContextFilter
from .prompts import (
    ROLE,
    ENCODING,
    STYLE,
    STRUCTURAL_PRESERVATION,
    CHARACTER_INSTRUCTION,
    PLACES_INSTRUCTION,
    TERMS_INSTRUCTION,
    NOTES_DETAILED_INSTRUCTION,
    NOTES_MANAGEMENT_INSTRUCTION,
    NOTES_REMINDER,
    BASE_INSTRUCTION,
    ENDING_INSTRUCTION,
    TOC_INSTRUCTION
)
from ..utils.token_counter import num_tokens_from_string, split_chapter


class TranslationWorker(QObject):
    """Worker thread for translating chapters."""

    _toc_file_lock = threading.Lock()

    update_progress = Signal(str, int, str)
    finished = Signal(int)
    characters_updated = Signal()
    places_updated = Signal()
    terms_updated = Signal()
    notes_updated = Signal()
    raw_json_updated = Signal(str)
    status_updated = Signal(int, int, int, int)
    chapter_completed = Signal(int)
    toc_entry_translated = Signal(int, str, str)  # chapter_number, original, translated

    def __init__(self, output_folder, model, max_tokens_per_chunk,
                 send_previous, previous_chapters, send_previous_chunks, worker_id,
                 context_mode, notes_mode, epub_name, chapter_queue, all_chapters,
                 temperature, max_tokens, frequency_penalty, top_p=1.0, top_k=0, timeout=60.0,
                 providers_list=None, api_key="", epub_book=None, endpoint_config=None,
                 retries_per_provider=1, embedding_config=None,
                 toc_map=None, previous_toc_count=10,
                 reasoning_config=None, log_requests=False, loosen_restrictions=True):
        super().__init__()
        self.output_folder = output_folder

        # Create xhtml subfolder
        self.xhtml_folder = os.path.join(output_folder, "xhtml")
        os.makedirs(self.xhtml_folder, exist_ok=True)
        self.model = model
        self.max_tokens_per_chunk = max_tokens_per_chunk
        self.send_previous = send_previous
        self.previous_chapters = previous_chapters
        self.send_previous_chunks = send_previous_chunks
        self.worker_id = worker_id
        self._is_running = True
        self.context_mode = context_mode
        self.notes_mode = notes_mode
        self.epub_name = epub_name
        self.chapter_queue = chapter_queue
        self.all_chapters = all_chapters
        self.epub_book = epub_book

        self.temperature = temperature
        self.max_tokens = max_tokens
        self.frequency_penalty = frequency_penalty
        self.top_p = top_p
        self.top_k = top_k
        self.timeout = timeout
        self.retries_per_provider = retries_per_provider

        # Reasoning configuration
        self.reasoning_config = reasoning_config or {
            'enabled': False,
            'effort': 'medium',
            'max_tokens': 0,
            'exclude': False,
        }
        self.log_requests = log_requests
        # When True, translations without the completion sentinel are accepted
        # and fence/anchor matching decides completeness. When False, the
        # sentinel must be present or the response is rejected and retried.
        self.loosen_restrictions = loosen_restrictions

        # Endpoint configuration
        openrouter = PROVIDERS['openrouter']
        self.endpoint_config = endpoint_config or {
            'endpoint_type': 'openrouter',
            'base_url': openrouter.default_base_url,
            'api_key': api_key
        }

        if providers_list and len(providers_list) > 0:
            self.providers = providers_list
        else:
            self.providers = list(openrouter.default_provider_order)

        # Initialize context manager
        self.context_manager = ContextManager(
            output_folder, epub_name, context_mode, notes_mode
        )

        # Initialize context filtering support
        self.embedding_config = embedding_config or {'enabled': False}
        self._context_filter = None

        if self.embedding_config.get('enabled', False) and context_mode:
            self._setup_context_filter()

        self.previous_chapter_pairs = []

        # Inline TOC translation
        self.toc_map = toc_map or {}  # {chapter_number: [{"original": title, "href": href}, ...]}
        self.previous_toc_count = previous_toc_count
        self.toc_translations = {}  # {chapter_number: [{"original": ..., "translated": ...}, ...]}
        self._load_existing_toc_translations()

    def _load_existing_toc_translations(self):
        """Load existing TOC translations from disk for previous TOC context."""
        toc_path = os.path.join(self.output_folder, "context", f"{self.epub_name}_toc.json")
        if os.path.exists(toc_path):
            try:
                with open(toc_path, 'r', encoding='utf-8') as f:
                    self.toc_translations = json.load(f)
                    # Keys are strings from JSON, convert to int
                    self.toc_translations = {int(k): v for k, v in self.toc_translations.items()}
            except Exception as e:
                self.update_progress.emit(
                    f"⚠️ Warning: Could not load TOC translations: {e}\n",
                    self.worker_id, "orange"
                )
                self.toc_translations = {}

    def _save_toc_translations(self):
        """Save TOC translations to disk (read-merge-write with lock for multi-worker safety)."""
        context_folder = os.path.join(self.output_folder, "context")
        os.makedirs(context_folder, exist_ok=True)
        toc_path = os.path.join(context_folder, f"{self.epub_name}_toc.json")

        with TranslationWorker._toc_file_lock:
            # Read existing file to merge (another worker may have written)
            existing = {}
            if os.path.exists(toc_path):
                try:
                    with open(toc_path, 'r', encoding='utf-8') as f:
                        existing = {int(k): v for k, v in json.load(f).items()}
                except Exception as e:
                    self.update_progress.emit(
                        f"⚠️ Warning: Could not read existing TOC file: {e}\n",
                        self.worker_id, "orange"
                    )

            # Merge: this worker's translations take priority for its chapters
            existing.update(self.toc_translations)

            with open(toc_path, 'w', encoding='utf-8') as f:
                json.dump(existing, f, ensure_ascii=False, indent=2)

    def _get_previous_toc_entries(self, current_chapter_number):
        """Get the last N translated TOC entries before the current chapter for consistency."""
        if self.previous_toc_count <= 0:
            return []
        previous_entries = []
        # Collect from all chapters before current, sorted by chapter number
        for ch_num in sorted(self.toc_translations.keys()):
            if ch_num >= current_chapter_number:
                break
            for entry in self.toc_translations[ch_num]:
                previous_entries.append(entry)
        # Return only the last N
        return previous_entries[-self.previous_toc_count:]

    def stop(self):
        """Stop the worker."""
        self._is_running = False

    def _setup_context_filter(self):
        self._context_filter = ContextFilter()
        filter_chars = self.embedding_config.get('filter_characters', False)
        filter_places = self.embedding_config.get('filter_places', True)
        filter_terms = self.embedding_config.get('filter_terms', True)

        self.context_manager.set_context_filter(
            self._context_filter,
            enabled=True,
            filter_characters=filter_chars,
            filter_places=filter_places,
            filter_terms=filter_terms
        )

        filter_types = []
        if filter_chars:
            filter_types.append("chars")
        if filter_places:
            filter_types.append("places")
        if filter_terms:
            filter_types.append("terms")

        types_str = ", ".join(filter_types) if filter_types else "none"
        self.update_progress.emit(
            f"✅ Context filtering enabled for: {types_str}\n",
            self.worker_id, "green"
        )

    def run(self):
        """Main worker loop."""
        try:
            while self._is_running and not self.chapter_queue.empty():
                try:
                    chapter_number, chapter = self.chapter_queue.get_nowait()
                except queue.Empty:
                    break

                self.translate_chapter(chapter_number, chapter)
                self.chapter_queue.task_done()

            self.finished.emit(self.worker_id)
        except Exception as e:
            self.update_progress.emit(f"Error: {str(e)}", self.worker_id, "red")
            self.finished.emit(self.worker_id)

    def load_previous_chapters(self, chapter_number):
        """Load previous chapters for context."""
        self.previous_chapter_pairs = []
        if not self.send_previous or self.previous_chapters <= 0:
            return

        start_chapter = max(1, chapter_number - self.previous_chapters)
        for i in range(start_chapter, chapter_number):
            if i >= 1 and i <= len(self.all_chapters):
                original_chapter = self.all_chapters[i - 1]

                # Preprocess to convert SVG images to regular img tags
                original_chapter = self._preprocess_svg_images(original_chapter)

                # Convert to markdown for consistency
                try:
                    original_markdown = pypandoc.convert_text(
                        original_chapter,
                        'markdown',
                        format='html',
                        extra_args=['--wrap=preserve', '--eol=lf']
                    )
                except Exception as e:
                    self.update_progress.emit(
                        f"⚠️ Pandoc failed converting previous chapter {i}: {e}\n",
                        self.worker_id, "orange"
                    )
                    continue

                # Load translated XHTML instead of DOCX
                translated_file = os.path.join(self.xhtml_folder, f"{i}.xhtml")
                if os.path.exists(translated_file):
                    try:
                        with open(translated_file, 'r', encoding='utf-8') as f:
                            translated_xhtml = f.read()

                        # Preprocess to convert SVG images to regular img tags
                        translated_xhtml = self._preprocess_svg_images(translated_xhtml)

                        # Convert to markdown for context
                        translated_markdown = pypandoc.convert_text(
                            translated_xhtml,
                            'markdown',
                            format='html',
                            extra_args=['--wrap=preserve', '--eol=lf']
                        )

                        self.previous_chapter_pairs.append({
                            'chapter_number': i,
                            'original': original_markdown.strip(),
                            'translated': translated_markdown.strip()
                        })

                        self.update_progress.emit(
                            f"✓ Loaded previous chapter {i} for context\n",
                            self.worker_id,
                            "green"
                        )
                    except Exception as e:
                        self.update_progress.emit(
                            f"⚠ Error reading previous chapter {i}: {str(e)}\n",
                            self.worker_id,
                            "orange"
                        )

        if self.previous_chapter_pairs:
            self.update_progress.emit(
                f"📚 Using {len(self.previous_chapter_pairs)} previous chapters for context\n",
                self.worker_id,
                "blue"
            )

    def _preprocess_svg_images(self, xhtml_content):
        """
        Preprocess XHTML to convert SVG elements with embedded images to regular img tags.

        This prevents pandoc from converting images to base64-encoded data URLs in markdown.
        Instead, SVG images are converted to simple <img> tags that reference the actual image files.

        Handles:
        - SVG with single embedded image -> converts to <img>
        - SVG with multiple embedded images -> converts to multiple <img> tags
        - SVG with actual vector graphics (no <image> tags) -> leaves unchanged
        - Regular <img> tags -> leaves unchanged
        """
        soup = BeautifulSoup(xhtml_content, 'xml')

        # Find all SVG elements
        for svg in soup.find_all('svg'):
            # Look for image elements inside the SVG (could be multiple)
            image_elems = svg.find_all('image')

            # Only process SVGs that contain embedded images
            if image_elems:
                # Use empty alt text to avoid pandoc creating figure/figcaption
                # (the desc URLs are just source credits, not useful for readers)
                alt_text = ''

                # If there's only one image, replace with a single img tag
                if len(image_elems) == 1:
                    image_elem = image_elems[0]
                    if image_elem.get('xlink:href'):
                        image_src = image_elem['xlink:href']

                        # Create a new img tag with empty alt to prevent figcaption
                        img_tag = soup.new_tag('img', src=image_src, alt=alt_text)

                        # Extract width/height if present for better sizing control
                        width = image_elem.get('width')
                        height = image_elem.get('height')
                        if width and height:
                            # Add as style to maintain aspect ratio with CSS max-width
                            img_tag['style'] = f'max-width: 100%; height: auto;'

                        # Replace the SVG with the img tag
                        svg.replace_with(img_tag)

                # If there are multiple images, replace with a div containing multiple img tags
                else:
                    container = soup.new_tag('div')
                    for image_elem in image_elems:
                        if image_elem.get('xlink:href'):
                            image_src = image_elem['xlink:href']
                            img_tag = soup.new_tag('img', src=image_src, alt=alt_text)
                            img_tag['style'] = 'max-width: 100%; height: auto;'
                            container.append(img_tag)

                    if container.contents:  # Only replace if we created any img tags
                        svg.replace_with(container)

        return str(soup)

    def translate_chapter(self, chapter_number, chapter):
        """Translate a single chapter."""
        self.load_previous_chapters(chapter_number)

        # Preprocess to convert SVG images to regular img tags
        chapter = self._preprocess_svg_images(chapter)

        # Convert XHTML to Markdown using pypandoc
        try:
            chapter_markdown = pypandoc.convert_text(
                chapter,
                'markdown',
                format='html',
                extra_args=['--wrap=preserve', '--eol=lf']
            )
        except Exception as e:
            import traceback
            self.update_progress.emit(
                f"❌ Pandoc conversion failed for chapter {chapter_number}: {e}\n{traceback.format_exc()}",
                self.worker_id, "red"
            )
            return

        chunks = split_chapter(chapter_markdown, max_tokens=self.max_tokens_per_chunk)
        total_chunks = len(chunks)
        english_translation_chunks = []
        all_chunks_successful = True

        self.status_updated.emit(self.worker_id, chapter_number, 0, total_chunks)

        current_chapter_chunks = []
        current_chapter_translations = []

        for i, chunk in enumerate(chunks, start=1):
            if not self._is_running:
                all_chunks_successful = False
                break

            self.status_updated.emit(self.worker_id, chapter_number, i, total_chunks)

            chunk_tokens = num_tokens_from_string(chunk, 'cl100k_base')
            self.update_progress.emit(
                f"\n--- Translating Chapter {chapter_number}, Chunk {i}/{total_chunks} ({chunk_tokens} tokens) ---\n",
                self.worker_id,
                "black"
            )

            english_translation_chunk = self.translate_chunk(chunk, current_chapter_chunks, current_chapter_translations,
                                                    chapter_number=chapter_number, chunk_index=i)

            if english_translation_chunk is None:
                all_chunks_successful = False
                break

            english_translation_chunks.append(english_translation_chunk)

            if self.send_previous_chunks:
                current_chapter_chunks.append(chunk)
                current_chapter_translations.append(english_translation_chunk)

        if all_chunks_successful and self._is_running and len(english_translation_chunks) == len(chunks):
            self.status_updated.emit(self.worker_id, chapter_number, total_chunks, total_chunks)

            self.create_xhtml_chapter(chapter_number, english_translation_chunks, chapter)

            # Save TOC translations to disk if any were collected
            if chapter_number in self.toc_translations:
                self._save_toc_translations()

            self.update_progress.emit(
                f"\n\n✅ Chapter {chapter_number} completed successfully!\n",
                self.worker_id,
                "green"
            )

            self.chapter_completed.emit(chapter_number)
        else:
            self.update_progress.emit(
                f"\n\n❌ Chapter {chapter_number} translation failed or incomplete. File not created.\n",
                self.worker_id,
                "red"
            )

    def _preserve_blank_lines(self, text):
        """
        Preserve multiple consecutive blank lines by inserting &nbsp; on empty lines.

        Pandoc collapses runs of blank lines into a single paragraph break.
        To preserve multiple blank paragraphs, we need to insert non-breaking spaces.

        This matches the behavior of your HTML-to-markdown converter where:
        - Single \n = line break within paragraph
        - Double \n\n = new paragraph
        - Triple+ \n\n\n = blank paragraphs between content
        """
        import re

        # Find sequences of 3+ newlines (which means 2+ blank lines)
        # and insert &nbsp; on the empty lines to force blank paragraphs
        def replace_blank_lines(match):
            newline_count = len(match.group(0))
            # First \n\n creates paragraph break, rest need &nbsp; markers
            # Each additional pair of \n\n should become a blank paragraph
            blank_paragraphs_needed = (newline_count - 2) // 2
            return '\n\n' + ('\n\n&nbsp;\n\n' * blank_paragraphs_needed)

        # Replace runs of 3 or more newlines
        text = re.sub(r'\n{3,}', replace_blank_lines, text)
        return text

    def _escape_non_html_angle_brackets(self, text):
        """
        Replace angle-bracket patterns that aren't valid HTML/Markdown tags
        with 〈〉 so pypandoc doesn't swallow them.

        Japanese novels use 〈〉 for titles/skills (e.g. 〈転生者〉) but the LLM
        sometimes translates them as <Reincarnator> which becomes an invisible
        HTML element.
        """
        import re

        # Known HTML tags that should be preserved (lowercase)
        html_tags = {
            'a', 'abbr', 'b', 'blockquote', 'br', 'code', 'dd', 'del', 'div',
            'dl', 'dt', 'em', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'i',
            'img', 'ins', 'li', 'ol', 'p', 'pre', 'q', 'rp', 'rt', 'ruby',
            's', 'small', 'span', 'strong', 'sub', 'sup', 'table', 'tbody',
            'td', 'th', 'thead', 'tr', 'u', 'ul',
        }

        def replace_tag(match):
            full = match.group(0)
            closing = match.group(1) or ''
            tag_name = match.group(2).lower()
            if tag_name in html_tags:
                return full  # keep real HTML tags
            # Replace with fullwidth angle brackets
            return '〈' + closing + match.group(2) + (match.group(3) or '') + '〉'

        # Match <tag>, </tag>, <tag attr="...">, but not already-escaped &lt;
        text = re.sub(r'<(/?)(\w+)([^>]*)>', replace_tag, text)
        return text

    def create_xhtml_chapter(self, chapter_number, english_translation_chunks, original_xhtml):
        """Create XHTML file from translated markdown."""
        try:
            # Combine all translated chunks
            full_translation = '\n\n'.join(english_translation_chunks)

            # Preserve multiple consecutive blank lines
            full_translation = self._preserve_blank_lines(full_translation)

            # Escape non-HTML angle brackets (e.g. <Reincarnator> from translated 〈転生者〉)
            # so pypandoc doesn't swallow them as HTML tags
            full_translation = self._escape_non_html_angle_brackets(full_translation)

            # Replace --- horizontal rules with *** to prevent Pandoc from
            # interpreting them as YAML front matter delimiters
            full_translation = re.sub(r'^---+\s*$', '***', full_translation, flags=re.MULTILINE)

            # Convert markdown → XHTML using pypandoc
            xhtml_body = pypandoc.convert_text(
                full_translation,
                'html',
                format='markdown',
                extra_args=['--wrap=preserve', '--eol=lf']
            )

            # Parse original XHTML to extract structure using XML parser
            from bs4 import XMLParsedAsHTMLWarning
            import warnings
            warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
            
            soup = BeautifulSoup(original_xhtml, 'xml')

            # Replace body content with translated content
            body = soup.find('body')
            if body:
                body.clear()
                # Parse translated content with HTML parser (not XML) because pandoc generates multiple root elements
                translated_soup = BeautifulSoup(xhtml_body, 'html.parser')

                # Extract content from the translated HTML body
                translated_body = translated_soup.find('body')
                if translated_body:
                    for child in list(translated_body.children):
                        body.append(child)
                else:
                    # If no body tag, just append the content
                    for child in list(translated_soup.children):
                        body.append(child)

            # Update language attributes from source language to English
            html_tag = soup.find('html')
            if html_tag:
                if html_tag.get('xml:lang'):
                    html_tag['xml:lang'] = 'en'
                if html_tag.get('lang'):
                    html_tag['lang'] = 'en'

            # Save to file with proper XML declaration
            output_file = os.path.join(self.xhtml_folder, f"{chapter_number}.xhtml")
            with open(output_file, 'w', encoding='utf-8') as f:
                # Write with XML declaration
                f.write(str(soup))

            self.update_progress.emit(
                f"✅ Created XHTML file: {output_file}\n",
                self.worker_id, "green"
            )

        except Exception as e:
            import traceback
            self.update_progress.emit(
                f"❌ Error creating XHTML for chapter {chapter_number}: {str(e)}\n{traceback.format_exc()}",
                self.worker_id, "red"
            )

    @staticmethod
    def _xml_unescape(text):
        """Decode the XML entities the model is asked to emit in tag text."""
        return (text.replace('&lt;', '<').replace('&gt;', '>')
                    .replace('&quot;', '"').replace('&apos;', "'")
                    .replace('&amp;', '&'))

    @classmethod
    def _xml_field(cls, block, tag):
        """First <tag>...</tag> text inside block, unescaped (or '')."""
        m = re.search(rf'<{tag}\b[^>]*>(.*?)</{tag}>', block, re.DOTALL)
        return cls._xml_unescape(m.group(1).strip()) if m else ''

    @staticmethod
    def _xml_blocks(text, tag):
        """Inner text of every <tag>...</tag> in text (repeated entries)."""
        return re.findall(rf'<{tag}\b[^>]*>(.*?)</{tag}>', text, re.DOTALL)

    def _parse_xml_metadata(self, meta_text):
        """Parse the <metadata> XML body into the same dict shape JSON produced.

        Regex-based and tolerant: a missing field becomes '' / [] rather than
        an error, so a single malformed entry never discards the whole response.
        A section key is only added when its wrapper tag is present, matching the
        old behavior where absent keys skipped the corresponding update.
        """
        metadata = {}

        if re.search(r'<named_persons\b', meta_text):
            persons = []
            for blk in self._xml_blocks(meta_text, 'person'):
                original = self._xml_field(blk, 'original')
                first_name = self._xml_field(blk, 'first_name')
                if not original and not first_name:
                    continue
                mid = re.search(r'<middle_names\b[^>]*>(.*?)</middle_names>', blk, re.DOTALL)
                middle_names = (
                    [self._xml_unescape(m.strip())
                     for m in self._xml_blocks(mid.group(1), 'middle_name') if m.strip()]
                    if mid else []
                )
                persons.append({
                    'original': original,
                    'first_name': first_name,
                    'middle_names': middle_names,
                    'last_name': self._xml_field(blk, 'last_name'),
                    'gender': self._xml_field(blk, 'gender') or 'not_clear',
                })
            metadata['named_persons'] = persons

        if re.search(r'<places\b', meta_text):
            metadata['places'] = [
                {'original': o, 'translated': t}
                for blk in self._xml_blocks(meta_text, 'place')
                for o, t in [(self._xml_field(blk, 'original'), self._xml_field(blk, 'translated'))]
                if o and t
            ]

        if re.search(r'<terms\b', meta_text):
            terms = []
            for blk in self._xml_blocks(meta_text, 'term'):
                o, t = self._xml_field(blk, 'original'), self._xml_field(blk, 'translated')
                if o and t:
                    terms.append({
                        'original': o,
                        'translated': t,
                        'category': self._xml_field(blk, 'category') or 'other',
                    })
            metadata['terms'] = terms

        if re.search(r'<notes\b', meta_text):
            notes = []
            for blk in self._xml_blocks(meta_text, 'note'):
                key = self._xml_field(blk, 'key')
                if key:
                    notes.append({
                        'action': self._xml_field(blk, 'action') or 'add',
                        'key': key,
                        'note': self._xml_field(blk, 'text'),
                    })
            metadata['notes'] = notes

        if re.search(r'<toc_entries\b', meta_text):
            metadata['toc_entries'] = [
                {'original': o, 'translated': t}
                for blk in self._xml_blocks(meta_text, 'toc_entry')
                for o, t in [(self._xml_field(blk, 'original'), self._xml_field(blk, 'translated'))]
                if o and t
            ]

        return metadata

    def extract_response_data(self, response_text):
        """Extract translation and metadata from the model response.

        Expected format:
            <metadata>
              <named_persons><person>...</person></named_persons>
              ...
            </metadata>
            (translated markdown, ending with the completion sentinel)

        The translation is the response text with the <metadata> block removed.
        The completion sentinel (::: {.epub-translate-complete}) at the end of
        the translation confirms the model finished; its absence is handled by
        the caller (loosen_restrictions setting + fence/anchor validation).
        """
        result = {}

        # Extract <metadata> block
        meta_match = re.search(
            r'<metadata>(.*?)</metadata>', response_text, re.DOTALL
        )
        if meta_match:
            meta_text = meta_match.group(1).strip()
            try:
                result.update(self._parse_xml_metadata(meta_text))
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.update_progress.emit(
                    f"\nMetadata XML Parse Error: {str(e)}\n", self.worker_id, "red"
                )

        # Translation = response text with the <metadata> block removed.
        if meta_match:
            translation = (response_text[:meta_match.start()]
                           + response_text[meta_match.end():]).strip()
        else:
            translation = response_text.strip()

        # If strict mode, require the sentinel; lenient accepts either way and
        # lets the downstream fence/anchor validation decide completeness.
        if translation:
            has_sentinel = self._TRANSLATE_SENTINEL in translation
            if not self.loosen_restrictions and not has_sentinel:
                self.update_progress.emit(
                    "\n⚠️ Response missing completion sentinel, treating as incomplete...\n",
                    self.worker_id, "orange"
                )
            else:
                result['translation'] = translation

        return result if 'translation' in result else None

    # Pandoc attribute blocks like {#id .class} — IDs are link anchors and must
    # survive translation byte-for-byte. Requires # or . right after { to avoid
    # matching literal braces in prose.
    _ATTR_BLOCK_RE = re.compile(r'\{[#.][^{}\n]*\}')

    # Inline class-only spans like [Contents]{.gfont1} or [text]{.em-sesame}:
    # bracketed text immediately followed by a class attribute block (no #id
    # anchor). These wrap translatable content and the cosmetic wrapper may be
    # kept or dropped by the model without harm, so they must be excluded from the
    # attribute-block tally. (.tcy spans are unwrapped upstream in translate_chunk
    # and never reach here.) They are NOT navigation anchors. Link/header blocks
    # (preceded by ")" not "]") and inline #id spans are intentionally left in to
    # stay enforced. The content class excludes "[" so that in a nested span
    # ([..[..]{.cls}]{.line-break-loose1}) the INNER span matches first;
    # _mask_inline_spans then iterates to peel the outer one.
    _INLINE_SPAN_RE = re.compile(r'\[[^\[\]\n]*\]\{\.[^{}\n#]*\}')

    # Completion sentinel appended to every chunk before sending. The model
    # preserves it as a structural marker; its presence in the response confirms
    # the translation is complete. Stripped from the final output after
    # validation. Also acts as a natural endpoint that discourages the model
    # from inventing extra closing fences.
    _TRANSLATE_SENTINEL = '::: {.epub-translate-complete}'

    # Tate-chu-yoko inline spans: [text]{.tcy} (optional whitespace in the attr
    # block). .tcy only rotates short digit/punct runs upright in *vertical*
    # Japanese layout — invisible in horizontal English output. Unwrapped to bare
    # inner text before the chunk is sent (see translate_chunk) so the model never
    # echoes it back or mangles it into literal markdown.
    _TCY_SPAN_RE = re.compile(r'\[([^\[\]\n]*)\]\{\s*\.tcy\s*\}')

    # Pandoc fenced-div lines: ::: {.class} openers and bare ::: closers.
    # An unbalanced pair makes pandoc close the div implicitly at EOF
    # ("Div at line N unclosed..."), wrapping the rest of the chapter.
    _DIV_FENCE_RE = re.compile(r'^:{3,}.*$', re.MULTILINE)

    # Lines that consist solely of an attribute block, e.g. "{}" or "{#id .cls}".
    # These appear when the LLM splits a fence opener like ":::: {}" across two
    # lines — the brace part becomes a literal text paragraph in the output.
    _BRACE_ONLY_LINE_RE = re.compile(r'^[ \t]*\{[^{}\n]*\}[ \t]*$', re.MULTILINE)

    def _remove_orphan_brace_lines(self, source_chunk, translated_text):
        """Remove brace-only lines that don't exist in the source chunk.

        Returns (text, removed_count). Brace-only lines present in the source
        (in equal number) are kept; any surplus is a fence-opener fragment the
        LLM split off and would render as literal {…} text.
        """
        from collections import Counter
        source_counts = Counter(
            line.strip() for line in self._BRACE_ONLY_LINE_RE.findall(source_chunk)
        )
        removed = 0

        def replace_line(match):
            nonlocal removed
            line = match.group(0).strip()
            if source_counts[line] > 0:
                source_counts[line] -= 1
                return match.group(0)
            removed += 1
            return ''

        repaired = self._BRACE_ONLY_LINE_RE.sub(replace_line, translated_text)
        return repaired, removed

    def _repair_literal_newline_escapes(self, source_chunk, translated_text):
        """Convert literal \\n sequences into real hard line breaks.

        The LLM sometimes slips into JSON-string escaping and writes the
        two-character sequence backslash+n instead of a pandoc hard break
        (backslash + newline). Pandoc renders \\n as an escaped letter "n",
        mashing lines together. Only applied when the source chunk itself
        contains no literal \\n, so legitimate content is never touched.

        Returns (text, replaced_count).
        """
        if '\\n' in source_chunk or '\\n' not in translated_text:
            return translated_text, 0
        count = translated_text.count('\\n')
        return translated_text.replace('\\n', '\\\n'), count

    def _repair_div_fences(self, source_chunk, translated_text):
        """Restore fenced-div lines (::: {.class} / :::) the LLM altered.

        Returns (text, status) where status is 'ok', 'repaired', or 'invalid'.
        'invalid' means the fence count differs from the source (the model
        dropped or invented a fence line) — there is no safe place to reinsert
        a dropped fence, so the caller should retry.
        """
        source_fences = self._DIV_FENCE_RE.findall(source_chunk)
        translated_fences = self._DIV_FENCE_RE.findall(translated_text)

        if translated_fences == source_fences:
            return translated_text, 'ok'

        if len(translated_fences) != len(source_fences):
            return translated_text, 'invalid'

        # Same count, different content: splice the originals back in order
        fences_iter = iter(source_fences)
        repaired = self._DIV_FENCE_RE.sub(lambda m: next(fences_iter), translated_text)
        return repaired, 'repaired'

    def _mask_inline_spans(self, text):
        """Replace inline class-only spans with brace-free sentinels.

        Returns (masked_text, restore) where restore(t) puts the original span
        text back. Sentinels contain no braces so they never match
        _ATTR_BLOCK_RE, keeping cosmetic inline spans out of the anchor tally.
        """
        spans: list[str] = []

        def stash(match):
            spans.append(match.group(0))
            return f"\x00SPAN{len(spans) - 1}\x00"

        # Iterate so nested spans collapse innermost-first: each pass masks the
        # spans now exposed, until a pass changes nothing.
        masked = text
        while True:
            new = self._INLINE_SPAN_RE.sub(stash, masked)
            if new == masked:
                break
            masked = new

        def restore(t):
            # Reverse order: an outer span's stored text holds the inner
            # sentinel, so expand the outer one before the inner.
            for i in range(len(spans) - 1, -1, -1):
                t = t.replace(f"\x00SPAN{i}\x00", spans[i])
            return t

        return masked, restore

    def _repair_attribute_blocks(self, source_chunk, translated_text):
        """Restore pandoc attribute blocks the LLM translated or mangled.

        Returns (text, status) where status is 'ok', 'repaired', 'cosmetic', or
        'invalid'. Only {#id ...} blocks are navigation anchors; if their count
        changes the response is 'invalid' (retry). Class-only blocks ({.gaiji}
        glyph images, {.fit}, etc.) are presentation, not anchors: a count
        mismatch there is 'cosmetic' (accept with a warning rather than waste
        the whole translation), and an equal-count content drift is 'repaired'.

        Inline class-only spans ([text]{.cls}, e.g. [text]{.em-sesame}) wrap
        translatable text and carry no anchor, so the cosmetic wrapper may be
        dropped in translation and is masked out before counting/repair.
        """
        source_masked, _ = self._mask_inline_spans(source_chunk)
        translated_masked, restore = self._mask_inline_spans(translated_text)

        source_blocks = self._ATTR_BLOCK_RE.findall(source_masked)
        translated_blocks = self._ATTR_BLOCK_RE.findall(translated_masked)

        if translated_blocks == source_blocks:
            return translated_text, 'ok'

        # #id anchors must survive verbatim; their count is non-negotiable.
        source_anchors = [b for b in source_blocks if '#' in b]
        translated_anchors = [b for b in translated_blocks if '#' in b]
        if len(source_anchors) != len(translated_anchors):
            return translated_text, 'invalid'

        # No anchor lost/invented, but the full block lists differ in length:
        # the model dropped or added cosmetic class blocks. Accept as-is.
        if len(translated_blocks) != len(source_blocks):
            return translated_text, 'cosmetic'

        # Same count, different content: splice the originals back in order
        blocks_iter = iter(source_blocks)
        repaired = self._ATTR_BLOCK_RE.sub(lambda m: next(blocks_iter), translated_masked)
        return restore(repaired), 'repaired'

    def _strip_tcy_spans(self, text):
        """Unwrap [text]{.tcy} inline spans to their bare inner text.

        Iterates so a .tcy span nested inside another span collapses too. .tcy is
        invisible in horizontal English output, so removing the wrapper changes
        nothing visible while keeping it out of the prompt and the source_chunk
        used for structural-repair comparison.
        """
        while True:
            new = self._TCY_SPAN_RE.sub(r'\1', text)
            if new == text:
                return text
            text = new

    def translate_chunk(self, chunk, current_chapter_chunks, current_chapter_translations,
                        chapter_number=None, chunk_index=1):
        """Translate a single chunk of text."""
        if not self.endpoint_config['api_key']:
            self.update_progress.emit("❌ Error: No API key provided\n", self.worker_id, "red")
            return None

        # Drop tate-chu-yoko (.tcy) spans before any use of the chunk — the model
        # never sees them and the source_chunk used for repair matches the prompt.
        chunk = self._strip_tcy_spans(chunk)

        # Append the completion sentinel. It lives inside the markdown so the
        # model preserves it like any other structural marker. Fence validation
        # sees it in both source and response → counts stay balanced.
        chunk = f"{chunk}\n{self._TRANSLATE_SENTINEL}"

        # TOC entries are translated inline on the first chunk of a chapter
        toc_entries = None
        if chunk_index == 1 and chapter_number and chapter_number in self.toc_map:
            toc_entries = self.toc_map[chapter_number]
        has_toc = bool(toc_entries)

        # Single system message holds the entire instruction set
        base_messages = [
            {"role": "system", "content": self.build_system_message(has_toc=has_toc)},
        ]

        # Collect compact context blocks (chars/places/terms/notes/TOC) so they
        # can be bundled into the same user message as <original_language_chunk>, above it.
        # Only the previous-chapter and previous-chunk turn pairs remain as
        # standalone messages — they need user/assistant role structure.
        bundled_context_parts: list[str] = []

        # Add context prompts based on enabled modes (with filtering if available)
        if self.context_mode:
            if self.context_manager.context_filter_enabled:
                char_prompt, place_prompt, terms_prompt, match_details = self.context_manager.get_all_relevant_prompts(chunk)

                total_chars_db = len(self.context_manager.characters)
                total_places_db = len(self.context_manager.places)
                total_terms_db = len(self.context_manager.terms)

                filter_chars = self.embedding_config.get('filter_characters', False)
                filter_places = self.embedding_config.get('filter_places', True)
                filter_terms = self.embedding_config.get('filter_terms', True)

                char_str = f"{len(match_details['characters'])}/{total_chars_db}" if filter_chars else f"all {total_chars_db}"
                place_str = f"{len(match_details['places'])}/{total_places_db}" if filter_places else f"all {total_places_db}"
                term_str = f"{len(match_details['terms'])}/{total_terms_db}" if filter_terms else f"all {total_terms_db}"

                self.update_progress.emit(
                    f"🔍 Context Filter: {char_str} chars, {place_str} places, {term_str} terms\n",
                    self.worker_id, "blue"
                )

                if match_details['characters']:
                    char_info = ", ".join([f"{orig}→{trans} ['{matched}' {mtype}]"
                                          for orig, trans, matched, mtype in match_details['characters'][:5]])
                    self.update_progress.emit(f"  📌 Chars: {char_info}\n", self.worker_id, "blue")

                if match_details['places']:
                    place_info = ", ".join([f"{orig}→{trans} ['{matched}' {mtype}]"
                                           for orig, trans, matched, mtype in match_details['places'][:5]])
                    self.update_progress.emit(f"  📍 Places: {place_info}\n", self.worker_id, "blue")

                if match_details['terms']:
                    term_info = ", ".join([f"{orig}→{trans} ['{matched}' {mtype}]"
                                          for orig, trans, matched, mtype in match_details['terms'][:5]])
                    self.update_progress.emit(f"  ⚔️ Terms: {term_info}\n", self.worker_id, "blue")

            else:
                char_prompt = self.context_manager.get_character_prompt()
                place_prompt = self.context_manager.get_place_prompt()
                terms_prompt = self.context_manager.get_terms_prompt()

            if char_prompt:
                bundled_context_parts.append(char_prompt.rstrip())
            if place_prompt:
                bundled_context_parts.append(place_prompt.rstrip())
            if terms_prompt:
                bundled_context_parts.append(terms_prompt.rstrip())

        if self.notes_mode:
            notes_prompt = self.context_manager.get_notes_prompt()
            if notes_prompt:
                bundled_context_parts.append(notes_prompt.rstrip())

        def _format_prev_translation(text):
            return f"<previous_translation>\n{text}\n</previous_translation>"

        # Add previous chapters context
        if self.send_previous and self.previous_chapter_pairs:
            self.update_progress.emit(f"📖 Including {len(self.previous_chapter_pairs)} previous chapters as context\n",
                                      self.worker_id, "blue")
            for prev_chapter in self.previous_chapter_pairs:
                base_messages.append({
                    "role": "user",
                    "content": f"<previous_chapter number=\"{prev_chapter['chapter_number']}\" purpose=\"context_only\">\n{prev_chapter['original']}\n</previous_chapter>"
                })
                base_messages.append({
                    "role": "assistant",
                    "content": _format_prev_translation(prev_chapter['translated'])
                })

        # Add current chapter's previous chunks for immediate context
        if self.send_previous_chunks and current_chapter_chunks:
            self.update_progress.emit(
                f"🔗 Including {len(current_chapter_chunks)} previous chunks from current chapter\n",
                self.worker_id, "blue")
            for prev_chunk, prev_trans in zip(current_chapter_chunks, current_chapter_translations):
                base_messages.append({
                    "role": "user",
                    "content": f"<current_chapter_previous_part>\n{prev_chunk}\n</current_chapter_previous_part>"
                })
                base_messages.append({
                    "role": "assistant",
                    "content": _format_prev_translation(prev_trans)
                })

        # Bundle TOC context into the chunk message (above original_language_chunk)
        if toc_entries:
            prev_toc = self._get_previous_toc_entries(chapter_number)
            toc_block_parts = []
            if prev_toc:
                toc_block_parts.append("<previous_toc_translations purpose=\"naming_consistency\">")
                for entry in prev_toc:
                    toc_block_parts.append(f"- {entry['original']} → {entry['translated']}")
                toc_block_parts.append("</previous_toc_translations>")
                toc_block_parts.append("")

            toc_block_parts.append("<toc_entries_to_translate>")
            toc_block_parts.append(json.dumps(toc_entries, ensure_ascii=False, indent=2))
            toc_block_parts.append("</toc_entries_to_translate>")

            bundled_context_parts.append("\n".join(toc_block_parts))

            self.update_progress.emit(
                f"📑 Including {len(toc_entries)} TOC entries for inline translation"
                + (f" (with {len(prev_toc)} previous for consistency)" if prev_toc else "") + "\n",
                self.worker_id, "blue"
            )

        # Final user message: context blocks (if any) above <original_language_chunk>, one turn.
        chunk_message = "\n\n".join(
            bundled_context_parts
            + [f"<original_language_chunk>\n{chunk}\n</original_language_chunk>"]
        )
        base_messages.append({"role": "user", "content": chunk_message})

        # Stream the exact request sent to the model so the source markdown
        # (including ::: div fences) can be inspected in the Debug view.
        if self.log_requests:
            self._emit_request_debug(base_messages, chapter_number, chunk_index)

        # Attempt translation with provider fallback
        self._last_toc_response = None
        result = self._attempt_translation(base_messages, toc_entries=toc_entries, source_chunk=chunk)

        # Process inline TOC entries from response
        if result and toc_entries and self._last_toc_response and chapter_number:
            toc_translated = self._last_toc_response
            if isinstance(toc_translated, list):
                self.toc_translations[chapter_number] = toc_translated
                for entry in toc_translated:
                    original = entry.get('original', '')
                    translated = entry.get('translated', '')
                    if original and translated:
                        self.toc_entry_translated.emit(chapter_number, original, translated)
                        self.update_progress.emit(
                            f"📑 TOC: {original} → {translated}\n",
                            self.worker_id, "green"
                        )

        return result

    def _emit_request_debug(self, messages, chapter_number, chunk_index):
        """Dump the full outgoing request (every message) to the Debug stream."""
        self.update_progress.emit(
            f"\n📤 REQUEST → model (ch {chapter_number}, chunk {chunk_index}), "
            f"{len(messages)} message(s):\n",
            self.worker_id, "#7c3aed"
        )
        for i, msg in enumerate(messages):
            self.update_progress.emit(
                f"  ──[{i}] role={msg.get('role', '?')}──\n", self.worker_id, "#7c3aed"
            )
            self.update_progress.emit(
                f"{msg.get('content', '')}\n", self.worker_id, "gray"
            )
        self.update_progress.emit("📤 END REQUEST\n", self.worker_id, "#7c3aed")

    def _describe_fence_mismatch(self, source_chunk, translated_text):
        """Human-readable diff of ::: fence lines in source vs response."""
        source_fences = self._DIV_FENCE_RE.findall(source_chunk)
        translated_fences = self._DIV_FENCE_RE.findall(translated_text)
        lines = [
            f"   source has {len(source_fences)} ::: fence line(s), "
            f"response has {len(translated_fences)}:",
            "   ──SOURCE fences──",
        ]
        lines += [f"     [{i}] {f}" for i, f in enumerate(source_fences)]
        lines.append("   ──RESPONSE fences──")
        lines += [f"     [{i}] {f}" for i, f in enumerate(translated_fences)]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _visualize_whitespace(s):
        """Render invisible characters so fence diffs are readable in the log."""
        return (s.replace('\r', '␍').replace('\t', '⇥')
                 .replace('　', '⟦FW⟧').replace(' ', '·'))

    def _describe_fence_repair(self, source_chunk, translated_text):
        """Show which ::: fence lines were altered (same count, byte-diff)."""
        source_fences = self._DIV_FENCE_RE.findall(source_chunk)
        translated_fences = self._DIV_FENCE_RE.findall(translated_text)
        lines = []
        for i, (src, trans) in enumerate(zip(source_fences, translated_fences)):
            if src != trans:
                lines.append(f"   [{i}] response: \"{self._visualize_whitespace(trans)}\"")
                lines.append(f"       source  : \"{self._visualize_whitespace(src)}\"")
        if not lines:
            return ""
        return ("   (· = space, ⇥ = tab, ␍ = carriage return, ⟦FW⟧ = full-width space)\n"
                + "\n".join(lines) + "\n")

    def _build_metadata_template(self, has_toc=False):
        """Build the metadata XML template (structured fields only, not translation).

        Conditionally includes named_persons/places/terms (context_mode),
        notes (notes_mode), and toc_entries (has_toc). Each section shows one
        example entry element; the model repeats that element once per item.
        """
        sections = []

        if self.context_mode:
            sections.append(
                "  <named_persons>\n"
                "    <person>\n"
                "      <original>original_name</original>\n"
                "      <first_name>translated_first_name</first_name>\n"
                "      <middle_names>\n"
                "        <middle_name>translated_middle_name</middle_name>\n"
                "      </middle_names>\n"
                "      <last_name>translated_last_name_or_empty</last_name>\n"
                "      <gender>male/female/not_clear</gender>\n"
                "    </person>\n"
                "  </named_persons>"
            )
            sections.append(
                "  <places>\n"
                "    <place>\n"
                "      <original>original_place</original>\n"
                "      <translated>translated_place</translated>\n"
                "    </place>\n"
                "  </places>"
            )
            sections.append(
                "  <terms>\n"
                "    <term>\n"
                "      <original>original_term</original>\n"
                "      <translated>translated_term</translated>\n"
                "      <category>spell/weapon/skill/technique/ability/item/artifact/race/other</category>\n"
                "    </term>\n"
                "  </terms>"
            )

        if self.notes_mode:
            sections.append(
                "  <notes>\n"
                "    <note>\n"
                "      <action>add/update/delete</action>\n"
                "      <key>short_identifier</key>\n"
                "      <text>brief_note_content (omit for delete action)</text>\n"
                "    </note>\n"
                "  </notes>"
            )

        if has_toc:
            sections.append(
                "  <toc_entries>\n"
                "    <toc_entry>\n"
                "      <original>original_toc_title</original>\n"
                "      <translated>translated_toc_title</translated>\n"
                "    </toc_entry>\n"
                "  </toc_entries>"
            )

        return "<metadata>\n" + "\n".join(sections) + "\n</metadata>"

    def _build_format_instruction(self, has_toc=False):
        """Build the response-format instruction.

        Two variants: with-metadata, and plain (no context/notes/toc).
        Both tell the model to output translated markdown directly (no wrapper
        tags). The completion sentinel at the end of the source is preserved by
        the model as a structural marker and serves as the end-of-translation
        signal.
        """
        has_metadata = self.context_mode or self.notes_mode or has_toc

        if has_metadata:
            template = self._build_metadata_template(has_toc)
            return (
                "<response_format>\n"
                "Respond in this order:\n"
                "1. <metadata>...</metadata> with this exact element structure:\n"
                f"{template}\n"
                "Repeat each entry element (<person>, <place>, <term>, ...) once per item. "
                "Leave a section's wrapper empty (e.g. <places></places>) when it has no items. "
                "Inside tag text escape & as &amp;, < as &lt;, > as &gt;, and render Japanese "
                "「」 quotes as plain text.\n"
                "2. The translated markdown directly as raw text. Do not wrap it in any tags. "
                "Preserve every structural marker from the source, including the "
                f"`{self._TRANSLATE_SENTINEL}` fence at the end.\n"
                "</response_format>"
            )

        return (
            "<response_format>\n"
            "Respond with the translated markdown directly as raw text. Do not wrap it in any tags. "
            "Preserve every structural marker from the source, including the "
            f"`{self._TRANSLATE_SENTINEL}` fence at the end.\n"
            "</response_format>"
        )

    def build_system_message(self, has_toc=False):
        """Assemble the single system message from its components.

        Order: role, format instruction, base task, encoding, style, output
        fields, notes management + reminder (if notes), structural preservation,
        formatting rules. Joined with blank lines.
        """
        parts = [ROLE]

        parts.append(self._build_format_instruction(has_toc))
        parts.append(BASE_INSTRUCTION)
        parts.append(ENCODING)
        parts.append(STYLE)

        # Metadata output fields, numbered in the order the model should produce
        # them. The translation itself is output as raw markdown (no wrapper tag)
        # (described by <response_format>), never as a numbered JSON-peer field.
        field_parts = []
        n = 1
        if self.context_mode:
            field_parts.append(CHARACTER_INSTRUCTION.format(number=n)); n += 1
            field_parts.append(PLACES_INSTRUCTION.format(number=n)); n += 1
            field_parts.append(TERMS_INSTRUCTION.format(number=n)); n += 1
        if self.notes_mode:
            field_parts.append(NOTES_DETAILED_INSTRUCTION.format(number=n)); n += 1
        if has_toc:
            field_parts.append(TOC_INSTRUCTION.format(number=n)); n += 1

        if field_parts:
            parts.append("<output_fields>\n" + "\n".join(field_parts) + "\n</output_fields>")

        if self.notes_mode:
            parts.append(NOTES_MANAGEMENT_INSTRUCTION)
            parts.append(NOTES_REMINDER)

        parts.append(STRUCTURAL_PRESERVATION)
        parts.append(ENDING_INSTRUCTION)

        return "\n\n".join(parts)

    def _attempt_translation(self, base_messages, toc_entries=None, source_chunk=None):
        """Attempt translation with provider fallback and per-provider retries.

        When toc_entries is provided, a response that omits or truncates the
        expected TOC translations is treated as invalid and retried.

        When source_chunk is provided, pandoc attribute blocks ({#id .class})
        in the translation are checked against the source: translated/mangled
        blocks are repaired in place, dropped blocks invalidate the response.
        """
        endpoint_type = self.endpoint_config.get('endpoint_type', 'openrouter')
        provider_obj = PROVIDERS.get(endpoint_type, PROVIDERS['openrouter'])
        provider_list = provider_obj.get_provider_list(self.providers)
        endpoint_label = provider_obj.display_name

        # Iterate through each provider
        for provider_index, current_provider in enumerate(provider_list):
            if not self._is_running:
                break

            # Try each provider up to retries_per_provider times
            for retry_attempt in range(self.retries_per_provider):
                if not self._is_running:
                    break

                attempt_num = retry_attempt + 1
                if current_provider:
                    self.update_progress.emit(
                        f"\n🔄 Provider {provider_index + 1}/{len(provider_list)}: {current_provider} - Attempt {attempt_num}/{self.retries_per_provider}\n",
                        self.worker_id, "blue"
                    )
                else:
                    self.update_progress.emit(
                        f"\n🔄 {endpoint_label} - Attempt {attempt_num}/{self.retries_per_provider}\n",
                        self.worker_id, "blue"
                    )

                # Create a fresh copy of base messages for this attempt
                messages_for_provider = [msg.copy() for msg in base_messages]

                for msg in messages_for_provider:
                    msg.pop('prefix', None)

                try:
                    # Build request parameters
                    request_params = {
                        'model': self.model,
                        'messages': messages_for_provider,
                        'temperature': self.temperature,
                        'stream': True,
                        'max_tokens': self.max_tokens,
                        'frequency_penalty': self.frequency_penalty,
                        'top_p': self.top_p,
                    }

                    extra_body, extra_headers = provider_obj.prepare_request(
                        request_params, self.reasoning_config,
                        current_provider=current_provider, top_k=self.top_k,
                    )

                    if extra_body:
                        request_params['extra_body'] = extra_body

                    client = OpenAI(api_key=self.endpoint_config['api_key'])
                    client.base_url = self.endpoint_config['base_url']

                    stream = client.chat.completions.create(
                        timeout=self.timeout,
                        extra_headers=extra_headers if extra_headers else None,
                        **request_params
                    )

                    # Collect response from this provider/endpoint
                    current_response = ""
                    reasoning_text = ""
                    chunk_count = 0
                    reasoning_started = False
                    content_started = False

                    try:
                        for chunk_data in stream:
                            if not self._is_running:
                                break

                            chunk_count += 1

                            # Handle different streaming formats safely
                            try:
                                if (hasattr(chunk_data, 'choices') and
                                        chunk_data.choices is not None and
                                        len(chunk_data.choices) > 0):

                                    choice = chunk_data.choices[0]

                                    if hasattr(choice, 'delta') and choice.delta is not None:
                                        # Reasoning chunk (DeepSeek: reasoning_content; OpenRouter: reasoning)
                                        reasoning_chunk = (
                                            getattr(choice.delta, 'reasoning_content', None)
                                            or getattr(choice.delta, 'reasoning', None)
                                        )
                                        if reasoning_chunk:
                                            if not reasoning_started:
                                                self.update_progress.emit(
                                                    "\n💭 [REASONING]\n",
                                                    self.worker_id, "gray"
                                                )
                                                reasoning_started = True
                                            reasoning_text += reasoning_chunk
                                            self.update_progress.emit(
                                                reasoning_chunk, self.worker_id, "gray"
                                            )

                                        # Content chunk (the actual translation JSON)
                                        content = getattr(choice.delta, 'content', None)
                                        if content:
                                            if reasoning_started and not content_started:
                                                self.update_progress.emit(
                                                    "\n📝 [RESPONSE]\n",
                                                    self.worker_id, "blue"
                                                )
                                                content_started = True
                                            current_response += content
                                            self.update_progress.emit(content, self.worker_id, "blue")
                                else:
                                    continue

                            except (AttributeError, IndexError, TypeError):
                                continue

                    except Exception as stream_error:
                        self.update_progress.emit(
                            f"\n⚠️ Stream error: {str(stream_error)}, but may have received complete response\n",
                            self.worker_id, "orange"
                        )

                    # Log how many chunks were processed
                    if chunk_count > 0:
                        self.update_progress.emit(
                            f"\n📊 Processed {chunk_count} stream chunks\n",
                            self.worker_id, "blue"
                        )

                    # Manual stop mid-stream: discard the partial response and
                    # bail out immediately. It must never reach extraction —
                    # with loosen_restrictions the partial has no closing tag,
                    # and a near-complete or marker-free fragment could pass the
                    # fence/anchor checks and be saved as a finished chapter.
                    if not self._is_running:
                        self.update_progress.emit(
                            "\n⏹️ Stopped by user; discarding partial response.\n",
                            self.worker_id, "orange"
                        )
                        return None

                    # Try to parse the complete response
                    json_data = self.extract_response_data(current_response)

                    # Reject responses that omit or truncate the expected TOC
                    # translations so the retry/provider-failover loop handles them
                    if json_data and 'translation' in json_data and toc_entries:
                        response_toc = json_data.get('toc_entries')
                        returned_count = len(response_toc) if isinstance(response_toc, list) else 0
                        if returned_count < len(toc_entries):
                            self.update_progress.emit(
                                f"\n⚠️ Response returned {returned_count}/{len(toc_entries)} expected TOC translations, treating as invalid...\n",
                                self.worker_id, "orange"
                            )
                            json_data = None

                    # Validate/repair fenced-div lines (::: {.class} / :::) —
                    # an unbalanced fence makes pandoc wrap the rest of the
                    # chapter in the div ("Div ... unclosed, closing implicitly")
                    if json_data and 'translation' in json_data and source_chunk:
                        repaired_text, fence_status = self._repair_div_fences(
                            source_chunk, json_data['translation']
                        )
                        if fence_status == 'repaired':
                            fence_detail = self._describe_fence_repair(
                                source_chunk, json_data['translation'])
                            json_data['translation'] = repaired_text
                            self.update_progress.emit(
                                "\n🔧 Repaired altered ::: div fence lines "
                                "(restored originals from source)\n" + fence_detail,
                                self.worker_id, "orange"
                            )
                        elif fence_status == 'invalid':
                            self.update_progress.emit(
                                "\n⚠️ Response dropped or invented ::: div fence lines "
                                "(fence count mismatch with source), treating as invalid...\n"
                                + self._describe_fence_mismatch(
                                    source_chunk, json_data['translation']),
                                self.worker_id, "orange"
                            )
                            json_data = None

                    # Remove brace-only lines the LLM split off a fence opener
                    # (e.g. ":::: {}" emitted as "::::" + "{}" on its own line)
                    if json_data and 'translation' in json_data and source_chunk:
                        repaired_text, orphan_count = self._remove_orphan_brace_lines(
                            source_chunk, json_data['translation']
                        )
                        if orphan_count:
                            json_data['translation'] = repaired_text
                            self.update_progress.emit(
                                f"\n🔧 Removed {orphan_count} orphan {{...}} attribute line(s) "
                                "split off a div fence opener\n",
                                self.worker_id, "orange"
                            )

                    # Validate/repair pandoc attribute blocks ({#id .class}) —
                    # IDs are link anchors and must match the source verbatim
                    if json_data and 'translation' in json_data and source_chunk:
                        repaired_text, attr_status = self._repair_attribute_blocks(
                            source_chunk, json_data['translation']
                        )
                        if attr_status == 'repaired':
                            json_data['translation'] = repaired_text
                            self.update_progress.emit(
                                "\n🔧 Repaired translated/mangled {#id .class} attribute blocks "
                                "(restored original anchors from source)\n",
                                self.worker_id, "orange"
                            )
                        elif attr_status == 'cosmetic':
                            self.update_progress.emit(
                                "\n⚠️ Translation dropped/added cosmetic {.class} blocks "
                                "(e.g. gaiji glyph images); no #id anchors affected, accepting.\n",
                                self.worker_id, "orange"
                            )
                        elif attr_status == 'invalid':
                            self.update_progress.emit(
                                "\n⚠️ Response dropped or invented {#id .class} attribute blocks "
                                "(anchor count mismatch with source), treating as invalid...\n",
                                self.worker_id, "orange"
                            )
                            json_data = None

                    # Convert literal \n escapes (JSON-string habit) into real
                    # hard line breaks so they don't render as stray "n" text
                    if json_data and 'translation' in json_data and source_chunk:
                        repaired_text, escape_count = self._repair_literal_newline_escapes(
                            source_chunk, json_data['translation']
                        )
                        if escape_count:
                            json_data['translation'] = repaired_text
                            self.update_progress.emit(
                                f"\n🔧 Converted {escape_count} literal \\n escape(s) "
                                "into hard line breaks\n",
                                self.worker_id, "orange"
                            )

                    if json_data and 'translation' in json_data:
                        if current_provider:
                            self.update_progress.emit(
                                f"\n✅ Successfully got response from provider: {current_provider}\n",
                                self.worker_id, "green"
                            )
                        else:
                            self.update_progress.emit(
                                f"\n✅ Successfully got response from {endpoint_label}\n",
                                self.worker_id, "green"
                            )

                        # Emit the raw model response, prepending reasoning when captured
                        if reasoning_text:
                            combined_raw = (
                                "--- REASONING ---\n"
                                f"{reasoning_text}\n\n"
                                "--- RESPONSE ---\n"
                                f"{current_response}"
                            )
                        else:
                            combined_raw = current_response
                        self.raw_json_updated.emit(combined_raw)

                        # Update all lists based on enabled modes
                        if self.context_mode:
                            if 'named_persons' in json_data:
                                self.context_manager.update_characters(json_data['named_persons'])
                                self.characters_updated.emit()
                            if 'places' in json_data:
                                self.context_manager.update_places(json_data['places'])
                                self.places_updated.emit()
                            if 'terms' in json_data:
                                self.context_manager.update_terms(json_data['terms'])
                                self.terms_updated.emit()

                        if self.notes_mode and 'notes' in json_data:
                            self.context_manager.update_notes(
                                json_data['notes'],
                                update_callback=lambda msg: self.update_progress.emit(f"{msg}\n", self.worker_id, "blue")
                            )
                            self.notes_updated.emit()

                        # Store any TOC entries from the response for caller to pick up
                        self._last_toc_response = json_data.get('toc_entries', None)

                        if toc_entries and isinstance(self._last_toc_response, list):
                            expected_titles = {e.get('original', '') for e in toc_entries}
                            returned_titles = {e.get('original', '') for e in self._last_toc_response}
                            unmatched = expected_titles - returned_titles
                            if unmatched:
                                self.update_progress.emit(
                                    f"\n⚠️ Model did not echo original TOC titles exactly for: {', '.join(sorted(unmatched))} "
                                    "(these will be repaired at EPUB build)\n",
                                    self.worker_id, "orange"
                                )

                        # Strip the completion sentinel before returning —
                        # validation already ran with it in both source and
                        # response so fence counts were balanced.
                        translation = json_data['translation']
                        idx = translation.rfind(self._TRANSLATE_SENTINEL)
                        if idx != -1:
                            translation = translation[:idx].rstrip()
                        return translation

                    # If we didn't get a usable response, retry or move to next provider
                    if retry_attempt < self.retries_per_provider - 1:
                        # Still have retries left for this provider
                        source = current_provider if current_provider else endpoint_label
                        retry_notice = f"\n⚠️ Invalid response from {source}, retrying...\n"
                        self.update_progress.emit(retry_notice, self.worker_id, "orange")
                    else:
                        # No more retries for this provider, will move to next
                        if current_provider and provider_index < len(provider_list) - 1:
                            retry_notice = f"\n⚠️ Invalid response from {current_provider} after {self.retries_per_provider} attempts, moving to next provider...\n"
                            self.update_progress.emit(retry_notice, self.worker_id, "orange")

                except Exception as e:
                    error_source = current_provider if current_provider else endpoint_label
                    self.update_progress.emit(
                        f"\n❌ Error with {error_source}: {str(e)}\n",
                        self.worker_id, "red"
                    )

                    # Check if we should retry or move to next provider
                    if retry_attempt < self.retries_per_provider - 1:
                        self.update_progress.emit(f"🔄 Retrying same provider...\n", self.worker_id, "orange")
                    elif provider_index < len(provider_list) - 1:
                        self.update_progress.emit(f"🔄 Moving to next provider...\n", self.worker_id, "orange")

        # All attempts failed
        if endpoint_type == 'openrouter':
            total_attempts = len(self.providers) * self.retries_per_provider
            self.update_progress.emit(
                f"\n\n💥 ERROR: Failed to get valid translation after {total_attempts} total attempts "
                f"({self.retries_per_provider} retries per provider).\n"
                f"Providers tried: {', '.join(self.providers)}\n",
                self.worker_id, "red"
            )
        else:
            self.update_progress.emit(
                f"\n\n💥 ERROR: Failed to get valid translation from {endpoint_label} "
                f"after {self.retries_per_provider} attempts.\n",
                self.worker_id, "red"
            )
        return None
