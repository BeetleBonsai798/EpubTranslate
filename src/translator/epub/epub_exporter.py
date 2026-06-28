"""Build the final translated EPUB from the original + translated content."""

import logging
import os
from typing import Dict

from ebooklib import epub

from ..library.models import BookMetadata

logger = logging.getLogger(__name__)


class EpubExporter:
    """Mutates a copy of the original EPUB with translated content/metadata."""

    def __init__(self, original_epub_path: str):
        self.book = epub.read_epub(original_epub_path)
        self.html_items = [
            item for item in self.book.get_items() if isinstance(item, epub.EpubHtml)
        ]
        # Map spine file_name -> chapter number (1-indexed), matching the importer.
        self._file_to_number = {
            item.file_name: i for i, item in enumerate(self.html_items, start=1)
        }

    def apply_translated_xhtml(self, xhtml_folder: str) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        for i, item in enumerate(self.html_items, start=1):
            xhtml_path = os.path.join(xhtml_folder, f"{i}.xhtml")
            if os.path.exists(xhtml_path):
                with open(xhtml_path, "r", encoding="utf-8") as f:
                    translated = f.read()
                item.set_content(translated.encode("utf-8"))
                mapping[item.file_name] = translated
        return mapping

    def apply_metadata(self, metadata: BookMetadata) -> None:
        # Clear the DC fields we manage, then set the edited values.
        dc = self.book.metadata.get("http://purl.org/dc/elements/1.1/", {})
        for key in ("title", "creator", "description", "subject", "publisher", "language"):
            dc.pop(key, None)

        if metadata.title:
            self.book.set_title(metadata.title)
        for author in metadata.authors:
            self.book.add_author(author)
        if metadata.description:
            self.book.add_metadata("DC", "description", metadata.description)
        for tag in metadata.tags:
            self.book.add_metadata("DC", "subject", tag)
        if metadata.publisher:
            self.book.add_metadata("DC", "publisher", metadata.publisher)
        # Output is always an English translation; metadata.language holds the
        # source language (e.g. "ja"), so never carry it into the built EPUB.
        self.book.set_language("en")

    def apply_cover(self, cover_path: str) -> None:
        if not cover_path or not os.path.exists(cover_path):
            return
        with open(cover_path, "rb") as f:
            data = f.read()
        for item in self.book.get_items():
            props = getattr(item, "properties", []) or []
            is_cover = "cover-image" in props or getattr(item, "id", "") == "cover"
            if is_cover and isinstance(item, epub.EpubItem):
                item.set_content(data)
                return

    def apply_toc_titles(self, toc_titles: Dict[int, str]) -> None:
        number_to_file = {n: f for f, n in self._file_to_number.items()}

        def rewrite(item):
            if isinstance(item, epub.Link):
                self._rewrite_link(item, toc_titles, number_to_file)
            elif isinstance(item, tuple):
                section, children = item
                if isinstance(section, epub.Link):
                    self._rewrite_link(section, toc_titles, number_to_file)
                for child in children:
                    rewrite(child)

        new_toc = list(self.book.toc)
        for entry in new_toc:
            rewrite(entry)
        self.book.toc = tuple(new_toc)

    def _rewrite_link(self, link, toc_titles, number_to_file) -> None:
        href = link.href or ""
        file_path = href.split("#")[0] if "#" in href else href
        for number, title in toc_titles.items():
            fname = number_to_file.get(number, "")
            if fname and (fname == file_path or fname.endswith("/" + file_path)
                          or file_path.endswith("/" + fname)):
                link.title = title
                return

    def _ensure_toc_uids(self) -> None:
        """ebooklib's NCX writer requires every TOC Link to have a non-empty uid;
        round-tripped EPUBs can come back with uid=None. Assign stable fallbacks."""
        counter = [0]

        def fix(item):
            if isinstance(item, epub.Link):
                if not getattr(item, "uid", None):
                    counter[0] += 1
                    item.uid = f"toc-{counter[0]}"
            elif isinstance(item, tuple):
                section, children = item
                if isinstance(section, epub.Link) and not getattr(section, "uid", None):
                    counter[0] += 1
                    section.uid = f"toc-{counter[0]}"
                for child in children:
                    fix(child)

        for entry in self.book.toc:
            fix(entry)

    def write(self, output_path: str) -> None:
        try:
            self._ensure_toc_uids()
            epub.write_epub(output_path, self.book)
        except Exception as e:
            logger.error("Failed to write EPUB %s: %s", output_path, e, exc_info=True)
            raise
