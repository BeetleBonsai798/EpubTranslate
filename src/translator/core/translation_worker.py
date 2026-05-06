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

from ..config import OPENROUTER_BASE_URL, DEFAULT_PROVIDERS
from .context_manager import ContextManager
from .context_filter import ContextFilter
from xml.sax.saxutils import quoteattr

from .prompts import (
    SYSTEM_ROLE,
    SYSTEM_STYLE,
    SYSTEM_FORMATTING,
    SYSTEM_OUTPUT_INTRO,
    SYSTEM_OUTPUT_OUTRO,
    CHARACTERS_RULE,
    PLACES_RULE,
    TERMS_RULE,
    NOTES_RULE,
    TRANSLATION_RULE,
    TOC_RULE,
    TASK_INSTRUCTION,
    ALIASES_EXAMPLE,
    REVISIONS_RULE,
    REMINDERS,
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

        # Reasoning + JSON-output configuration
        self.reasoning_config = reasoning_config or {
            'enabled': False,
            'effort': 'medium',
            'max_tokens': 0,
            'exclude': False,
        }
        self.json_output_mode = json_output_mode

        # Endpoint configuration
        self.endpoint_config = endpoint_config or {
            'endpoint_type': 'openrouter',
            'base_url': OPENROUTER_BASE_URL,
            'api_key': api_key
        }

        if providers_list and len(providers_list) > 0:
            self.providers = providers_list
        else:
            self.providers = list(DEFAULT_PROVIDERS)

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
        toc_path = os.path.join(self.output_folder, "context", "toc.json")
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
        toc_path = os.path.join(context_folder, "toc.json")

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

    def extract_json_from_response(self, response_text):
        """Extract JSON data from API response."""
        try:
            json_blocks = re.findall(r'```(?:json)?\s*(\{.*?\})\s*```', response_text, re.DOTALL)
            if json_blocks:
                return json.loads(json_blocks[-1])

            json_match = re.search(r'(\{.*\})', response_text, re.DOTALL)
            if json_match:
                return json.loads(json_match.group(1))

            return None
        except json.JSONDecodeError as e:
            self.update_progress.emit(f"\nJSON Parse Error: {str(e)}\n", self.worker_id, "red")
            return None

    def translate_chunk(self, chunk, current_chapter_chunks, current_chapter_translations,
                        chapter_number=None, chunk_index=1):
        """Translate a single chunk of text."""
        if not self.endpoint_config['api_key']:
            self.update_progress.emit("❌ Error: No API key provided\n", self.worker_id, "red")
            return None

        # Determine TOC entries for this chunk (first chunk only)
        toc_entries = None
        if chunk_index == 1 and chapter_number and chapter_number in self.toc_map:
            toc_entries = self.toc_map[chapter_number]
        has_toc_in_chunk = bool(toc_entries)

        # System message: role + style + formatting + rules + schema + worked example
        base_messages = [
            {"role": "system", "content": self._build_system_prompt(has_toc_in_chunk=has_toc_in_chunk)},
        ]

        # Previous chapters as conversation pairs (each demonstrates the expected output shape)
        if self.send_previous and self.previous_chapter_pairs:
            self.update_progress.emit(
                f"📖 Including {len(self.previous_chapter_pairs)} previous chapters as context\n",
                self.worker_id, "blue"
            )
            for prev in self.previous_chapter_pairs:
                user_block = (
                    f"<text_to_translate chapter={quoteattr(str(prev['chapter_number']))}>\n"
                    f"{prev['original']}\n"
                    f"</text_to_translate>\n\n"
                    f"{TASK_INSTRUCTION}"
                )
                base_messages.append({"role": "user", "content": user_block})
                base_messages.append({
                    "role": "assistant",
                    "content": json.dumps({"translation": prev['translated']}, ensure_ascii=False)
                })

        # Previous chunks of current chapter
        if self.send_previous_chunks and current_chapter_chunks:
            self.update_progress.emit(
                f"🔗 Including {len(current_chapter_chunks)} previous chunks from current chapter\n",
                self.worker_id, "blue"
            )
            for prev_chunk, prev_trans in zip(current_chapter_chunks, current_chapter_translations):
                user_block = (
                    f"<text_to_translate>\n{prev_chunk}\n</text_to_translate>\n\n"
                    f"{TASK_INSTRUCTION}"
                )
                base_messages.append({"role": "user", "content": user_block})
                base_messages.append({
                    "role": "assistant",
                    "content": json.dumps({"translation": prev_trans}, ensure_ascii=False)
                })

        # Final user message: glossary + (TOC) + text + task
        base_messages.append({
            "role": "user",
            "content": self._build_user_message(chunk, chapter_number, toc_entries),
        })

        # Attempt translation with provider fallback
        self._last_toc_response = None
        result = self._attempt_translation(base_messages, has_toc=has_toc_in_chunk)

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

    def _build_system_prompt(self, has_toc_in_chunk: bool) -> str:
        """Assemble the system message: role + style + formatting + rules + schema."""
        parts = [SYSTEM_ROLE, SYSTEM_STYLE, SYSTEM_FORMATTING]

        if self.context_mode:
            parts.extend([CHARACTERS_RULE, PLACES_RULE, TERMS_RULE, ALIASES_EXAMPLE, REVISIONS_RULE])
        if self.notes_mode:
            parts.append(NOTES_RULE)
        parts.append(TRANSLATION_RULE)
        if has_toc_in_chunk:
            parts.append(TOC_RULE)

        schema_template = self._build_response_schema_template(has_toc=has_toc_in_chunk)
        schema_block = (
            SYSTEM_OUTPUT_INTRO + "\n\n```json\n"
            + json.dumps(schema_template, indent=2, ensure_ascii=False)
            + "\n```\n"
            + SYSTEM_OUTPUT_OUTRO
        )
        parts.append(schema_block)

        return "\n\n".join(parts)

    def _build_user_message(self, chunk, chapter_number, toc_entries):
        """Single XML-tagged user message: <glossary> + (TOC) + <text_to_translate> + <task>."""
        parts = []

        glossary_blocks = []
        if self.context_mode:
            if self.context_manager.context_filter_enabled:
                char_prompt, place_prompt, terms_prompt, match_details = (
                    self.context_manager.get_all_relevant_prompts(chunk)
                )
                self._emit_filter_summary(match_details)
            else:
                char_prompt = self.context_manager.get_character_prompt()
                place_prompt = self.context_manager.get_place_prompt()
                terms_prompt = self.context_manager.get_terms_prompt()

            for block in (char_prompt, place_prompt, terms_prompt):
                if block:
                    glossary_blocks.append(block)

        if self.notes_mode:
            notes_prompt = self.context_manager.get_notes_prompt()
            if notes_prompt:
                glossary_blocks.append(notes_prompt)

        if glossary_blocks:
            parts.append("<glossary>\n" + "\n\n".join(glossary_blocks) + "\n</glossary>")

        if toc_entries:
            prev_toc = self._get_previous_toc_entries(chapter_number)
            if prev_toc:
                prev_lines = [
                    f"  <entry original={quoteattr(e['original'])} translated={quoteattr(e['translated'])}/>"
                    for e in prev_toc
                ]
                parts.append(
                    "<previous_toc_translations>\n" + "\n".join(prev_lines) + "\n</previous_toc_translations>"
                )

            parts.append(
                "<toc_to_translate>\n"
                + json.dumps(toc_entries, ensure_ascii=False, indent=2)
                + "\n</toc_to_translate>"
            )

            self.update_progress.emit(
                f"📑 Including {len(toc_entries)} TOC entries for inline translation"
                + (f" (with {len(prev_toc)} previous for consistency)" if prev_toc else "") + "\n",
                self.worker_id, "blue"
            )

        parts.append(f"<text_to_translate>\n{chunk}\n</text_to_translate>")
        parts.append(TASK_INSTRUCTION)
        if self.context_mode:
            parts.append(REMINDERS)

        return "\n\n".join(parts)

    def _emit_filter_summary(self, match_details):
        """Emit progress lines summarising what the context filter let through."""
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
            char_info = ", ".join(
                f"{orig}→{trans} ['{matched}' {mtype}]"
                for orig, trans, matched, mtype in match_details['characters'][:5]
            )
            self.update_progress.emit(f"  📌 Chars: {char_info}\n", self.worker_id, "blue")

        if match_details['places']:
            place_info = ", ".join(
                f"{orig}→{trans} ['{matched}' {mtype}]"
                for orig, trans, matched, mtype in match_details['places'][:5]
            )
            self.update_progress.emit(f"  📍 Places: {place_info}\n", self.worker_id, "blue")

        if match_details['terms']:
            term_info = ", ".join(
                f"{orig}→{trans} ['{matched}' {mtype}]"
                for orig, trans, matched, mtype in match_details['terms'][:5]
            )
            self.update_progress.emit(f"  ⚔️ Terms: {term_info}\n", self.worker_id, "blue")

    def _build_response_schema_template(self, has_toc=False):
        """Shape template embedded in the system prompt to teach the model the JSON shape.

        For characters/places/terms each array shows THREE example shapes — one per action —
        so the model can pattern-match. The model only emits the shape that matches its
        chosen action; it does NOT emit all three for every entity.
        """
        template = {}

        if self.context_mode:
            template["characters"] = [
                {
                    "action": "add",
                    "original": "<source full name — REQUIRED>",
                    "translated": "<English full name — REQUIRED>",
                    "gender": "male | female | not_clear — REQUIRED",
                    "aliases": [
                        {"original": "<alt source form>", "translated": "<alt English form>"}
                    ],
                    "speech_style": "<distinctive style or empty string — REQUIRED>"
                },
                {
                    "action": "exists",
                    "original": "<the form you saw in this chunk — REQUIRED>",
                    "translated": "<English of that form — REQUIRED>"
                },
                {
                    "action": "update",
                    "original": "<new primary on rename, else same as glossary — REQUIRED>",
                    "<changed_field>": "<include ONLY the field(s) you are changing: translated / gender / aliases / speech_style. Omit unchanged fields.>"
                }
            ]
            template["places"] = [
                {
                    "action": "add",
                    "original": "<source full name — REQUIRED>",
                    "translated": "<English full name — REQUIRED>",
                    "aliases": [
                        {"original": "<alt source form>", "translated": "<alt English form>"}
                    ]
                },
                {
                    "action": "exists",
                    "original": "<the form you saw in this chunk — REQUIRED>",
                    "translated": "<English of that form — REQUIRED>"
                },
                {
                    "action": "update",
                    "original": "<new primary on rename, else same — REQUIRED>",
                    "<changed_field>": "<include ONLY translated or aliases that you are changing>"
                }
            ]
            template["terms"] = [
                {
                    "action": "add",
                    "original": "<source term — REQUIRED>",
                    "translated": "<English term — REQUIRED>",
                    "category": "spell | weapon | skill | technique | ability | item | artifact | race | other — REQUIRED",
                    "aliases": [
                        {"original": "<alt source form>", "translated": "<alt English form>"}
                    ]
                },
                {
                    "action": "exists",
                    "original": "<the form you saw in this chunk — REQUIRED>",
                    "translated": "<English of that form — REQUIRED>"
                },
                {
                    "action": "update",
                    "original": "<new primary on rename, else same — REQUIRED>",
                    "<changed_field>": "<include ONLY translated / category / aliases that you are changing>"
                }
            ]

        if self.notes_mode:
            template["notes"] = [
                {
                    "action": "add | update | delete",
                    "key": "<short identifier>",
                    "category": "style | convention | narrative",
                    "rule": "<the convention rule>"
                }
            ]

        template["translation"] = "<the complete translated text in Markdown>"

        if has_toc:
            template["toc_entries"] = [
                {"original": "<original toc title>", "translated": "<translated toc title>"}
            ]

        if self.context_mode:
            template["incorrect_context_fixes_in_current_response"] = {
                "characters": [
                    {
                        "action": "update",
                        "original": "<original you emitted in characters[] above — REQUIRED>",
                        "<changed_field>": "<include only fields you're changing: translated / gender / aliases / speech_style>"
                    },
                    {
                        "action": "delete",
                        "original": "<original of an entry you ADDED in this response — REQUIRED>"
                    }
                ],
                "places": [
                    {
                        "action": "update",
                        "original": "<original you emitted in places[] above — REQUIRED>",
                        "<changed_field>": "<include only translated or aliases>"
                    },
                    {
                        "action": "delete",
                        "original": "<original of an entry you ADDED in this response — REQUIRED>"
                    }
                ],
                "terms": [
                    {
                        "action": "update",
                        "original": "<original you emitted in terms[] above — REQUIRED>",
                        "<changed_field>": "<include only translated / category / aliases>"
                    },
                    {
                        "action": "delete",
                        "original": "<original of an entry you ADDED in this response — REQUIRED>"
                    }
                ]
            }

        return template

    def _build_json_schema(self, has_toc=False):
        """Build a strict JSON schema for OpenRouter structured outputs.

        Each entity type uses oneOf with three branches keyed on `action`:
        - 'add'    → all fields required (full record)
        - 'exists' → minimal: action + original + aliases (other fields forbidden)
        - 'update' → all fields required (workaround: OpenAI strict mode requires every
                     listed property to be in `required`, so we can't make individual
                     fields optional within one branch). Token cost equal to 'add'.

        Notes use a flat schema (action+key+category+rule all required); 'delete' actions
        will set rule/category to placeholder values which the server-side validator
        accepts and ignores.
        """
        alias_item = {
            "type": "object",
            "properties": {
                "original": {"type": "string"},
                "translated": {"type": "string"},
            },
            "required": ["original", "translated"],
            "additionalProperties": False,
        }

        properties = {}
        required = []

        if self.context_mode:
            char_full_props = {
                "original": {"type": "string"},
                "translated": {"type": "string"},
                "gender": {"type": "string", "enum": ["male", "female", "not_clear"]},
                "aliases": {"type": "array", "items": alias_item},
                "speech_style": {"type": "string"},
            }
            char_full_required = ["action", "original", "translated", "gender", "aliases", "speech_style"]
            char_add = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "add"}, **char_full_props},
                "required": char_full_required,
                "additionalProperties": False,
            }
            char_exists = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "const": "exists"},
                    "original": {"type": "string"},
                    "translated": {"type": "string"},
                },
                "required": ["action", "original", "translated"],
                "additionalProperties": False,
            }
            char_update = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "update"}, **char_full_props},
                "required": char_full_required,
                "additionalProperties": False,
            }
            properties["characters"] = {
                "type": "array",
                "items": {"oneOf": [char_add, char_exists, char_update]},
            }

            place_full_props = {
                "original": {"type": "string"},
                "translated": {"type": "string"},
                "aliases": {"type": "array", "items": alias_item},
            }
            place_full_required = ["action", "original", "translated", "aliases"]
            place_add = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "add"}, **place_full_props},
                "required": place_full_required,
                "additionalProperties": False,
            }
            place_exists = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "const": "exists"},
                    "original": {"type": "string"},
                    "translated": {"type": "string"},
                },
                "required": ["action", "original", "translated"],
                "additionalProperties": False,
            }
            place_update = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "update"}, **place_full_props},
                "required": place_full_required,
                "additionalProperties": False,
            }
            properties["places"] = {
                "type": "array",
                "items": {"oneOf": [place_add, place_exists, place_update]},
            }

            term_full_props = {
                "original": {"type": "string"},
                "translated": {"type": "string"},
                "category": {
                    "type": "string",
                    "enum": [
                        "spell", "weapon", "skill", "technique",
                        "ability", "item", "artifact", "race", "other",
                    ],
                },
                "aliases": {"type": "array", "items": alias_item},
            }
            term_full_required = ["action", "original", "translated", "category", "aliases"]
            term_add = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "add"}, **term_full_props},
                "required": term_full_required,
                "additionalProperties": False,
            }
            term_exists = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "const": "exists"},
                    "original": {"type": "string"},
                    "translated": {"type": "string"},
                },
                "required": ["action", "original", "translated"],
                "additionalProperties": False,
            }
            term_update = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "update"}, **term_full_props},
                "required": term_full_required,
                "additionalProperties": False,
            }
            properties["terms"] = {
                "type": "array",
                "items": {"oneOf": [term_add, term_exists, term_update]},
            }

            required.extend(["characters", "places", "terms"])

        if self.notes_mode:
            properties["notes"] = {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["add", "update", "delete"]},
                        "key": {"type": "string"},
                        "category": {"type": "string", "enum": ["style", "convention", "narrative"]},
                        "rule": {"type": "string"},
                    },
                    "required": ["action", "key", "category", "rule"],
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

        if self.context_mode:
            # Revision shapes use the same all-fields-required workaround as primary
            # update entries (OpenAI strict mode forbids optional fields). Token cost
            # is comparable; revisions are expected to be empty most of the time.
            char_rev_update = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "update"}, **char_full_props},
                "required": char_full_required,
                "additionalProperties": False,
            }
            char_rev_delete = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "const": "delete"},
                    "original": {"type": "string"},
                },
                "required": ["action", "original"],
                "additionalProperties": False,
            }
            place_rev_update = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "update"}, **place_full_props},
                "required": place_full_required,
                "additionalProperties": False,
            }
            place_rev_delete = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "const": "delete"},
                    "original": {"type": "string"},
                },
                "required": ["action", "original"],
                "additionalProperties": False,
            }
            term_rev_update = {
                "type": "object",
                "properties": {"action": {"type": "string", "const": "update"}, **term_full_props},
                "required": term_full_required,
                "additionalProperties": False,
            }
            term_rev_delete = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "const": "delete"},
                    "original": {"type": "string"},
                },
                "required": ["action", "original"],
                "additionalProperties": False,
            }
            properties["incorrect_context_fixes_in_current_response"] = {
                "type": "object",
                "properties": {
                    "characters": {"type": "array", "items": {"oneOf": [char_rev_update, char_rev_delete]}},
                    "places": {"type": "array", "items": {"oneOf": [place_rev_update, place_rev_delete]}},
                    "terms": {"type": "array", "items": {"oneOf": [term_rev_update, term_rev_delete]}},
                },
                "required": ["characters", "places", "terms"],
                "additionalProperties": False,
            }
            required.append("incorrect_context_fixes_in_current_response")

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

    def _attempt_translation(self, base_messages, has_toc=False):
        """Attempt translation with provider fallback and per-provider retries."""
        endpoint_type = self.endpoint_config.get('endpoint_type', 'openrouter')

        # OpenRouter rotates through configured providers; DeepSeek and Custom
        # have a single upstream so we just retry on `None`.
        if endpoint_type == 'openrouter':
            provider_list = self.providers
        else:
            provider_list = [None]

        endpoint_label = {
            'openrouter': 'OpenRouter',
            'deepseek': 'DeepSeek',
            'custom': 'custom endpoint',
        }.get(endpoint_type, endpoint_type)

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

                # Clean up any openrouter-specific stuff that might interfere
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

                    extra_body = {}

                    # Add top_k to extra_body if not 0 (0 means disabled)
                    if self.top_k > 0:
                        extra_body['top_k'] = self.top_k

                    reasoning_enabled = self.reasoning_config.get('enabled', False)

                    if endpoint_type == 'openrouter':
                        if current_provider:
                            extra_body['provider'] = {
                                'order': [current_provider],
                                'allow_fallbacks': False
                            }
                        if reasoning_enabled:
                            r = {}
                            if self.reasoning_config.get('max_tokens', 0) > 0:
                                r['max_tokens'] = self.reasoning_config['max_tokens']
                            else:
                                r['effort'] = self.reasoning_config.get('effort', 'medium')
                            if self.reasoning_config.get('exclude'):
                                r['exclude'] = True
                            extra_body['reasoning'] = r
                    elif endpoint_type == 'deepseek':
                        # DeepSeek v4 thinking mode is enabled by default — toggle explicitly
                        if reasoning_enabled:
                            extra_body['thinking'] = {'type': 'enabled'}
                            request_params['reasoning_effort'] = self.reasoning_config.get('effort', 'high')
                        else:
                            extra_body['thinking'] = {'type': 'disabled'}
                    # custom endpoint: no reasoning, no provider routing

                    # Configure response_format based on json_output_mode
                    if self.json_output_mode == 'json_object':
                        request_params['response_format'] = {'type': 'json_object'}
                    elif self.json_output_mode == 'json_schema':
                        if endpoint_type == 'openrouter':
                            request_params['response_format'] = {
                                'type': 'json_schema',
                                'json_schema': self._build_json_schema(has_toc=has_toc),
                            }
                        else:
                            # Strict json_schema is OpenRouter-only; degrade gracefully
                            request_params['response_format'] = {'type': 'json_object'}

                    if extra_body:
                        request_params['extra_body'] = extra_body

                    client = OpenAI(api_key=self.endpoint_config['api_key'])
                    client.base_url = self.endpoint_config['base_url']

                    # Add extra headers for OpenRouter
                    extra_headers = {}
                    if endpoint_type == 'openrouter':
                        extra_headers = {
                            "HTTP-Referer": "https://github.com/BeetleBonsai798/EpubTranslate",
                            "X-Title": "EpubTranslate"
                        }

                    # Dump the exact payload going to the LLM for inspection.
                    source_label = current_provider if current_provider else endpoint_label
                    print(
                        f"\n{'=' * 78}\n"
                        f"[LLM REQUEST] worker={self.worker_id} model={self.model} "
                        f"source={source_label} attempt={attempt_num}\n"
                        f"{'=' * 78}",
                        flush=True,
                    )
                    for idx, msg in enumerate(messages_for_provider):
                        print(
                            f"\n--- message {idx + 1}/{len(messages_for_provider)} "
                            f"| role={msg.get('role')} ---\n"
                            f"{msg.get('content', '')}",
                            flush=True,
                        )
                    print(f"\n{'=' * 78}\n", flush=True)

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
                    json_data = self.extract_json_from_response(current_response)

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
                            chars_added = set()
                            chars_updated = set()
                            places_added = set()
                            places_updated = set()
                            terms_added = set()
                            terms_updated = set()

                            if 'characters' in json_data:
                                chars_added, chars_updated = self.context_manager.update_characters(json_data['characters'])
                                self.characters_updated.emit()
                            if 'places' in json_data:
                                places_added, places_updated = self.context_manager.update_places(json_data['places'])
                                self.places_updated.emit()
                            if 'terms' in json_data:
                                terms_added, terms_updated = self.context_manager.update_terms(json_data['terms'])
                                self.terms_updated.emit()

                            # Post-translation revisions: model fixes/removes entries it
                            # itself added/updated above. Server gates by the tracking
                            # sets, so revisions targeting glossary entries are dropped.
                            revisions = json_data.get('incorrect_context_fixes_in_current_response') or {}
                            if isinstance(revisions, dict):
                                char_revs = revisions.get('characters') or []
                                place_revs = revisions.get('places') or []
                                term_revs = revisions.get('terms') or []
                                if char_revs:
                                    self.context_manager.revise_characters(char_revs, chars_added, chars_updated)
                                    self.characters_updated.emit()
                                if place_revs:
                                    self.context_manager.revise_places(place_revs, places_added, places_updated)
                                    self.places_updated.emit()
                                if term_revs:
                                    self.context_manager.revise_terms(term_revs, terms_added, terms_updated)
                                    self.terms_updated.emit()

                        if self.notes_mode and 'notes' in json_data:
                            self.context_manager.update_notes(
                                json_data['notes'],
                                update_callback=lambda msg: self.update_progress.emit(f"{msg}\n", self.worker_id, "blue")
                            )
                            self.notes_updated.emit()

                        # Store any TOC entries from the response for caller to pick up
                        self._last_toc_response = json_data.get('toc_entries', None)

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
