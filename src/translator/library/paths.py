"""Filesystem layout for the managed library."""

from pathlib import Path


def default_library_root() -> str:
    """Return the default managed-library root under the user's home directory."""
    return str(Path.home() / ".epub-translator" / "library")


class LibraryPaths:
    """Resolves all on-disk locations for the library and its books."""

    def __init__(self, library_root: str):
        self.root = Path(library_root)

    @property
    def db_path(self) -> Path:
        return self.root / "library.db"

    def book_dir(self, book_id: str) -> Path:
        return self.root / book_id

    def original_epub(self, book_id: str) -> Path:
        return self.book_dir(book_id) / "original.epub"

    def xhtml_dir(self, book_id: str) -> Path:
        return self.book_dir(book_id) / "xhtml"

    def context_dir(self, book_id: str) -> Path:
        return self.book_dir(book_id) / "context"

    def ensure_book_dir(self, book_id: str) -> Path:
        book_dir = self.book_dir(book_id)
        book_dir.mkdir(parents=True, exist_ok=True)
        return book_dir
