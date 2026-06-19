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
    SYSTEM_PROMPT,
    CHARACTER_INSTRUCTION,
    PLACES_INSTRUCTION,
    TERMS_INSTRUCTION,
    NOTES_DETAILED_INSTRUCTION,
    NOTES_MANAGEMENT_INSTRUCTION,
    NOTES_REMINDER,
    BASE_INSTRUCTION,
    ENDING_INSTRUCTION,
    TRANSLATION_INSTRUCTION,
    TOC_INSTRUCTION,
    FORMAT_REMINDER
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
                 context_mode, notes_mode, power_steering, epub_name, chapter_queue, all_chapters,
                 temperature, max_tokens, frequency_penalty, top_p=1.0, top_k=0, timeout=60.0,
                 providers_list=None, api_key="", epub_book=None, endpoint_config=None,
                 retries_per_provider=1, embedding_config=None, base_prompt_position='bottom',
                 toc_map=None, previous_toc_count=10,
                 reasoning_config=None, json_output_mode='off'):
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
        self.power_steering = power_steering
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
        self.base_prompt_position = base_prompt_position

        # Reasoning + JSON-output configuration
        self.reasoning_config = reasoning_config or {
            'enabled': False,
            'effort': 'medium',
            'max_tokens': 0,
            'exclude': False,
        }
        self.json_output_mode = json_output_mode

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
                        extra_args=['--wrap=preserve']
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
                            extra_args=['--wrap=preserve']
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
                extra_args=['--wrap=preserve']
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
        translated_chunks = []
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

            translated_chunk = self.translate_chunk(chunk, current_chapter_chunks, current_chapter_translations,
                                                    chapter_number=chapter_number, chunk_index=i)

            if translated_chunk is None:
                all_chunks_successful = False
                break

            translated_chunks.append(translated_chunk)

            if self.send_previous_chunks:
                current_chapter_chunks.append(chunk)
                current_chapter_translations.append(translated_chunk)

        if all_chunks_successful and self._is_running and len(translated_chunks) == len(chunks):
            self.status_updated.emit(self.worker_id, chapter_number, total_chunks, total_chunks)

            self.create_xhtml_chapter(chapter_number, translated_chunks, chapter)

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

    def create_xhtml_chapter(self, chapter_number, translated_chunks, original_xhtml):
        """Create XHTML file from translated markdown."""
        try:
            # Combine all translated chunks
            full_translation = '\n\n'.join(translated_chunks)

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
                extra_args=['--wrap=preserve']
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

    def extract_response_data(self, response_text):
        """Extract translation and metadata from the XML-tagged response.

        Expected format:
            <english_translation>
            ...translated markdown...
            </english_translation>
            <metadata>
            {"named_persons": [...], ...}
            </metadata>

        Falls back to legacy JSON-only parsing for backwards compatibility
        with cached/resumed responses.
        """
        result = {}

        # Extract <english_translation> block
        trans_match = re.search(
            r'<english_translation>(.*?)</english_translation>', response_text, re.DOTALL
        )
        if trans_match:
            result['translation'] = trans_match.group(1).strip()

        # Extract <metadata> block
        meta_match = re.search(
            r'<metadata>(.*?)</metadata>', response_text, re.DOTALL
        )
        if meta_match:
            meta_text = meta_match.group(1).strip()
            try:
                # Try stripping markdown code fences if present
                meta_text = re.sub(r'^```(?:json)?\s*', '', meta_text, flags=re.MULTILINE)
                meta_text = re.sub(r'^```\s*$', '', meta_text, flags=re.MULTILINE)
                meta_text = meta_text.strip()
                metadata = json.loads(meta_text)
                result.update(metadata)
            except json.JSONDecodeError as e:
                self.update_progress.emit(
                    f"\nMetadata JSON Parse Error: {str(e)}\n", self.worker_id, "red"
                )

        # Fallback: legacy full-JSON response (no XML tags)
        if 'translation' not in result:
            try:
                json_blocks = re.findall(
                    r'```(?:json)?\s*(\{.*?\})\s*```', response_text, re.DOTALL
                )
                if json_blocks:
                    legacy = json.loads(json_blocks[-1])
                    if 'translation' in legacy:
                        return legacy

                json_match = re.search(r'(\{.*\})', response_text, re.DOTALL)
                if json_match:
                    legacy = json.loads(json_match.group(1))
                    if 'translation' in legacy:
                        return legacy
            except json.JSONDecodeError as e:
                self.update_progress.emit(
                    f"\nJSON Parse Error: {str(e)}\n", self.worker_id, "red"
                )
            return None

        return result if 'translation' in result else None

    # Pandoc attribute blocks like {#id .class} — IDs are link anchors and must
    # survive translation byte-for-byte. Requires # or . right after { to avoid
    # matching literal braces in prose.
    _ATTR_BLOCK_RE = re.compile(r'\{[#.][^{}\n]*\}')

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

    def _repair_attribute_blocks(self, source_chunk, translated_text):
        """Restore pandoc attribute blocks the LLM translated or mangled.

        Returns (text, status) where status is 'ok', 'repaired', or 'invalid'.
        'invalid' means the block count differs from the source (a block was
        dropped or invented) so positional repair is unsafe — the caller should
        treat the response as failed and retry.
        """
        source_blocks = self._ATTR_BLOCK_RE.findall(source_chunk)
        translated_blocks = self._ATTR_BLOCK_RE.findall(translated_text)

        if translated_blocks == source_blocks:
            return translated_text, 'ok'

        if len(translated_blocks) != len(source_blocks):
            return translated_text, 'invalid'

        # Same count, different content: splice the originals back in order
        blocks_iter = iter(source_blocks)
        repaired = self._ATTR_BLOCK_RE.sub(lambda m: next(blocks_iter), translated_text)
        return repaired, 'repaired'

    def translate_chunk(self, chunk, current_chapter_chunks, current_chapter_translations,
                        chapter_number=None, chunk_index=1):
        """Translate a single chunk of text."""
        if not self.endpoint_config['api_key']:
            self.update_progress.emit("❌ Error: No API key provided\n", self.worker_id, "red")
            return None

        # Build the base messages with conditional JSON instruction placement
        base_messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
        ]

        # Collect compact context blocks (chars/places/terms/notes/TOC) so they
        # can be bundled into the same user message as <source_text>, above it.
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

        # Format previous assistant turns to match the active output mode
        use_json_prev = self.json_output_mode in ('json_schema', 'json_object')

        def _format_prev_translation(text):
            if use_json_prev:
                return json.dumps({"translation": text}, ensure_ascii=False)
            return f"<english_translation>\n{text}\n</english_translation>"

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

        # Determine TOC entries for this chunk (first chunk only)
        toc_entries = None
        if chunk_index == 1 and chapter_number and chapter_number in self.toc_map:
            toc_entries = self.toc_map[chapter_number]

        # Bundle TOC context into the chunk message (above source_text) instead of a separate user turn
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

        # Build instruction
        instruction, json_format_instruction, context_notes_system_instruction, format_reminder = self._build_instruction(toc_entries=toc_entries)

        # If power_steering is disabled, add JSON format and context/notes instructions to system prompt
        # If power_steering is enabled, they stay in the user instruction (default behavior)
        if not self.power_steering:
            system_additions = ""
            if context_notes_system_instruction:
                system_additions += "\n\n" + context_notes_system_instruction
            system_additions += "\n\n" + json_format_instruction
            base_messages[0]["content"] = base_messages[0]["content"] + system_additions

        # When base prompt position is 'top', insert it before the raw text
        if self.base_prompt_position == 'top':
            base_messages.append({"role": "user", "content": BASE_INSTRUCTION})

        # Final user message: bundled context blocks (if any) above <source_text>, all in one turn
        chunk_message = "\n\n".join(bundled_context_parts + [f"<source_text>\n{chunk}\n</source_text>"])

        # Add instruction (system role) and the bundled chunk message
        base_messages.extend([
            {"role": "system", "content": instruction},
            {"role": "user", "content": chunk_message},
        ])

        # In XML mode, append a final format reminder AFTER the source text.
        # Recency keeps the model from dropping the closing </english_translation>
        # tag once it has finished a long translation. The JSON output modes have
        # API-enforced structure, so the reminder is irrelevant there.
        if self.json_output_mode == 'off':
            base_messages.append({"role": "user", "content": format_reminder})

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

    def _build_instruction(self, toc_entries=None):
        """Build comprehensive instruction for translation.

        When json_output_mode is 'json_schema', the API forces strict JSON output,
        so we fall back to the legacy all-JSON format. Otherwise we use XML tags:
        <english_translation> for the text and <metadata> for structured data.

        Args:
            toc_entries: Optional list of TOC entries for this chapter (first chunk only).
        """
        has_toc = toc_entries is not None and len(toc_entries) > 0
        has_metadata = self.context_mode or self.notes_mode or has_toc
        use_json_format = self.json_output_mode in ('json_schema', 'json_object')

        # Build the metadata JSON schema (only the structured fields, not translation)
        metadata_schema = {}

        if self.context_mode:
            metadata_schema["named_persons"] = [
                {
                    "original": "original_name",
                    "first_name": "translated_first_name",
                    "middle_names": ["translated_middle_name", "..."],
                    "last_name": "translated_last_name_or_empty_string",
                    "gender": "male/female/not_clear"
                }
            ]
            metadata_schema["places"] = [
                {
                    "original": "original_place",
                    "translated": "translated_place"
                }
            ]
            metadata_schema["terms"] = [
                {
                    "original": "original_term",
                    "translated": "translated_term",
                    "category": "spell/weapon/skill/technique/ability/item/artifact/race/other"
                }
            ]

        if self.notes_mode:
            metadata_schema["notes"] = [
                {
                    "action": "add/update/delete",
                    "key": "short_identifier",
                    "note": "brief_note_content (not needed for delete action)"
                }
            ]

        if has_toc:
            metadata_schema["toc_entries"] = [
                {
                    "original": "original_toc_title",
                    "translated": "translated_toc_title"
                }
            ]

        # Build the comprehensive instruction
        instruction_parts = []
        context_notes_instruction_parts = []
        instruction_number = 1

        if self.context_mode:
            character_instruction = CHARACTER_INSTRUCTION.format(number=instruction_number)
            instruction_parts.append(character_instruction)
            context_notes_instruction_parts.append(character_instruction)
            instruction_number += 1

            places_instruction = PLACES_INSTRUCTION.format(number=instruction_number)
            instruction_parts.append(places_instruction)
            context_notes_instruction_parts.append(places_instruction)
            instruction_number += 1

            terms_instruction = TERMS_INSTRUCTION.format(number=instruction_number)
            instruction_parts.append(terms_instruction)
            context_notes_instruction_parts.append(terms_instruction)
            instruction_number += 1

        if self.notes_mode:
            notes_detailed_instruction = NOTES_DETAILED_INSTRUCTION.format(number=instruction_number)
            instruction_parts.append(notes_detailed_instruction)
            context_notes_instruction_parts.append(notes_detailed_instruction)
            instruction_number += 1

        translation_instr = TRANSLATION_INSTRUCTION.format(number=instruction_number)
        instruction_parts.append(translation_instr)
        context_notes_instruction_parts.append(translation_instr)
        instruction_number += 1

        if has_toc:
            toc_instr = TOC_INSTRUCTION.format(number=instruction_number)
            instruction_parts.append(toc_instr)
            context_notes_instruction_parts.append(toc_instr)

        notes_instruction = ""
        if self.notes_mode:
            notes_instruction = NOTES_MANAGEMENT_INSTRUCTION

        notes_reminder = ""
        if self.notes_mode:
            notes_reminder = NOTES_REMINDER

        if use_json_format:
            # JSON schema mode: API forces JSON, so use legacy all-JSON format
            full_json_schema = dict(metadata_schema)
            full_json_schema["translation"] = "the_translated_text_here"
            format_instruction = (
                f"<json_schema>\n"
                f"Respond with ONLY a VALID JSON object matching this schema (UTF-8 encoding):\n"
                f"```json\n{json.dumps(full_json_schema, indent=2, ensure_ascii=False)}\n```\n"
                f"</json_schema>\n"
                f"{notes_reminder}"
            )
        elif has_metadata:
            # XML format — translation as raw text, metadata as JSON
            format_instruction = (
                f"<response_format>\n"
                f"Respond using XML tags. Put the translated text inside <english_translation>...</english_translation> as raw Markdown — no JSON escaping.\n"
                f"Then put structured data inside <metadata>...</metadata> as a valid JSON object matching this schema:\n"
                f"```json\n{json.dumps(metadata_schema, indent=2, ensure_ascii=False)}\n```\n"
                f"The <metadata> block MUST come first (identify names, terms, and places before translating), then <english_translation>.\n"
                f"</response_format>\n"
                f"{notes_reminder}"
            )
        else:
            format_instruction = (
                "<response_format>\n"
                "Respond with the translated text inside <english_translation>...</english_translation> tags as raw Markdown — no JSON escaping needed.\n"
                "</response_format>\n"
            )

        # Build context and notes instructions for system prompt (when power steering disabled)
        context_notes_system_instruction = ""
        if context_notes_instruction_parts:
            context_notes_system_instruction = (
                f"<output_fields order=\"must follow\">\n"
                f"{''.join(context_notes_instruction_parts)}"
                f"</output_fields>\n"
            )
            if notes_instruction:
                context_notes_system_instruction += notes_instruction

        include_base_in_instruction = self.base_prompt_position == 'bottom'
        base_instruction = BASE_INSTRUCTION if include_base_in_instruction else ""

        if self.power_steering:
            full_instruction = (
                base_instruction +
                f"<output_fields order=\"must follow\">\n"
                f"{''.join(instruction_parts)}"
                f"</output_fields>\n"
                f"{notes_instruction}\n"
                f"{format_instruction}\n"
                f"{ENDING_INSTRUCTION}"
            )
        else:
            full_instruction = base_instruction + ENDING_INSTRUCTION

        # Trailing reminder echoes the SAME format_instruction (which already
        # reflects the enabled options: context/notes/TOC and JSON-vs-XML), so
        # the reminder shows the actual expected format. .replace (not .format)
        # because format_instruction contains literal { } from the JSON schema.
        format_reminder = FORMAT_REMINDER.replace("{format}", format_instruction.strip())

        return full_instruction, format_instruction, context_notes_system_instruction, format_reminder

    def _build_json_schema(self, has_toc=False):
        """Build a JSON schema for OpenRouter structured outputs (strict mode).

        Mirrors the field set in _build_instruction so the model returns the same
        shape we already parse downstream. Strict mode requires every property to
        appear in `required` and `additionalProperties: false` everywhere.
        """
        properties = {}
        required = []

        if self.context_mode:
            properties["named_persons"] = {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "original": {"type": "string"},
                        "first_name": {"type": "string"},
                        "middle_names": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "last_name": {"type": "string"},
                        "gender": {"type": "string", "enum": ["male", "female", "not_clear"]},
                    },
                    "required": ["original", "first_name", "middle_names", "last_name", "gender"],
                    "additionalProperties": False,
                },
            }
            properties["places"] = {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "original": {"type": "string"},
                        "translated": {"type": "string"},
                    },
                    "required": ["original", "translated"],
                    "additionalProperties": False,
                },
            }
            properties["terms"] = {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "original": {"type": "string"},
                        "translated": {"type": "string"},
                        "category": {
                            "type": "string",
                            "enum": [
                                "spell", "weapon", "skill", "technique",
                                "ability", "item", "artifact", "race", "other",
                            ],
                        },
                    },
                    "required": ["original", "translated", "category"],
                    "additionalProperties": False,
                },
            }
            required.extend(["named_persons", "places", "terms"])

        if self.notes_mode:
            properties["notes"] = {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["add", "update", "delete"]},
                        "key": {"type": "string"},
                        "note": {"type": "string"},
                    },
                    "required": ["action", "key", "note"],
                    "additionalProperties": False,
                },
            }
            required.append("notes")

        properties["translation"] = {"type": "string"}
        required.append("translation")

        if has_toc:
            properties["toc_entries"] = {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "original": {"type": "string"},
                        "translated": {"type": "string"},
                    },
                    "required": ["original", "translated"],
                    "additionalProperties": False,
                },
            }
            required.append("toc_entries")

        return {
            "name": "translation_response",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        }

    def _attempt_translation(self, base_messages, toc_entries=None, source_chunk=None):
        """Attempt translation with provider fallback and per-provider retries.

        When toc_entries is provided, a response that omits or truncates the
        expected TOC translations is treated as invalid and retried.

        When source_chunk is provided, pandoc attribute blocks ({#id .class})
        in the translation are checked against the source: translated/mangled
        blocks are repaired in place, dropped blocks invalidate the response.
        """
        has_toc = bool(toc_entries)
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

                    json_schema = (
                        self._build_json_schema(has_toc=has_toc)
                        if self.json_output_mode == 'json_schema' else None
                    )

                    extra_body, extra_headers = provider_obj.prepare_request(
                        request_params, self.reasoning_config,
                        self.json_output_mode, json_schema=json_schema,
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
                            json_data['translation'] = repaired_text
                            self.update_progress.emit(
                                "\n🔧 Repaired altered ::: div fence lines "
                                "(restored originals from source)\n",
                                self.worker_id, "orange"
                            )
                        elif fence_status == 'invalid':
                            self.update_progress.emit(
                                "\n⚠️ Response dropped or invented ::: div fence lines "
                                "(fence count mismatch with source), treating as invalid...\n",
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

                        # Emit the raw JSON response, prepending reasoning when captured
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

                        return json_data['translation']

                    # If we didn't get valid JSON, retry or move to next provider
                    if retry_attempt < self.retries_per_provider - 1:
                        # Still have retries left for this provider
                        source = current_provider if current_provider else endpoint_label
                        retry_notice = f"\n⚠️ Invalid JSON response from {source}, retrying...\n"
                        self.update_progress.emit(retry_notice, self.worker_id, "orange")
                    else:
                        # No more retries for this provider, will move to next
                        if current_provider and provider_index < len(provider_list) - 1:
                            retry_notice = f"\n⚠️ Invalid JSON response from {current_provider} after {self.retries_per_provider} attempts, moving to next provider...\n"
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
