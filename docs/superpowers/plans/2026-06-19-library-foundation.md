# Library Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the headless data foundation for the multi-book library: SQLite catalog, data models, EPUB importer (metadata + cover + chapters + nav-TOC titles), `BookManager`, and a refactored EPUB exporter that applies edited metadata, cover, and translated TOC titles.

**Architecture:** A managed library folder (default `~/.epub-translator/library/`) holds a SQLite catalog (`library.db`) plus one folder per book (`{book_id}/`) containing the imported `original.epub`, extracted `cover.*`, and (later) `xhtml/` + `context/`. The catalog stores book metadata, per-chapter status, and per-book setting overrides. All classes accept an injectable `library_root` so tests run against a temp directory. No Qt, no network — fully unit-testable.

**Tech Stack:** Python 3.9+, `ebooklib` (EPUB read/write), `sqlite3` (stdlib), `pytest` (new dev dependency). This plan reuses the existing `collect_toc_links` recursion pattern from `main_window.py:1696-1708` and refactors `EpubRebuilder` (`src/translator/core/epub_rebuilder.py`).

## Global Constraints

- Python `requires-python = ">=3.9"` — no 3.10+ only syntax (use `typing.List`/`Optional`, not `list[...]` in annotations that are evaluated; dataclass field defaults via `field(default_factory=...)`).
- No backwards compatibility with the old single-book layout; do NOT import existing `*_translated/` folders.
- Never add AI/Claude attribution or `Co-Authored-By` lines in commits.
- try/except blocks must print the stack trace AND error to the terminal (use `logging.error(..., exc_info=True)` or `traceback.print_exc()`), not only to UI.
- Do NOT run the GUI app; this plan is headless and verified via pytest.
- Chapter numbering is 1-indexed and positional over `EpubHtml` items in `book.get_items()` order — identical to the current engine, so translated `xhtml/{n}.xhtml` stays compatible.
- SQLite is the catalog; per-book working data (xhtml, context JSON) stays on disk in the book folder.

---

### Task 1: Test scaffolding, pytest dependency, and library paths

**Files:**
- Modify: `pyproject.toml:40-50` (add `[project.optional-dependencies]` with pytest)
- Create: `src/translator/library/__init__.py`
- Create: `src/translator/library/paths.py`
- Create: `tests/__init__.py`
- Create: `tests/library/__init__.py`
- Create: `tests/conftest.py`
- Test: `tests/library/test_paths.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `LibraryPaths(library_root: str)` with attributes/methods:
    - `.root: Path`
    - `.db_path -> Path` (`{root}/library.db`)
    - `.book_dir(book_id: str) -> Path` (`{root}/{book_id}`)
    - `.original_epub(book_id: str) -> Path` (`{root}/{book_id}/original.epub`)
    - `.xhtml_dir(book_id: str) -> Path` (`{root}/{book_id}/xhtml`)
    - `.context_dir(book_id: str) -> Path` (`{root}/{book_id}/context`)
    - `.ensure_book_dir(book_id: str) -> Path` (creates `{root}/{book_id}` and returns it)
    - `default_library_root() -> str` module function returning `str(Path.home() / ".epub-translator" / "library")`.

- [ ] **Step 1: Add pytest optional-dependency group**

In `pyproject.toml`, immediately after the `dependencies = [...]` array (after line 50) add:

```toml
[project.optional-dependencies]
dev = [
    "pytest>=8.0",
]
```

- [ ] **Step 2: Create package + test `__init__.py` files**

Create `src/translator/library/__init__.py` with content:

```python
"""Multi-book library layer: catalog, models, import/export, scheduling."""
```

Create `tests/__init__.py` (empty file, single newline) and `tests/library/__init__.py` (empty file, single newline).

- [ ] **Step 3: Write the failing test**

Create `tests/library/test_paths.py`:

```python
from pathlib import Path

from src.translator.library.paths import LibraryPaths, default_library_root


def test_paths_derives_all_locations(tmp_path):
    paths = LibraryPaths(str(tmp_path / "lib"))
    assert paths.root == tmp_path / "lib"
    assert paths.db_path == tmp_path / "lib" / "library.db"
    assert paths.book_dir("abc") == tmp_path / "lib" / "abc"
    assert paths.original_epub("abc") == tmp_path / "lib" / "abc" / "original.epub"
    assert paths.xhtml_dir("abc") == tmp_path / "lib" / "abc" / "xhtml"
    assert paths.context_dir("abc") == tmp_path / "lib" / "abc" / "context"


