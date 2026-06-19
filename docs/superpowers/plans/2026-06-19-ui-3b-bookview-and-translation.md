# UI Plan 3b — Book View + Translation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Open a book from the library into a Book view with a Chapters tab; translate Selected / Range / All / Remaining chapters via the global-cap scheduler; watch live status across books in an Activity view.

**Architecture:** A new `TranslationController(QObject)` owns the `JobScheduler`, a `QtChapterRunner`, and per-book `TranslationService`s, exposing `chapter_status_changed(book_id, number, status, error)`. `AppController` stays non-Qt. Pure chapter-selection helpers (`all/remaining/parse_range`) are unit-tested. The UI (`BookView`, `ChaptersView`, `ActivityView`) binds to controller signals. `AppShell` gains a detail-page slot for the book view + back navigation.

**Tech Stack:** PySide6, Plan 2 `JobScheduler`/`QtChapterRunner`/`TranslationService`, Plan 1 `BookManager`, Plan 3a `AppController`/`AppShell`/`LibraryView`. Pure helpers pytest-gated; UI manual.

## Global Constraints

- Python `>=3.9`; no AI/Claude attribution in commits; try/except prints stack trace + error to terminal.
- Do NOT run the GUI; the user runs it. UI tasks list manual acceptance.
- Keep old `main.py` launchable; new app stays on `run_library.py`.
- Context mode ⇒ 1 worker/book (enforced by the scheduler via `service.single_worker`).
- Global cap from `config.get("max_concurrent_chapters", 4)`.
- The active provider's resolved model must be injected as `global_config["model"]` before constructing a `TranslationService` (so non-OpenRouter providers use the right model key).

---

### Task 1: Chapter-selection helpers

**Files:**
- Create: `src/translator/library/chapter_select.py`
- Test: `tests/library/test_chapter_select.py`

**Interfaces:**
- Consumes: `Book`/`Chapter` (Plan 1).
- Produces:
  - `all_chapter_numbers(book: Book) -> List[int]`
  - `remaining_chapter_numbers(book: Book) -> List[int]` — chapters whose `status != "done"`.
  - `parse_range_spec(text: str, max_number: int) -> List[int]` — parses `"1-5"`, `"1,3,5-7"`, dedups, sorts, drops out-of-range/invalid; raises `ValueError` on a wholly unparseable token.

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_chapter_select.py`:

```python
import pytest

from src.translator.library.chapter_select import (
    all_chapter_numbers,
    parse_range_spec,
    remaining_chapter_numbers,
)
from src.translator.library.models import Book, BookMetadata, Chapter


def make_book():
    b = Book(id="x", metadata=BookMetadata())
    b.chapters = [
        Chapter(number=1, status="done"),
        Chapter(number=2, status="new"),
        Chapter(number=3, status="failed"),
    ]
    return b


def test_all_and_remaining():
    b = make_book()
    assert all_chapter_numbers(b) == [1, 2, 3]
    assert remaining_chapter_numbers(b) == [2, 3]


def test_parse_range_simple():
    assert parse_range_spec("1-5", 10) == [1, 2, 3, 4, 5]


def test_parse_csv_mixed():
    assert parse_range_spec("1,3,5-7", 10) == [1, 3, 5, 6, 7]


def test_parse_dedups_sorts_and_clamps():
    assert parse_range_spec("5,3,3,1-2", 4) == [1, 2, 3]  # 5 out of range dropped


def test_parse_invalid_raises():
    with pytest.raises(ValueError):
        parse_range_spec("abc", 10)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_chapter_select.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `chapter_select.py`**

```python
"""Pure helpers to turn a translate request into a list of chapter numbers."""

from typing import List

from .models import Book


def all_chapter_numbers(book: Book) -> List[int]:
    return [c.number for c in book.chapters]


def remaining_chapter_numbers(book: Book) -> List[int]:
    return [c.number for c in book.chapters if c.status != "done"]


def parse_range_spec(text: str, max_number: int) -> List[int]:
    numbers = set()
    parsed_any = False
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            start_s, end_s = token.split("-", 1)
            start, end = int(start_s), int(end_s)
            for n in range(start, end + 1):
                numbers.add(n)
            parsed_any = True
        else:
            numbers.add(int(token))
            parsed_any = True
    if not parsed_any:
        raise ValueError(f"No chapters parsed from {text!r}")
    return sorted(n for n in numbers if 1 <= n <= max_number)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_chapter_select.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/translator/library/chapter_select.py tests/library/test_chapter_select.py
git commit -m "feat(library): chapter-selection helpers"
```

