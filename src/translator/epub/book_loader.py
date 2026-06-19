"""Load a book's original EPUB into the chapter HTML + toc_map the engine expects."""

import logging
from dataclasses import dataclass, field
from typing import Dict, List

from ebooklib import epub

from .epub_importer import _collect_toc_links

logger = logging.getLogger(__name__)


@dataclass
class BookSource:
    chapters_html: List[str] = field(default_factory=list)
    toc_map: Dict[int, List[Dict[str, str]]] = field(default_factory=dict)
    book: "epub.EpubBook" = None


def load_book_source(original_epub_path: str) -> BookSource:
    try:
        book = epub.read_epub(original_epub_path)
    except Exception as e:
        logger.error("Failed to read EPUB %s: %s", original_epub_path, e, exc_info=True)
        raise

    html_items = [i for i in book.get_items() if isinstance(i, epub.EpubHtml)]
    chapters_html = [item.content.decode("utf-8") for item in html_items]
    file_to_number = {item.file_name: i for i, item in enumerate(html_items, start=1)}

    links = []
    for entry in book.toc:
        _collect_toc_links(entry, links)

    toc_map: Dict[int, List[Dict[str, str]]] = {}
    for link in links:
        href = link.href or ""
        file_path = href.split("#")[0] if "#" in href else href
        for fname, number in file_to_number.items():
            if fname == file_path or fname.endswith("/" + file_path) or file_path.endswith("/" + fname):
                toc_map.setdefault(number, []).append(
                    {"original": link.title or "", "href": link.href or ""}
                )
                break

    return BookSource(chapters_html=chapters_html, toc_map=toc_map, book=book)