def test_ensure_book_dir_creates_directory(tmp_path):
    paths = LibraryPaths(str(tmp_path / "lib"))
    created = paths.ensure_book_dir("abc")
    assert created.is_dir()
    assert created == tmp_path / "lib" / "abc"


def test_default_library_root_under_home():
    root = default_library_root()
    assert root.endswith(str(Path(".epub-translator") / "library"))
```

- [ ] **Step 4: Run test to verify it fails**

Run: `python -m pytest tests/library/test_paths.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.library.paths'`.

- [ ] **Step 5: Create `conftest.py` so `src` imports resolve**

Create `tests/conftest.py`:

```python
import sys
from pathlib import Path

# Ensure the project root is importable so `import src.translator...` works.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
```

- [ ] **Step 6: Implement `paths.py`**

Create `src/translator/library/paths.py`:

```python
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
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_paths.py -v`
Expected: 3 passed.

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml src/translator/library/__init__.py src/translator/library/paths.py tests/__init__.py tests/library/__init__.py tests/conftest.py tests/library/test_paths.py
git commit -m "feat(library): library paths + pytest scaffolding"
```

---

### Task 2: Data models

**Files:**
- Create: `src/translator/library/models.py`
- Test: `tests/library/test_models.py`

**Interfaces:**
- Consumes: nothing.
- Produces (dataclasses in `models.py`):
  - `Chapter(number: int, title: str = "", spine_href: str = "", status: str = "new", last_error: str = "")`
  - `BookMetadata(title: str = "", authors: List[str] = [], description: str = "", tags: List[str] = [], language: str = "", series: str = "", publisher: str = "")` (list defaults via `field(default_factory=list)`)
  - `Book(id: str, metadata: BookMetadata, source_language: str = "", import_timestamp: str = "", settings_overrides: Dict[str, Any] = {}, cover_filename: str = "", chapters: List[Chapter] = [])`
  - Module constants: `CHAPTER_STATUSES = ("new", "queued", "translating", "done", "failed")`
  - `Chapter.is_done -> bool` property (`status == "done"`).

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_models.py`:

```python
from src.translator.library.models import (
    Book,
    BookMetadata,
    Chapter,
    CHAPTER_STATUSES,
)


def test_chapter_defaults():
    ch = Chapter(number=1)
    assert ch.number == 1
    assert ch.title == ""
    assert ch.status == "new"
    assert ch.is_done is False


def test_chapter_is_done():
    assert Chapter(number=2, status="done").is_done is True


def test_chapter_statuses_constant():
    assert CHAPTER_STATUSES == ("new", "queued", "translating", "done", "failed")


def test_book_metadata_independent_list_defaults():
    a = BookMetadata()
    b = BookMetadata()
    a.authors.append("X")
    assert b.authors == []  # default_factory, not shared mutable default


def test_book_holds_metadata_and_chapters():
    book = Book(id="abc", metadata=BookMetadata(title="t"))
    book.chapters.append(Chapter(number=1, title="Prologue"))
    assert book.id == "abc"
    assert book.metadata.title == "t"
    assert book.chapters[0].title == "Prologue"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_models.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.library.models'`.

- [ ] **Step 3: Implement `models.py`**

Create `src/translator/library/models.py`:

```python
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
    chapters: List[Chapter] = field(default_factory=list)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_models.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/translator/library/models.py tests/library/test_models.py
git commit -m "feat(library): Book/Chapter/BookMetadata data models"
```

---

### Task 3: SQLite catalog database

**Files:**
- Create: `src/translator/library/database.py`
- Test: `tests/library/test_database.py`