---

### Task 2: TranslationController

**Files:**
- Create: `src/translator/library/translation_controller.py`

**Interfaces:**
- Consumes: `AppController` (3a), `JobScheduler`/`Job` + `QtChapterRunner` + `TranslationService` (Plan 2), `build_endpoint_config`/`resolve_model`/`resolve_providers_list` (3a).
- Produces:
  - `TranslationController(QObject)`:
    - `__init__(self, app_controller: AppController)` — builds a `JobScheduler(max_concurrent=app_controller.config.get("max_concurrent_chapters", 4), runner=self._runner)`, a `QtChapterRunner(self._services, app_controller.book_manager, self._emit_status)`, and an empty `self._services: Dict[str, TranslationService]`.
    - Signal `chapter_status_changed = Signal(str, int, str, str)`.
    - `.start_translation(book_id: str, chapter_numbers: List[int]) -> None` — ensures a service exists; sets each chapter to `"queued"` (DB + emit); `submit_book(book_id, chapter_numbers, service.single_worker)`.
    - `.is_translating(book_id: str) -> bool` — `scheduler.book_active_count(book_id) > 0`.
    - Internal `_ensure_service(book_id)` — builds the `TranslationService` from the book + a config copy whose `"model"` is `resolve_model(config)`, plus `build_endpoint_config(config)` and `resolve_providers_list(config)`; caches in `self._services`.
    - `_emit_status(book_id, number, status, error)` emits `chapter_status_changed`.
    - `_runner` delegates to the `QtChapterRunner` instance.

- [ ] **Step 1: Implement `translation_controller.py`**

```python
"""Qt-facing translation orchestration: scheduler + runner + per-book services."""

import logging
from typing import Dict, List

from PySide6.QtCore import QObject, Signal

from ..core.translation_service import TranslationService
from .app_controller import (
    AppController,
    build_endpoint_config,
    resolve_model,
    resolve_providers_list,
)
from .job_scheduler import Job, JobScheduler
from .translation_runner import QtChapterRunner

logger = logging.getLogger(__name__)


class TranslationController(QObject):
    chapter_status_changed = Signal(str, int, str, str)

    def __init__(self, app_controller: AppController):
        super().__init__()
        self._app = app_controller
        self._services: Dict[str, TranslationService] = {}
        self._qt_runner = QtChapterRunner(
            self._services, app_controller.book_manager, self._emit_status
        )
        self._scheduler = JobScheduler(
            max_concurrent=app_controller.config.get("max_concurrent_chapters", 4),
            runner=self._runner,
        )

    def _runner(self, job: Job, on_done):
        self._qt_runner(job, on_done)

    def _emit_status(self, book_id, number, status, error):
        self.chapter_status_changed.emit(book_id, number, status, error)

    def _ensure_service(self, book_id: str) -> TranslationService:
        if book_id in self._services:
            return self._services[book_id]
        book = self._app.get_book(book_id)
        config = dict(self._app.config)
        config["model"] = resolve_model(config)
        service = TranslationService(
            book=book,
            paths=self._app.book_manager.paths,
            global_config=config,
            endpoint_config=build_endpoint_config(config),
            providers_list=resolve_providers_list(config),
        )
        self._services[book_id] = service
        return service

    def start_translation(self, book_id: str, chapter_numbers: List[int]) -> None:
        if not chapter_numbers:
            return
        try:
            service = self._ensure_service(book_id)
        except Exception as e:
            logger.error("Could not prepare book %s: %s", book_id, e, exc_info=True)
            return
        for n in chapter_numbers:
            self._app.book_manager.set_chapter_status(book_id, n, "queued", "")
            self._emit_status(book_id, n, "queued", "")
        self._scheduler.submit_book(book_id, chapter_numbers, service.single_worker)

    def is_translating(self, book_id: str) -> bool:
        return self._scheduler.book_active_count(book_id) > 0
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.library.translation_controller; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/library/translation_controller.py
git commit -m "feat(library): TranslationController wiring scheduler to UI signals"
```

---

### Task 3: AppShell detail-page navigation

**Files:**
- Modify: `src/translator/ui/app_shell.py`

