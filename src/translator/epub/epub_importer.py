"""Read metadata, chapters, and cover from an EPUB on import."""

import logging
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import ebooklib
from ebooklib import epub

from ..library.models import BookMetadata, Chapter

logger = logging.getLogger(__name__)


@dataclass
class ImportedEpub:
    metadata: BookMetadata
    chapters: List[Chapter] = field(default_factory=list)
    cover: Optional[Tuple[str, bytes]] = None


def _first(values) -> str:
    """Return the first metadata value string, or '' if absent."""
    return values[0][0] if values else ""


def _all(values) -> List[str]:
    return [v[0] for v in values] if values else []


def _safe_meta(book: epub.EpubBook, namespace, name):
    """get_metadata that returns [] instead of raising when the namespace is absent."""
    try:
        return book.get_metadata(namespace, name) or []
    except KeyError:
        return []


def read_metadata(book: epub.EpubBook) -> BookMetadata:
    series = ""
    # Calibre stores series under OPF custom meta name="calibre:series".
    for value, attrs in _safe_meta(book, "OPF", "calibre:series"):
        series = value
        break
    if not series:
        # Some books store it as a plain meta with that name.
        for value, attrs in _safe_meta(book, None, "meta"):
            if isinstance(attrs, dict) and attrs.get("name") == "calibre:series":
                series = attrs.get("content", "")
                break

    return BookMetadata(
        title=_first(book.get_metadata("DC", "title")),
        authors=_all(book.get_metadata("DC", "creator")),
        description=_first(book.get_metadata("DC", "description")),
        tags=_all(book.get_metadata("DC", "subject")),
        language=_first(book.get_metadata("DC", "language")),
        series=series,
        publisher=_first(book.get_metadata("DC", "publisher")),
    )


def _collect_toc_links(toc_item, results):
    """Flatten ebooklib TOC (Links and (section, children) tuples) into a list of Links."""
    if isinstance(toc_item, epub.Link):
        results.append(toc_item)
    elif isinstance(toc_item, tuple):
        section, children = toc_item
        if isinstance(section, epub.Link):
            results.append(section)
        for child in children:
            _collect_toc_links(child, results)


def _build_title_map(book: epub.EpubBook, file_to_number) -> dict:
    """Map chapter_number -> display title from the nav TOC (first match wins)."""
    links = []
    for item in book.toc:
        _collect_toc_links(item, links)
    title_map = {}
    for link in links:
        href = link.href or ""
        file_path = href.split("#")[0] if "#" in href else href
        for fname, number in file_to_number.items():
            if fname == file_path or fname.endswith("/" + file_path) or file_path.endswith("/" + fname):
                if number not in title_map:
                    title_map[number] = link.title or ""
                break
    return title_map


def read_chapters(book: epub.EpubBook) -> List[Chapter]:
    html_items = [
        item for item in book.get_items() if isinstance(item, epub.EpubHtml)
    ]
    file_to_number = {item.file_name: i for i, item in enumerate(html_items, start=1)}
    title_map = _build_title_map(book, file_to_number)
    return [
        Chapter(
            number=i,
            title=title_map.get(i, ""),
            spine_href=item.file_name,
            status="new",
        )
        for i, item in enumerate(html_items, start=1)
    ]


def extract_cover_bytes(book: epub.EpubBook) -> Optional[Tuple[str, bytes]]:
    # 1. Items explicitly typed as cover.
    for item in book.get_items_of_type(ebooklib.ITEM_COVER):
        return (item.file_name, item.get_content())
    # 2. Image item flagged with the 'cover-image' property.
    for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
        props = getattr(item, "properties", []) or []
        if "cover-image" in props:
            return (item.file_name, item.get_content())
    # 3. meta name="cover" -> referenced item id.
    cover_id = ""
    for value, attrs in _safe_meta(book, None, "meta"):
        if isinstance(attrs, dict) and attrs.get("name") == "cover":
            cover_id = attrs.get("content", "")
            break
    if cover_id:
        item = book.get_item_with_id(cover_id)
        if item is not None:
            return (item.file_name, item.get_content())
    # 4. Fallback: first image.
    for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
        return (item.file_name, item.get_content())
    return None


def import_epub(epub_path: str) -> ImportedEpub:
    try:
        book = epub.read_epub(epub_path)
    except Exception as e:
        logger.error("Failed to read EPUB %s: %s", epub_path, e, exc_info=True)
        raise
    return ImportedEpub(
        metadata=read_metadata(book),
        chapters=read_chapters(book),
        cover=extract_cover_bytes(book),
    )