**Interfaces:**
- Consumes: `models.Book`, `models.BookMetadata`, `models.Chapter` (Task 2); `LibraryPaths` (Task 1).
- Produces:
  - `LibraryDatabase(db_path: str)` — opens/creates SQLite at `db_path`, runs schema on init.
    - `.insert_book(book: Book) -> None` (inserts book row + all its chapter rows in one transaction)
    - `.get_book(book_id: str) -> Optional[Book]` (returns Book with chapters loaded, or None)
    - `.list_books() -> List[Book]` (all books, chapters loaded, ordered by `import_timestamp` then `title`)
    - `.update_metadata(book_id: str, metadata: BookMetadata) -> None`
    - `.update_settings_overrides(book_id: str, overrides: Dict[str, Any]) -> None`
    - `.set_chapter_status(book_id: str, number: int, status: str, last_error: str = "") -> None`
    - `.delete_book(book_id: str) -> None` (deletes book row; chapters cascade)
    - `.close() -> None`
  - Lists/dicts are stored as JSON text columns (authors, tags, settings_overrides).

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_database.py`:

```python
from src.translator.library.database import LibraryDatabase
from src.translator.library.models import Book, BookMetadata, Chapter


def make_book(book_id="abc"):
    book = Book(
        id=book_id,
        metadata=BookMetadata(
            title="Genius Gene",
            authors=["Author A"],
            description="desc",
            tags=["fantasy", "isekai"],
            language="ja",
            series="S",
            publisher="P",
        ),
        source_language="ja",
        import_timestamp="2026-06-19T00:00:00",
        cover_filename="cover.jpg",
    )
    book.chapters = [
        Chapter(number=1, title="Prologue", spine_href="ch1.xhtml"),
        Chapter(number=2, title="One", spine_href="ch2.xhtml", status="done"),
    ]
    return book


