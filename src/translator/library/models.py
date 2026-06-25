"""Dataclasses for library catalog entities."""

from dataclasses import dataclass, field
from typing import Any, Dict, List

CHAPTER_STATUSES = ("new", "queued", "translating", "done", "failed")


@dataclass
class Chapter:
    """One spine HTML document, numbered positionally (1-indexed)."""
    number: int
    title: str = ""
    spine_href: str = ""
    status: str = "new"
    last_error: str = ""

    @property
    def is_done(self) -> bool:
        return self.status == "done"


@dataclass
class BookMetadata:
    """Editable EPUB metadata."""
    title: str = ""
    authors: List[str] = field(default_factory=list)
    description: str = ""
    tags: List[str] = field(default_factory=list)
    language: str = ""
    series: str = ""
    publisher: str = ""


@dataclass
class Book:
    """A library book: catalog record + chapter list."""
    id: str
    metadata: BookMetadata
    source_language: str = ""
    import_timestamp: str = ""
    settings_overrides: Dict[str, Any] = field(default_factory=dict)
    cover_filename: str = ""
    source_filename: str = ""
    chapters: List[Chapter] = field(default_factory=list)
