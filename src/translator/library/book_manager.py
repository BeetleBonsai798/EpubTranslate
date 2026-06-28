"""The library: imports, lists, and deletes books; owns the catalog + folders."""

import logging
import os
import shutil
import uuid
from datetime import datetime
from typing import Callable, List, Optional

from ..epub.epub_importer import import_epub
from .database import LibraryDatabase
from .models import Book, BookMetadata
from .paths import LibraryPaths, default_library_root

logger = logging.getLogger(__name__)


class DuplicateBookError(Exception):
    """Raised when importing a book that already exists in the library."""

    def __init__(self, existing_book: Book):
        self.book = existing_book
        super().__init__(
            f'"{existing_book.metadata.title}" is already in the library'
        )


class BookManager:
    """Owns the managed library folder and SQLite catalog."""

    def __init__(
        self,
        library_root: Optional[str] = None,
        id_factory: Optional[Callable[[], str]] = None,
    ):
        self.paths = LibraryPaths(library_root or default_library_root())
        self.paths.root.mkdir(parents=True, exist_ok=True)
        self._id_factory = id_factory or (lambda: uuid.uuid4().hex)
        self._db = LibraryDatabase(str(self.paths.db_path))

    def import_book(self, epub_path: str) -> Book:
        imported = import_epub(epub_path)
        source_stem = os.path.splitext(os.path.basename(epub_path))[0]

        existing = self._db.find_by_title(imported.metadata.title)
        if existing:
            book = existing[0]
            if not book.source_filename:
                self._db.update_source_filename(book.id, source_stem)
                book.source_filename = source_stem
            raise DuplicateBookError(book)

        book_id = self._id_factory()
        book_dir = self.paths.ensure_book_dir(book_id)

        shutil.copyfile(epub_path, str(self.paths.original_epub(book_id)))

        cover_filename = ""
        if imported.cover is not None:
            src_name, data = imported.cover
            cover_filename = "cover" + os.path.splitext(src_name)[1].lower()
            with open(book_dir / cover_filename, "wb") as f:
                f.write(data)

        book = Book(
            id=book_id,
            metadata=imported.metadata,
            source_language=imported.metadata.language,
            import_timestamp=datetime.now().isoformat(timespec="seconds"),
            cover_filename=cover_filename,
            source_filename=source_stem,
            chapters=imported.chapters,
        )
        self._db.insert_book(book)
        return book

    def list_books(self) -> List[Book]:
        return self._db.list_books()

    def get_book(self, book_id: str) -> Optional[Book]:
        return self._db.get_book(book_id)

    def update_metadata(self, book_id: str, metadata: BookMetadata) -> None:
        self._db.update_metadata(book_id, metadata)

    def update_settings_overrides(self, book_id: str, overrides: dict) -> None:
        self._db.update_settings_overrides(book_id, overrides)

    def set_cover(self, book_id: str, src_image_path: str) -> str:
        ext = os.path.splitext(src_image_path)[1].lower() or ".jpg"
        filename = "cover" + ext
        dest = self.paths.ensure_book_dir(book_id) / filename
        shutil.copyfile(src_image_path, str(dest))
        self._db.update_cover_filename(book_id, filename)
        return filename

    def set_chapter_status(
        self, book_id: str, number: int, status: str, last_error: str = ""
    ) -> None:
        self._db.set_chapter_status(book_id, number, status, last_error)

    def clear_translation(self, book_id: str) -> None:
        """Delete translated XHTML + context data; reset chapters to 'new'.

        The original EPUB, cover, metadata and settings overrides are kept.
        """
        for folder in (self.paths.xhtml_dir(book_id), self.paths.context_dir(book_id)):
            if folder.exists():
                try:
                    shutil.rmtree(str(folder))
                except OSError as e:
                    logger.error("Failed to remove %s: %s", folder, e, exc_info=True)
                    raise
        self._db.reset_chapter_statuses(book_id)

    def delete_chapter_translations(self, book_id: str, numbers) -> None:
        """Delete the translated XHTML for specific chapters; reset them to 'new'.

        Book-wide context (glossary) is left untouched — it is cumulative and
        not attributable to a single chapter.
        """
        xhtml_dir = self.paths.xhtml_dir(book_id)
        for number in numbers:
            xhtml_file = xhtml_dir / f"{number}.xhtml"
            if xhtml_file.exists():
                try:
                    xhtml_file.unlink()
                except OSError as e:
                    logger.error("Failed to remove %s: %s", xhtml_file, e, exc_info=True)
                    raise
            self._db.set_chapter_status(book_id, number, "new", "")

    def import_translation_data(self, book_id: str, source_folder: str) -> int:
        """Copy xhtml/ and context/ from *source_folder* into the book's library dir.

        Returns the number of chapters marked as done.
        """
        from pathlib import Path
        src = Path(source_folder)
        marked = 0

        for dir_name, dest_dir in [
            ("xhtml", self.paths.xhtml_dir(book_id)),
            ("context", self.paths.context_dir(book_id)),
        ]:
            src_dir = src / dir_name
            if not src_dir.exists():
                continue
            if dest_dir.exists():
                shutil.rmtree(str(dest_dir))
            shutil.copytree(str(src_dir), str(dest_dir))

        xhtml_dir = self.paths.xhtml_dir(book_id)
        if xhtml_dir.exists():
            for f in xhtml_dir.iterdir():
                if f.suffix == ".xhtml" and f.stem.isdigit():
                    self._db.set_chapter_status(book_id, int(f.stem), "done", "")
                    marked += 1

        return marked

    def delete_book(self, book_id: str) -> None:
        self._db.delete_book(book_id)
        book_dir = self.paths.book_dir(book_id)
        if book_dir.exists():
            try:
                shutil.rmtree(str(book_dir))
            except OSError as e:
                logger.error("Failed to remove book dir %s: %s", book_dir, e, exc_info=True)
                raise

    def close(self) -> None:
        self._db.close()
