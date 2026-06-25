"""SQLite catalog for the library."""

import json
import logging
import sqlite3
import threading
from typing import Any, Dict, List, Optional

from .models import Book, BookMetadata, Chapter

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    authors TEXT NOT NULL DEFAULT '[]',
    description TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    language TEXT NOT NULL DEFAULT '',
    series TEXT NOT NULL DEFAULT '',
    publisher TEXT NOT NULL DEFAULT '',
    source_language TEXT NOT NULL DEFAULT '',
    import_timestamp TEXT NOT NULL DEFAULT '',
    settings_overrides TEXT NOT NULL DEFAULT '{}',
    cover_filename TEXT NOT NULL DEFAULT '',
    source_filename TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS chapters (
    book_id TEXT NOT NULL,
    number INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    spine_href TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    last_error TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (book_id, number),
    FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
);
"""


class LibraryDatabase:
    """Thin SQLite wrapper over the books/chapters catalog."""

    def __init__(self, db_path: str):
        # check_same_thread=False: translation runs on worker QThreads that write
        # chapter status back here. All access is serialized by self._lock.
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._migrate()
        self._lock = threading.RLock()

    def _migrate(self) -> None:
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(books)").fetchall()}
        if "source_filename" not in cols:
            self._conn.execute("ALTER TABLE books ADD COLUMN source_filename TEXT NOT NULL DEFAULT ''")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def insert_book(self, book: Book) -> None:
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    """INSERT INTO books
                       (id, title, authors, description, tags, language, series,
                        publisher, source_language, import_timestamp,
                        settings_overrides, cover_filename, source_filename)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        book.id,
                        book.metadata.title,
                        json.dumps(book.metadata.authors),
                        book.metadata.description,
                        json.dumps(book.metadata.tags),
                        book.metadata.language,
                        book.metadata.series,
                        book.metadata.publisher,
                        book.source_language,
                        book.import_timestamp,
                        json.dumps(book.settings_overrides),
                        book.cover_filename,
                        book.source_filename,
                    ),
                )
                self._conn.executemany(
                    """INSERT INTO chapters
                       (book_id, number, title, spine_href, status, last_error)
                       VALUES (?,?,?,?,?,?)""",
                    [
                        (book.id, c.number, c.title, c.spine_href, c.status, c.last_error)
                        for c in book.chapters
                    ],
                )
        except Exception as e:
            logger.error("insert_book failed: %s", e, exc_info=True)
            raise

    def get_book(self, book_id: str) -> Optional[Book]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM books WHERE id = ?", (book_id,)
            ).fetchone()
            if row is None:
                return None
            return self._row_to_book(row)

    def list_books(self) -> List[Book]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM books ORDER BY import_timestamp, title"
            ).fetchall()
            return [self._row_to_book(r) for r in rows]

    def update_metadata(self, book_id: str, metadata: BookMetadata) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """UPDATE books SET title=?, authors=?, description=?, tags=?,
                   language=?, series=?, publisher=? WHERE id=?""",
                (
                    metadata.title,
                    json.dumps(metadata.authors),
                    metadata.description,
                    json.dumps(metadata.tags),
                    metadata.language,
                    metadata.series,
                    metadata.publisher,
                    book_id,
                ),
            )

    def update_settings_overrides(self, book_id: str, overrides: Dict[str, Any]) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE books SET settings_overrides=? WHERE id=?",
                (json.dumps(overrides), book_id),
            )

    def set_chapter_status(
        self, book_id: str, number: int, status: str, last_error: str = ""
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE chapters SET status=?, last_error=? WHERE book_id=? AND number=?",
                (status, last_error, book_id, number),
            )

    def reset_chapter_statuses(self, book_id: str) -> None:
        """Set every chapter back to 'new' (used when clearing a translation)."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE chapters SET status='new', last_error='' WHERE book_id=?",
                (book_id,),
            )

    def update_cover_filename(self, book_id: str, filename: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE books SET cover_filename=? WHERE id=?", (filename, book_id)
            )

    def update_source_filename(self, book_id: str, source_filename: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE books SET source_filename=? WHERE id=?",
                (source_filename, book_id),
            )

    def find_by_title(self, title: str) -> List[Book]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM books WHERE title = ?", (title,)
            ).fetchall()
            return [self._row_to_book(r) for r in rows]

    def delete_book(self, book_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM books WHERE id=?", (book_id,))

    def _row_to_book(self, row: sqlite3.Row) -> Book:
        metadata = BookMetadata(
            title=row["title"],
            authors=json.loads(row["authors"]),
            description=row["description"],
            tags=json.loads(row["tags"]),
            language=row["language"],
            series=row["series"],
            publisher=row["publisher"],
        )
        book = Book(
            id=row["id"],
            metadata=metadata,
            source_language=row["source_language"],
            import_timestamp=row["import_timestamp"],
            settings_overrides=json.loads(row["settings_overrides"]),
            cover_filename=row["cover_filename"],
            source_filename=row["source_filename"],
        )
        chapter_rows = self._conn.execute(
            "SELECT * FROM chapters WHERE book_id=? ORDER BY number", (row["id"],)
        ).fetchall()
        book.chapters = [
            Chapter(
                number=cr["number"],
                title=cr["title"],
                spine_href=cr["spine_href"],
                status=cr["status"],
                last_error=cr["last_error"],
            )
            for cr in chapter_rows
        ]
        return book