**Interfaces:**
- Produces (additions to `AppShell`):
  - `self._detail = None` in `__init__`.
  - `.open_detail(widget) -> None` — removes/deletes any prior detail widget, adds `widget` to the stack, makes it current (shows the book view over the library).
  - `.show_library() -> None` — sets the stack to index 0 and re-checks the Library nav button.

- [ ] **Step 1: Add detail slot to `__init__`**

In `AppShell.__init__`, immediately after `self.content = QStackedWidget()` add:

```python
        self._detail = None
```

- [ ] **Step 2: Add the navigation methods**

Append these methods to `AppShell` (after `add_page`):

```python
    def open_detail(self, widget: QWidget) -> None:
        if self._detail is not None:
            self.content.removeWidget(self._detail)
            self._detail.deleteLater()
        self._detail = widget
        self.content.addWidget(widget)
        self.content.setCurrentWidget(widget)

    def show_library(self) -> None:
        self.content.setCurrentIndex(0)
        btn = self._group.button(0)
        if btn is not None:
            btn.setChecked(True)
```

- [ ] **Step 3: Verify it imports**

Run: `python -c "import src.translator.ui.app_shell; print('ok')"`
Expected: `ok`.

- [ ] **Step 4: Commit**

```bash
git add src/translator/ui/app_shell.py
git commit -m "feat(ui): app shell detail-page navigation"
```

---

### Task 4: ChaptersView

**Files:**
- Create: `src/translator/ui/chapters_view.py`