def test_insert_and_get_roundtrip(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    got = db.get_book("abc")
    assert got is not None
    assert got.metadata.title == "Genius Gene"
    assert got.metadata.authors == ["Author A"]
    assert got.metadata.tags == ["fantasy", "isekai"]
    assert got.cover_filename == "cover.jpg"
    assert len(got.chapters) == 2
    assert got.chapters[0].title == "Prologue"
    assert got.chapters[1].status == "done"
    db.close()


def test_get_missing_returns_none(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    assert db.get_book("nope") is None
    db.close()


def test_list_books(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book("a"))
    db.insert_book(make_book("b"))
    books = db.list_books()
    assert {b.id for b in books} == {"a", "b"}
    db.close()


def test_set_chapter_status(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    db.set_chapter_status("abc", 1, "failed", "boom")
    got = db.get_book("abc")
    assert got.chapters[0].status == "failed"
    assert got.chapters[0].last_error == "boom"
    db.close()


def test_update_metadata_and_overrides(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    db.update_metadata("abc", BookMetadata(title="New", authors=["Z"]))
    db.update_settings_overrides("abc", {"context_mode": True})
    got = db.get_book("abc")
    assert got.metadata.title == "New"
    assert got.metadata.authors == ["Z"]
    assert got.settings_overrides == {"context_mode": True}
    db.close()


def test_delete_book_cascades_chapters(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    db.delete_book("abc")
    assert db.get_book("abc") is None
    db.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_database.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.library.database'`.

- [ ] **Step 3: Implement `database.py`**

Create `src/translator/library/database.py`:

```python
"""SQLite catalog for the library."""

import json
import logging
import sqlite3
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
    cover_filename TEXT NOT NULL DEFAULT ''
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
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def insert_book(self, book: Book) -> None:
        try:
            with self._conn:
                self._conn.execute(
                    """INSERT INTO books
                       (id, title, authors, description, tags, language, series,
                        publisher, source_language, import_timestamp,
                        settings_overrides, cover_filename)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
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
        row = self._conn.execute(
            "SELECT * FROM books WHERE id = ?", (book_id,)
        ).fetchone()
        if row is None:
            return None
        return self._row_to_book(row)

    def list_books(self) -> List[Book]:
        rows = self._conn.execute(
            "SELECT * FROM books ORDER BY import_timestamp, title"
        ).fetchall()
        return [self._row_to_book(r) for r in rows]

    def update_metadata(self, book_id: str, metadata: BookMetadata) -> None:
        with self._conn:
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
        with self._conn:
            self._conn.execute(
                "UPDATE books SET settings_overrides=? WHERE id=?",
                (json.dumps(overrides), book_id),
            )

    def set_chapter_status(
        self, book_id: str, number: int, status: str, last_error: str = ""
    ) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE chapters SET status=?, last_error=? WHERE book_id=? AND number=?",
                (status, last_error, book_id, number),
            )

    def delete_book(self, book_id: str) -> None:
        with self._conn:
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_database.py -v`
Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add src/translator/library/database.py tests/library/test_database.py
git commit -m "feat(library): SQLite catalog database"
```

---

### Task 4: EPUB importer

**Files:**
- Create: `src/translator/epub/__init__.py`
- Create: `src/translator/epub/epub_importer.py`
- Test: `tests/library/test_epub_importer.py`

**Interfaces:**
- Consumes: `models.BookMetadata`, `models.Chapter` (Task 2).
- Produces:
  - `read_metadata(book: "ebooklib.epub.EpubBook") -> BookMetadata` (title, authors, description, tags from DC:subject, language, publisher, series best-effort from calibre meta).
  - `read_chapters(book) -> List[Chapter]` (1-indexed over EpubHtml items; titles from nav TOC mapping).
  - `extract_cover_bytes(book) -> Optional[Tuple[str, bytes]]` (returns `(filename, data)` of the cover image, or None).
  - `ImportedEpub` dataclass: `metadata: BookMetadata`, `chapters: List[Chapter]`, `cover: Optional[Tuple[str, bytes]]`.
  - `import_epub(epub_path: str) -> ImportedEpub` (top-level: reads the EPUB once and returns everything).

- [ ] **Step 1: Create `src/translator/epub/__init__.py`**

```python
"""EPUB import/export."""
```

- [ ] **Step 2: Write the failing test (with an EPUB fixture builder)**

Create `tests/library/test_epub_importer.py`:

```python
import ebooklib
from ebooklib import epub

from src.translator.epub.epub_importer import (
    ImportedEpub,
    import_epub,
    read_chapters,
    read_metadata,
)


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-123")
    book.set_title("テスト本")
    book.set_language("ja")
    book.add_author("山田太郎")
    book.add_metadata("DC", "description", "説明文")
    book.add_metadata("DC", "subject", "fantasy")
    book.add_metadata("DC", "subject", "isekai")
    book.add_metadata("DC", "publisher", "出版社")

    c1 = epub.EpubHtml(title="Prologue", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    c2 = epub.EpubHtml(title="Chapter One", file_name="ch2.xhtml", lang="ja")
    c2.content = "<html><body><p>本文2</p></body></html>"
    book.add_item(c1)
    book.add_item(c2)

    cover_data = b"\xff\xd8\xff\xe0FAKEJPEG"
    book.set_cover("cover.jpg", cover_data)

    book.toc = (
        epub.Link("ch1.xhtml", "Prologue", "ch1"),
        epub.Link("ch2.xhtml", "Chapter One", "ch2"),
    )
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]

    epub.write_epub(str(path), book)
    return str(path)


def test_read_metadata(tmp_path):
    p = build_epub(tmp_path / "t.epub")
    book = epub.read_epub(p)
    md = read_metadata(book)
    assert md.title == "テスト本"
    assert md.authors == ["山田太郎"]
    assert md.description == "説明文"
    assert "fantasy" in md.tags and "isekai" in md.tags
    assert md.language == "ja"
    assert md.publisher == "出版社"


def test_read_chapters_numbered_with_titles(tmp_path):
    p = build_epub(tmp_path / "t.epub")
    book = epub.read_epub(p)
    chapters = read_chapters(book)
    # ch1.xhtml and ch2.xhtml are the EpubHtml content docs (nav is EpubNav, excluded)
    numbers = [c.number for c in chapters]
    assert numbers == list(range(1, len(chapters) + 1))
    titles = {c.spine_href: c.title for c in chapters}
    assert titles.get("ch1.xhtml") == "Prologue"
    assert titles.get("ch2.xhtml") == "Chapter One"
    assert all(c.status == "new" for c in chapters)


def test_import_epub_returns_everything(tmp_path):
    p = build_epub(tmp_path / "t.epub")
    result = import_epub(p)
    assert isinstance(result, ImportedEpub)
    assert result.metadata.title == "テスト本"
    assert len(result.chapters) >= 2
    assert result.cover is not None
    filename, data = result.cover
    assert filename.endswith(".jpg")
    assert data.startswith(b"\xff\xd8")
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python -m pytest tests/library/test_epub_importer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.epub.epub_importer'`.

- [ ] **Step 4: Implement `epub_importer.py`**

Create `src/translator/epub/epub_importer.py`:

```python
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


def read_metadata(book: epub.EpubBook) -> BookMetadata:
    series = ""
    # Calibre stores series under OPF custom meta name="calibre:series".
    for value, attrs in book.get_metadata("OPF", "calibre:series") or []:
        series = value
        break
    if not series:
        # Some books store it as a plain meta with that name.
        for value, attrs in book.get_metadata(None, "meta") or []:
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
    for value, attrs in book.get_metadata(None, "meta") or []:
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_epub_importer.py -v`
Expected: 3 passed.

> Note: if `read_chapters` returns 3 chapters because the EpubNav doc is also an `EpubHtml`, the `numbers == list(range(1, len+1))` and `spine_href` title assertions still hold because they key by file name. This matches engine behavior (nav docs occupy a chapter slot today too).

- [ ] **Step 6: Commit**

```bash
git add src/translator/epub/__init__.py src/translator/epub/epub_importer.py tests/library/test_epub_importer.py
git commit -m "feat(epub): EPUB importer (metadata, chapters, cover)"
```

---

### Task 5: BookManager

**Files:**
- Create: `src/translator/library/book_manager.py`
- Test: `tests/library/test_book_manager.py`

**Interfaces:**
- Consumes: `LibraryPaths` (Task 1), `LibraryDatabase` (Task 3), `Book`/`BookMetadata`/`Chapter` (Task 2), `import_epub`/`ImportedEpub` (Task 4).
- Produces:
  - `BookManager(library_root: Optional[str] = None, id_factory: Optional[Callable[[], str]] = None)` — creates `LibraryPaths` (defaulting via `default_library_root()`), ensures root exists, opens `LibraryDatabase`. `id_factory` defaults to `lambda: uuid.uuid4().hex` (injectable for deterministic tests).
    - `.import_book(epub_path: str) -> Book` — generates id, ensures book dir, copies source EPUB to `original.epub`, writes cover file, persists Book+chapters to DB, returns the Book.
    - `.list_books() -> List[Book]`
    - `.get_book(book_id: str) -> Optional[Book]`
    - `.update_metadata(book_id: str, metadata: BookMetadata) -> None`
    - `.set_chapter_status(book_id, number, status, last_error="") -> None`
    - `.delete_book(book_id: str) -> None` — removes DB row AND the book's folder on disk.
    - `.close() -> None`
    - `.paths: LibraryPaths` (exposed for the engine/exporter to locate xhtml/context dirs).

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_book_manager.py` (reuses the `build_epub` fixture builder — copy it in, since tasks may be read out of order):

```python
import itertools

import ebooklib
from ebooklib import epub

from src.translator.library.book_manager import BookManager


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-123")
    book.set_title("テスト本")
    book.set_language("ja")
    book.add_author("山田太郎")
    book.add_metadata("DC", "description", "説明文")
    book.add_metadata("DC", "subject", "fantasy")
    c1 = epub.EpubHtml(title="Prologue", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    c2 = epub.EpubHtml(title="Chapter One", file_name="ch2.xhtml", lang="ja")
    c2.content = "<html><body><p>本文2</p></body></html>"
    book.add_item(c1)
    book.add_item(c2)
    book.set_cover("cover.jpg", b"\xff\xd8\xff\xe0FAKEJPEG")
    book.toc = (epub.Link("ch1.xhtml", "Prologue", "ch1"),
                epub.Link("ch2.xhtml", "Chapter One", "ch2"))
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]
    epub.write_epub(str(path), book)
    return str(path)


def make_manager(tmp_path):
    counter = itertools.count()
    return BookManager(
        library_root=str(tmp_path / "lib"),
        id_factory=lambda: f"book{next(counter)}",
    )


def test_import_book_persists_and_copies_files(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    book = mgr.import_book(src)

    assert book.id == "book0"
    assert book.metadata.title == "テスト本"
    assert len(book.chapters) >= 2

    # Original EPUB copied into the managed folder.
    assert mgr.paths.original_epub("book0").is_file()
    # Cover written into the book folder.
    assert book.cover_filename
    assert (mgr.paths.book_dir("book0") / book.cover_filename).is_file()

    # Reloading from DB returns the same book.
    again = mgr.get_book("book0")
    assert again.metadata.title == "テスト本"
    mgr.close()


def test_list_books(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    mgr.import_book(src)
    mgr.import_book(src)
    assert len(mgr.list_books()) == 2
    mgr.close()


def test_delete_book_removes_folder(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    book = mgr.import_book(src)
    folder = mgr.paths.book_dir(book.id)
    assert folder.is_dir()
    mgr.delete_book(book.id)
    assert not folder.exists()
    assert mgr.get_book(book.id) is None
    mgr.close()


def test_import_book_survives_reopen(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    mgr.import_book(src)
    mgr.close()
    # Reopen against the same root; data persists in SQLite.
    mgr2 = BookManager(library_root=str(tmp_path / "lib"), id_factory=lambda: "x")
    assert len(mgr2.list_books()) == 1
    mgr2.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_book_manager.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.library.book_manager'`.

- [ ] **Step 3: Implement `book_manager.py`**

Create `src/translator/library/book_manager.py`:

```python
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
        book_id = self._id_factory()
        book_dir = self.paths.ensure_book_dir(book_id)

        # Copy the source EPUB into the managed folder (originals untouched).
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

    def set_chapter_status(
        self, book_id: str, number: int, status: str, last_error: str = ""
    ) -> None:
        self._db.set_chapter_status(book_id, number, status, last_error)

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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_book_manager.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/translator/library/book_manager.py tests/library/test_book_manager.py
git commit -m "feat(library): BookManager import/list/delete"
```

---

### Task 6: EPUB exporter (metadata + cover + translated TOC)

**Files:**
- Create: `src/translator/epub/epub_exporter.py`
- Test: `tests/library/test_epub_exporter.py`
- (Leave `src/translator/core/epub_rebuilder.py` in place for now; the UI plan will switch callers and then it can be deleted.)

**Interfaces:**
- Consumes: `models.BookMetadata` (Task 2).
- Produces:
  - `EpubExporter(original_epub_path: str)` — loads the original EPUB; holds `html_items`.
    - `.apply_translated_xhtml(xhtml_folder: str) -> Dict[str, str]` — injects `{n}.xhtml` into the nth EpubHtml item (same logic as old `update_with_translated_xhtml`); returns `{file_name: translated_html}`.
    - `.apply_metadata(metadata: BookMetadata) -> None` — overwrite DC title/creator/description/subject/publisher/language on the original book object.
    - `.apply_cover(cover_path: str) -> None` — replace the cover image bytes if a cover item exists; no-op if none.
    - `.apply_toc_titles(toc_titles: Dict[int, str]) -> None` — rewrite nav TOC link titles by chapter number (number→spine_href→link match).
    - `.write(output_path: str) -> None` — write the (mutated) original book to disk.
  - Unlike the old rebuilder, language comes from `metadata.language` (defaulting to `'en'` only if empty), and TOC titles are actually applied.

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_epub_exporter.py`:

```python
import ebooklib
from ebooklib import epub

from src.translator.epub.epub_exporter import EpubExporter
from src.translator.library.models import BookMetadata


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-123")
    book.set_title("テスト本")
    book.set_language("ja")
    book.add_author("山田太郎")
    c1 = epub.EpubHtml(title="Prologue", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    c2 = epub.EpubHtml(title="Chapter One", file_name="ch2.xhtml", lang="ja")
    c2.content = "<html><body><p>本文2</p></body></html>"
    book.add_item(c1)
    book.add_item(c2)
    book.toc = (epub.Link("ch1.xhtml", "プロローグ", "ch1"),
                epub.Link("ch2.xhtml", "第一章", "ch2"))
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]
    epub.write_epub(str(path), book)
    return str(path)


def test_apply_translated_xhtml(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    xhtml_dir = tmp_path / "xhtml"
    xhtml_dir.mkdir()
    (xhtml_dir / "1.xhtml").write_text("<html><body><p>Chapter 1 EN</p></body></html>", encoding="utf-8")

    exporter = EpubExporter(src)
    mapping = exporter.apply_translated_xhtml(str(xhtml_dir))
    assert any("Chapter 1 EN" in v for v in mapping.values())

    out = tmp_path / "out.epub"
    exporter.write(str(out))
    rebuilt = epub.read_epub(str(out))
    htmls = [i for i in rebuilt.get_items() if isinstance(i, epub.EpubHtml)]
    joined = " ".join(i.get_content().decode("utf-8") for i in htmls)
    assert "Chapter 1 EN" in joined


def test_apply_metadata_and_toc_titles(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    exporter = EpubExporter(src)
    exporter.apply_metadata(BookMetadata(
        title="Test Book", authors=["Taro Yamada"], description="A desc",
        tags=["fantasy"], language="en", publisher="Pub",
    ))
    exporter.apply_toc_titles({1: "Prologue", 2: "Chapter One"})

    out = tmp_path / "out.epub"
    exporter.write(str(out))
    rebuilt = epub.read_epub(str(out))
    assert rebuilt.get_metadata("DC", "title")[0][0] == "Test Book"
    assert rebuilt.get_metadata("DC", "language")[0][0] == "en"

    titles = []

    def collect(item):
        if isinstance(item, epub.Link):
            titles.append(item.title)
        elif isinstance(item, tuple):
            sec, kids = item
            if isinstance(sec, epub.Link):
                titles.append(sec.title)
            for k in kids:
                collect(k)

    for t in rebuilt.toc:
        collect(t)
    assert "Prologue" in titles
    assert "Chapter One" in titles
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_epub_exporter.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.epub.epub_exporter'`.

- [ ] **Step 3: Implement `epub_exporter.py`**

Create `src/translator/epub/epub_exporter.py`:

```python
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
        self.book.set_language(metadata.language or "en")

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

    def write(self, output_path: str) -> None:
        try:
            epub.write_epub(output_path, self.book)
        except Exception as e:
            logger.error("Failed to write EPUB %s: %s", output_path, e, exc_info=True)
            raise
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_epub_exporter.py -v`
Expected: 2 passed.

> If `apply_metadata`'s `dc.pop` approach raises because the metadata dict shape differs across ebooklib versions, fall back to clearing via `self.book.metadata["http://purl.org/dc/elements/1.1/"] = {}` before re-adding — but only if the test fails on that line. Verify against the installed ebooklib first.

- [ ] **Step 5: Run the full library suite**

Run: `python -m pytest tests/library -v`
Expected: all tests from Tasks 1-6 pass (paths, models, database, importer, book_manager, exporter).

- [ ] **Step 6: Commit**

```bash
git add src/translator/epub/epub_exporter.py tests/library/test_epub_exporter.py
git commit -m "feat(epub): EPUB exporter with metadata, cover, translated TOC"
```

---

## Self-Review

**Spec coverage (§ from the design spec):**
- §3.1 package layout — `library/` (paths, models, database, book_manager) + `epub/` (importer, exporter) created here; `core/` engine refactor and `ui/` are later plans.
- §3.3 SQLite catalog + per-book folders — Tasks 1, 3, 5.
- §3.4 positional chapter model + nav-TOC titles — Task 4 `read_chapters`.
- §3.6 TOC-in-export fix — Task 6 `apply_toc_titles`.
- §3.7 no migration — explicitly not implemented; constraint noted.
- §5 import flow — Task 5 `import_book`. export flow — Task 6. (translate flow is Plan 2.)
- Metadata edit/persist — Task 3 `update_metadata`, Task 6 `apply_metadata`. (Per-field LLM "Translate" button is a UI concern → Plan 3.)

**Deferred to later plans (not gaps):** per-book `TranslationService`, `JobScheduler`, all UI, settings-override resolution against global defaults, cover replace UI, in-app reader. Plan 2 (engine + scheduler) consumes `BookManager.paths`, `set_chapter_status`, and the per-book `xhtml/`+`context/` dirs defined here.

**Placeholder scan:** none — every code step is complete.

**Type consistency:** `Chapter`/`BookMetadata`/`Book` field names are identical across models, database, importer, book_manager. `LibraryPaths` method names (`original_epub`, `xhtml_dir`, `context_dir`, `ensure_book_dir`) are used consistently. `import_epub`→`ImportedEpub(.metadata,.chapters,.cover)` consumed correctly by `BookManager.import_book`. `EpubExporter` method names match the interface block.