**Interfaces:**
- Consumes: `Book`/`Chapter` (Plan 1), `chapter_select` (Task 1).
- Produces:
  - `STATUS_COLORS: Dict[str, str]` — `{"new": "#78716c", "queued": "#2563eb", "translating": "#d97706", "done": "#16a34a", "failed": "#dc2626"}`.
  - `ChaptersView(QWidget)`:
    - `__init__(self, book: Book)` — a `QTableWidget` (columns: #, Title, Status), one row per chapter, multi-row selection enabled, status cell colored via `STATUS_COLORS`.
    - Signal `translate_requested = Signal(list)` (list of chapter numbers).
    - A header row with a **Translate ▾** `QPushButton` whose menu has: *Selected* (rows currently selected), *Range…* (a `QInputDialog.getText` parsed by `parse_range_spec`), *All*, *Remaining* — each emits `translate_requested` with the resolved numbers (Selected uses the table selection; empty selection → no-op).
    - `.set_status(number: int, status: str) -> None` — updates that chapter's status cell text + color in place.
    - `.refresh(book: Book) -> None` — rebuilds rows from a fresh book.

- [ ] **Step 1: Implement `chapters_view.py`**

```python
"""Per-book chapter list with status badges and translate actions."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..library.chapter_select import (
    all_chapter_numbers,
    parse_range_spec,
    remaining_chapter_numbers,
)

STATUS_COLORS = {
    "new": "#78716c",
    "queued": "#2563eb",
    "translating": "#d97706",
    "done": "#16a34a",
    "failed": "#dc2626",
}


class ChaptersView(QWidget):
    translate_requested = Signal(list)

    def __init__(self, book):
        super().__init__()
        self._book = book
        self._row_by_number = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.addWidget(QLabel(f"{len(book.chapters)} chapters"))
        header.addStretch(1)
        translate_btn = QPushButton("Translate ▾")
        translate_btn.setMenu(self._build_menu())
        header.addWidget(translate_btn)
        root.addLayout(header)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["#", "Title", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setColumnWidth(0, 56)
        self.table.setColumnWidth(2, 120)
        root.addWidget(self.table, 1)

        self.refresh(book)

    def _build_menu(self) -> QMenu:
        menu = QMenu(self)
        for label, handler in [
            ("Selected", self._emit_selected),
            ("Range…", self._emit_range),
            ("All", self._emit_all),
            ("Remaining", self._emit_remaining),
        ]:
            action = QAction(label, self)
            action.triggered.connect(handler)
            menu.addAction(action)
        return menu

    def refresh(self, book) -> None:
        self._book = book
        self._row_by_number.clear()
        self.table.setRowCount(len(book.chapters))
        self.table.setColumnWidth(1, max(320, self.table.columnWidth(1)))
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(1, self.table.horizontalHeader().Stretch)
        for row, ch in enumerate(book.chapters):
            self._row_by_number[ch.number] = row
            num_item = QTableWidgetItem(str(ch.number))
            num_item.setData(Qt.UserRole, ch.number)
            title_item = QTableWidgetItem(ch.title or f"Chapter {ch.number}")
            status_item = QTableWidgetItem(ch.status)
            status_item.setForeground(QColor(STATUS_COLORS.get(ch.status, "#78716c")))
            self.table.setItem(row, 0, num_item)
            self.table.setItem(row, 1, title_item)
            self.table.setItem(row, 2, status_item)

    def set_status(self, number, status) -> None:
        row = self._row_by_number.get(number)
        if row is None:
            return
        item = self.table.item(row, 2)
        if item is not None:
            item.setText(status)
            item.setForeground(QColor(STATUS_COLORS.get(status, "#78716c")))

    def _selected_numbers(self):
        rows = {idx.row() for idx in self.table.selectedIndexes()}
        return sorted(self.table.item(r, 0).data(Qt.UserRole) for r in rows)

    def _emit_selected(self):
        nums = self._selected_numbers()
        if not nums:
            QMessageBox.information(self, "No selection", "Select one or more chapters first.")
            return
        self.translate_requested.emit(nums)

    def _emit_range(self):
        text, ok = QInputDialog.getText(self, "Translate range", "e.g. 1-5 or 1,3,5-7:")
        if not ok or not text.strip():
            return
        try:
            nums = parse_range_spec(text, len(self._book.chapters))
        except ValueError:
            QMessageBox.warning(self, "Invalid range", "Could not parse that range.")
            return
        if nums:
            self.translate_requested.emit(nums)

    def _emit_all(self):
        self.translate_requested.emit(all_chapter_numbers(self._book))

    def _emit_remaining(self):
        self.translate_requested.emit(remaining_chapter_numbers(self._book))
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.ui.chapters_view; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/chapters_view.py
git commit -m "feat(ui): chapters view with status badges + translate menu"
```

---

### Task 5: BookView

**Files:**
- Create: `src/translator/ui/book_view.py`

**Interfaces:**
- Consumes: `AppController` (3a), `ChaptersView` (Task 4).
- Produces:
  - `BookView(QWidget)`:
    - `__init__(self, book, controller: AppController)`.
    - Signals: `back = Signal()`, `translate_requested = Signal(str, list)` (book_id, numbers).
    - Header: a Ghost `← Back` button (emits `back`), the book title (`QLabel#H1`).
    - A `QTabWidget` with one real tab now — **Chapters** (a `ChaptersView`) — and disabled placeholder tabs "Reader", "Metadata", "Glossary" (filled in Plan 3c).
    - `self.chapters_view.translate_requested` re-emitted as `translate_requested(book.id, numbers)`.
    - `.on_chapter_status(book_id, number, status, error)` — if `book_id == self.book.id`, forwards to `chapters_view.set_status(number, status)`.

- [ ] **Step 1: Implement `book_view.py`**

```python
"""A single book's detail view: header + Chapters/Reader/Metadata/Glossary tabs."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from .chapters_view import ChaptersView


class BookView(QWidget):
    back = Signal()
    translate_requested = Signal(str, list)

    def __init__(self, book, controller):
        super().__init__()
        self.book = book
        self.controller = controller

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        header = QHBoxLayout()
        back_btn = QPushButton("← Back")
        back_btn.setObjectName("Ghost")
        back_btn.clicked.connect(self.back.emit)
        header.addWidget(back_btn)
        title = QLabel(book.metadata.title or "(untitled)")
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.chapters_view = ChaptersView(book)
        self.chapters_view.translate_requested.connect(
            lambda nums: self.translate_requested.emit(self.book.id, nums)
        )
        self.tabs.addTab(self.chapters_view, "Chapters")
        for name in ("Reader", "Metadata", "Glossary"):
            placeholder = QLabel(f"{name} — coming soon")
            placeholder.setObjectName("Muted")
            idx = self.tabs.addTab(placeholder, name)
            self.tabs.setTabEnabled(idx, False)
        root.addWidget(self.tabs, 1)

    def on_chapter_status(self, book_id, number, status, error):
        if book_id == self.book.id:
            self.chapters_view.set_status(number, status)
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.ui.book_view; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/book_view.py
git commit -m "feat(ui): book view with chapters tab"
```

---

### Task 6: ActivityView

**Files:**
- Create: `src/translator/ui/activity_view.py`

**Interfaces:**
- Consumes: `chapter_status_changed` signal stream.
- Produces:
  - `ActivityView(QWidget)`:
    - A `QLabel#H1` "Activity" header and a `QTableWidget` (columns: Book, Chapter, Status).
    - `.on_chapter_status(book_id, number, status, error, book_title)` — upserts a row keyed by `(book_id, number)`: shows `book_title`, chapter number, colored status; removes the row when status is `"done"` (keeps `failed` visible).
    - `.set_title_lookup(callable)` — optional; the launcher passes a `book_id -> title` function so the controller signal (which lacks the title) can be enriched. If absent, show the book_id.

- [ ] **Step 1: Implement `activity_view.py`**

```python
"""Global activity: live status of queued/running chapters across all books."""

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .chapters_view import STATUS_COLORS


class ActivityView(QWidget):
    def __init__(self):
        super().__init__()
        self._rows = {}
        self._title_lookup = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        title = QLabel("Activity")
        title.setObjectName("H1")
        root.addWidget(title)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Book", "Chapter", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

    def set_title_lookup(self, fn) -> None:
        self._title_lookup = fn

    def on_chapter_status(self, book_id, number, status, error) -> None:
        key = (book_id, number)
        if status == "done":
            self._remove(key)
            return
        title = self._title_lookup(book_id) if self._title_lookup else book_id
        if key not in self._rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._rows[key] = row
            self.table.setItem(row, 0, QTableWidgetItem(title))
            self.table.setItem(row, 1, QTableWidgetItem(str(number)))
            self.table.setItem(row, 2, QTableWidgetItem(status))
        row = self._rows[key]
        status_item = self.table.item(row, 2)
        status_item.setText(status)
        status_item.setForeground(QColor(STATUS_COLORS.get(status, "#78716c")))

    def _remove(self, key) -> None:
        row = self._rows.pop(key, None)
        if row is None:
            return
        self.table.removeRow(row)
        # Re-index rows after removal.
        self._rows = {}
        for r in range(self.table.rowCount()):
            book_item = self.table.item(r, 0)
            num_item = self.table.item(r, 1)
            # Rebuild key from displayed values is unsafe; rebuild from scratch instead.
        self._reindex()

    def _reindex(self) -> None:
        # Rebuild the row index map by scanning current table contents.
        new_map = {}
        for r in range(self.table.rowCount()):
            num_item = self.table.item(r, 1)
            book_item = self.table.item(r, 0)
            if num_item is None or book_item is None:
                continue
            new_map[(book_item.text(), int(num_item.text()))] = r
        self._rows = new_map
```

> Note: `_remove` re-indexes by scanning the table. Because the key uses `book_id` but the row shows `title`, store the `book_id` on the row via item data instead of text. Adjust `on_chapter_status` to `self.table.item(row,0).setData(Qt.UserRole, book_id)` and `_reindex` to read `(item0.data(Qt.UserRole), int(item1.text()))`. Apply this in Step 1's code (import `Qt`).

- [ ] **Step 2: Apply the book_id-on-row fix**

Edit `activity_view.py`: import `Qt` from `PySide6.QtCore`; when creating the row's book item set `book_item.setData(Qt.UserRole, book_id)`; rewrite `_remove` to just `self.table.removeRow(row)` then `_reindex`; in `_reindex` build keys as `(self.table.item(r,0).data(Qt.UserRole), int(self.table.item(r,1).text()))`. Final `_remove`:

```python
    def _remove(self, key) -> None:
        row = self._rows.pop(key, None)
        if row is None:
            return
        self.table.removeRow(row)
        self._reindex()
```

And in `on_chapter_status`, after creating the book item:

```python
            book_item = QTableWidgetItem(title)
            book_item.setData(Qt.UserRole, book_id)
            self.table.setItem(row, 0, book_item)
```

with `_reindex` reading `Qt.UserRole`.

- [ ] **Step 3: Verify it imports**

Run: `python -c "import src.translator.ui.activity_view; print('ok')"`
Expected: `ok`.

- [ ] **Step 4: Commit**

```bash
git add src/translator/ui/activity_view.py
git commit -m "feat(ui): activity view for live cross-book translation status"
```

---

### Task 7: Wire it together in the launcher (user-verified)

**Files:**
- Modify: `run_library.py`

**Interfaces:**
- Wires: `LibraryView.open_book` → build `BookView` → `shell.open_detail`; `BookView.back` → `shell.show_library` + `library.refresh`; `BookView.translate_requested` → `TranslationController.start_translation`; `TranslationController.chapter_status_changed` → both the open `BookView.on_chapter_status` and the `ActivityView.on_chapter_status`; Activity page (index 1) becomes a real `ActivityView`.

- [ ] **Step 1: Rewrite `run_library.py`**

```python
"""Launcher for the new library UI (parallel to the old main.py)."""

import sys

from PySide6.QtWidgets import QApplication

from src.translator.library.app_controller import AppController
from src.translator.library.translation_controller import TranslationController
from src.translator.ui.activity_view import ActivityView
from src.translator.ui.app_shell import AppShell
from src.translator.ui.book_view import BookView
from src.translator.ui.library_view import LibraryView
from src.translator.ui.theme import apply_theme


def main():
    app = QApplication(sys.argv)
    apply_theme(app, "light")

    controller = AppController()
    translator = TranslationController(controller)
    shell = AppShell()

    library = LibraryView(controller)
    activity = ActivityView()
    activity.set_title_lookup(
        lambda book_id: (
            controller.get_book(book_id).metadata.title
            if controller.get_book(book_id) else book_id
        )
    )

    state = {"book_view": None}

    def open_book(book_id):
        book = controller.get_book(book_id)
        if book is None:
            return
        view = BookView(book, controller)
        view.back.connect(lambda: (shell.show_library(), library.refresh()))
        view.translate_requested.connect(translator.start_translation)
        state["book_view"] = view
        shell.open_detail(view)

    def on_status(book_id, number, status, error):
        activity.on_chapter_status(book_id, number, status, error)
        bv = state["book_view"]
        if bv is not None:
            bv.on_chapter_status(book_id, number, status, error)

    library.open_book.connect(open_book)
    translator.chapter_status_changed.connect(on_status)

    shell.add_page(library, 0)
    shell.add_page(activity, 1)
    from PySide6.QtWidgets import QLabel
    settings_placeholder = QLabel("Settings — coming soon")
    settings_placeholder.setObjectName("Muted")
    shell.add_page(settings_placeholder, 2)

    shell.resize(1200, 800)
    shell.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import run_library; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: User acceptance (manual — the user runs `python run_library.py`)**

Confirm:
1. Double-click a library card → opens the Book view with a Chapters table (#, Title, Status), back button works.
2. **Translate ▾ → Remaining** (or All / Range… / Selected) → chapters flip `new → queued → translating → done` (or `failed`), colors update live in the table.
3. ⚡ Activity shows running/queued chapters (book title + chapter + status) across books, rows clearing as chapters finish.
4. Start a second book → both translate at once (one chapter each if context mode on); the global cap (default 4) is respected.
5. Translated `xhtml/{n}.xhtml` files appear under the book's library folder; re-opening the book shows `done` statuses persisted (from SQLite).

- [ ] **Step 4: Commit**

```bash
git add run_library.py
git commit -m "feat(ui): wire book view + activity + translation into launcher"
```

---

## Self-Review

**Spec coverage:** §4.3 book view + Chapters tab + Translate ▾ (Selected/Range/All/Remaining) — Tasks 4,5; §4.4 Activity view (live cross-book status) — Task 6; §3.5 simultaneous books under global cap — Task 2 wiring scheduler from Plan 2; §5 translate flow (queued → run → done/failed, status persisted in SQLite) — Tasks 2,7. Reader/Metadata/Glossary tabs are present but disabled (Plan 3c).

**Deferred to 3c (not gaps):** Reader, Metadata editor + per-field Translate, Glossary editor, Settings view, Export, repointing `main.py`. Per-job logs in Activity (currently status-level) — optional refinement.

**Placeholder scan:** none. UI tasks use import-checks + manual acceptance; only `chapter_select` (Task 1) is pytest-gated. Task 6 has an explicit follow-up step (Step 2) correcting the row-key to use `book_id` data rather than displayed title — applied inline, not left as a TODO.

**Type consistency:** `chapter_status_changed = Signal(str, int, str, str)` consumed with matching arity in `on_status`, `BookView.on_chapter_status`, `ActivityView.on_chapter_status`. `translate_requested = Signal(str, list)` from `BookView` matches `start_translation(book_id, chapter_numbers)`. `ChaptersView.set_status(number, status)` and `.translate_requested = Signal(list)` consistent with `BookView` usage. `TranslationController` uses `JobScheduler.submit_book(book_id, numbers, single_worker)` and `book_active_count` exactly as defined in Plan 2.
```
