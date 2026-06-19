# UI Plan 3a — Runnable Shell + Library

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A launchable PySide6 app with a clean themed shell (nav rail + content area) and a working Library view: import an EPUB and see it as a card in a responsive grid.

**Architecture:** `AppController` is the non-Qt orchestrator — it owns the `BookManager`, loads global config via `ConfigManager`, and exposes import/list/delete + config helpers. The Qt layer (`theme.py`, `app_shell.py`, `library_view.py`) is thin and talks only to the controller. A root launcher `run_library.py` wires them. The old `main_window.py` is left untouched and still launchable via `main.py`; this plan adds a parallel new entry so nothing breaks mid-rewrite. (Old entry is repointed in Plan 3c.)

**Tech Stack:** PySide6 (QWidgets + QSS theming), existing `ConfigManager`/`PROVIDERS`, Plan 1 `BookManager`. The library grid uses `QListWidget` in `IconMode` (free wrapping + resize). `pytest` covers the controller's pure helpers only; the UI is verified by running the app.

## Global Constraints

- Python `>=3.9`; never add AI/Claude attribution in commits; try/except prints stack trace + error to terminal (`logging.error(..., exc_info=True)`).
- Do NOT run the GUI yourself — the user runs it. UI tasks list explicit manual acceptance steps for the user.
- No backwards compatibility; but DO keep the old `main.py`/`main_window.py` launchable until Plan 3c (parallel new entry now).
- Clean, restrained, non-"AI" look: neutral palette, one accent color, no gradients, 8px radii, generous spacing, system font.
- Controller methods that touch the LLM/scheduler are stubbed here and implemented in Plan 3b.

---

### Task 1: AppController + config helpers

**Files:**
- Create: `src/translator/library/app_controller.py`
- Test: `tests/library/test_app_controller.py`

**Interfaces:**
- Consumes: `BookManager`/`Book` (Plan 1), `ConfigManager` (`src/translator/config/config_manager.py`), `PROVIDERS` (`src/translator/providers.py`).
- Produces:
  - `build_endpoint_config(config: Dict[str, Any]) -> Dict[str, str]` — `{endpoint_type, base_url, api_key}` derived from the active provider in `config` (uses `PROVIDERS[endpoint_type]`, its `api_key_config_key`, `url_config_key`, `default_base_url`).
  - `resolve_model(config: Dict[str, Any]) -> str` — `config.get(provider.model_config_key, "")` for the active provider.
  - `resolve_providers_list(config: Dict[str, Any]) -> List[str]` — for `openrouter`, `config.get("selected_providers")` or the provider's default order; for others, `[]`.
  - `AppController(library_root: Optional[str] = None, config: Optional[Dict[str, Any]] = None, config_manager=None)` — if `config` is None, loads it via `config_manager or ConfigManager()`. Owns `self.book_manager = BookManager(library_root)`.
    - `.config: Dict[str, Any]`
    - `.import_book(epub_path: str) -> Book`
    - `.list_books() -> List[Book]`
    - `.get_book(book_id) -> Optional[Book]`
    - `.delete_book(book_id) -> None`
    - `.cover_path(book: Book) -> Optional[str]` — absolute path to the book's cover file, or None if `book.cover_filename` is empty / missing.
    - `.endpoint_config() -> Dict[str, str]`, `.model() -> str`, `.providers_list() -> List[str]` (thin wrappers over the helpers using `self.config`).
    - `.close() -> None`

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_app_controller.py`:

```python
import itertools

from ebooklib import epub

from src.translator.library.app_controller import (
    AppController,
    build_endpoint_config,
    resolve_model,
    resolve_providers_list,
)


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-1")
    book.set_title("テスト")
    book.set_language("ja")
    c1 = epub.EpubHtml(title="P", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文</p></body></html>"
    book.add_item(c1)
    book.set_cover("cover.jpg", b"\xff\xd8\xff\xe0JPG")
    book.toc = (epub.Link("ch1.xhtml", "P", "ch1"),)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1]
    epub.write_epub(str(path), book)
    return str(path)


def test_build_endpoint_config_openrouter():
    cfg = {"endpoint_type": "openrouter", "api_key": "K", "model": "m"}
    ec = build_endpoint_config(cfg)
    assert ec["endpoint_type"] == "openrouter"
    assert ec["api_key"] == "K"
    assert ec["base_url"] == "https://openrouter.ai/api/v1"


def test_build_endpoint_config_custom_url():
    cfg = {"endpoint_type": "deepseek", "deepseek_api_key": "D",
           "deepseek_endpoint_url": "https://x/v1", "deepseek_model": "dm"}
    ec = build_endpoint_config(cfg)
    assert ec["api_key"] == "D"
    assert ec["base_url"] == "https://x/v1"


def test_resolve_model_and_providers():
    cfg = {"endpoint_type": "openrouter", "model": "m1",
           "selected_providers": ["p/a", "p/b"]}
    assert resolve_model(cfg) == "m1"
    assert resolve_providers_list(cfg) == ["p/a", "p/b"]
    # deepseek uses its own model key, empty providers
    cfg2 = {"endpoint_type": "deepseek", "deepseek_model": "dm"}
    assert resolve_model(cfg2) == "dm"
    assert resolve_providers_list(cfg2) == []


def test_controller_import_and_list(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    counter = itertools.count()
    ctrl = AppController(
        library_root=str(tmp_path / "lib"),
        config={"endpoint_type": "openrouter", "api_key": "K", "model": "m"},
    )
    ctrl.book_manager._id_factory = lambda: f"b{next(counter)}"
    book = ctrl.import_book(src)
    assert book.metadata.title == "テスト"
    assert len(ctrl.list_books()) == 1
    cover = ctrl.cover_path(book)
    assert cover is not None and cover.endswith(".jpg")
    ctrl.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_app_controller.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.library.app_controller'`.

- [ ] **Step 3: Implement `app_controller.py`**

```python
"""Non-Qt application controller: owns the library and global config."""

import logging
import os
from typing import Any, Dict, List, Optional

from ..config.config_manager import ConfigManager
from ..providers import PROVIDERS
from .book_manager import BookManager
from .models import Book

logger = logging.getLogger(__name__)


def build_endpoint_config(config: Dict[str, Any]) -> Dict[str, str]:
    endpoint_type = config.get("endpoint_type", "openrouter")
    provider = PROVIDERS[endpoint_type]
    api_key = config.get(provider.api_key_config_key, "")
    if provider.url_config_key:
        base_url = config.get(provider.url_config_key) or provider.default_base_url
    else:
        base_url = provider.default_base_url
    return {"endpoint_type": endpoint_type, "base_url": base_url, "api_key": api_key}


def resolve_model(config: Dict[str, Any]) -> str:
    provider = PROVIDERS[config.get("endpoint_type", "openrouter")]
    return config.get(provider.model_config_key, "")


def resolve_providers_list(config: Dict[str, Any]) -> List[str]:
    endpoint_type = config.get("endpoint_type", "openrouter")
    provider = PROVIDERS[endpoint_type]
    if provider.can_fetch_providers:
        return list(config.get("selected_providers") or provider.get_provider_list([]))
    return []


class AppController:
    """Wires the library + config for the UI layer."""

    def __init__(self, library_root: Optional[str] = None,
                 config: Optional[Dict[str, Any]] = None, config_manager=None):
        if config is None:
            self._config_manager = config_manager or ConfigManager()
            self.config = self._config_manager.load_config()
        else:
            self._config_manager = config_manager
            self.config = config
        self.book_manager = BookManager(library_root)

    def import_book(self, epub_path: str) -> Book:
        return self.book_manager.import_book(epub_path)

    def list_books(self) -> List[Book]:
        return self.book_manager.list_books()

    def get_book(self, book_id: str) -> Optional[Book]:
        return self.book_manager.get_book(book_id)

    def delete_book(self, book_id: str) -> None:
        self.book_manager.delete_book(book_id)

    def cover_path(self, book: Book) -> Optional[str]:
        if not book.cover_filename:
            return None
        path = self.book_manager.paths.book_dir(book.id) / book.cover_filename
        return str(path) if path.exists() else None

    def endpoint_config(self) -> Dict[str, str]:
        return build_endpoint_config(self.config)

    def model(self) -> str:
        return resolve_model(self.config)

    def providers_list(self) -> List[str]:
        return resolve_providers_list(self.config)

    def close(self) -> None:
        self.book_manager.close()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_app_controller.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/translator/library/app_controller.py tests/library/test_app_controller.py
git commit -m "feat(library): AppController + config helpers"
```

---

### Task 2: Theme (QSS palette)

**Files:**
- Create: `src/translator/ui/theme.py`

**Interfaces:**
- Produces:
  - `PALETTES: Dict[str, Dict[str, str]]` with keys `"light"` and `"dark"`, each containing `bg, surface, surface_alt, text, muted, border, accent, accent_text, danger`.
  - `build_qss(palette: Dict[str, str]) -> str` — a full application stylesheet string using the palette colors.
  - `apply_theme(app, mode: str = "light") -> None` — sets the app font and `app.setStyleSheet(build_qss(PALETTES[mode]))`.

- [ ] **Step 1: Implement `theme.py`**

```python
"""Clean, restrained QSS theme for the library app (light + dark)."""

from PySide6.QtGui import QFont

PALETTES = {
    "light": {
        "bg": "#f5f5f4", "surface": "#ffffff", "surface_alt": "#fafaf9",
        "text": "#1c1917", "muted": "#78716c", "border": "#e7e5e4",
        "accent": "#2563eb", "accent_text": "#ffffff", "danger": "#dc2626",
    },
    "dark": {
        "bg": "#1c1917", "surface": "#292524", "surface_alt": "#231f1d",
        "text": "#fafaf9", "muted": "#a8a29e", "border": "#44403c",
        "accent": "#3b82f6", "accent_text": "#ffffff", "danger": "#ef4444",
    },
}


def build_qss(p) -> str:
    return f"""
    QWidget {{
        background: {p['bg']};
        color: {p['text']};
        font-size: 14px;
    }}
    QFrame#NavRail {{
        background: {p['surface']};
        border-right: 1px solid {p['border']};
    }}
    QToolButton#NavButton {{
        background: transparent;
        border: none;
        border-radius: 8px;
        padding: 10px;
        color: {p['muted']};
        font-size: 20px;
    }}
    QToolButton#NavButton:hover {{ background: {p['surface_alt']}; }}
    QToolButton#NavButton:checked {{
        background: {p['accent']};
        color: {p['accent_text']};
    }}
    QFrame#Surface, QScrollArea, QListWidget {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 10px;
    }}
    QLabel#H1 {{ font-size: 22px; font-weight: 600; }}
    QLabel#Muted {{ color: {p['muted']}; }}
    QPushButton {{
        background: {p['accent']};
        color: {p['accent_text']};
        border: none;
        border-radius: 8px;
        padding: 8px 16px;
        font-weight: 600;
    }}
    QPushButton:hover {{ opacity: 0.9; }}
    QPushButton#Ghost {{
        background: transparent;
        color: {p['text']};
        border: 1px solid {p['border']};
    }}
    QLineEdit {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 8px;
    }}
    QListWidget {{ padding: 8px; }}
    QListWidget::item {{
        color: {p['text']};
        border-radius: 8px;
        padding: 6px;
    }}
    QListWidget::item:selected {{
        background: {p['surface_alt']};
        color: {p['text']};
    }}
    """


def apply_theme(app, mode: str = "light") -> None:
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(build_qss(PALETTES.get(mode, PALETTES["light"])))
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "from src.translator.ui.theme import build_qss, PALETTES; print(len(build_qss(PALETTES['light'])) > 0)"`
Expected: `True`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/theme.py
git commit -m "feat(ui): clean light/dark QSS theme"
```

---

### Task 3: App shell (nav rail + content stack)

**Files:**
- Create: `src/translator/ui/app_shell.py`

**Interfaces:**
- Consumes: `theme` (Task 2).
- Produces:
  - `AppShell(QMainWindow)` — central widget is a horizontal layout: a `QFrame` nav rail (object name `NavRail`, fixed width 64) holding three checkable `QToolButton`s (object name `NavButton`) labeled 📚 / ⚡ / ⚙ (tooltips: Library, Activity, Settings) in an exclusive button group, plus a `QStackedWidget` content area.
    - `.content: QStackedWidget`
    - `.add_page(widget, index: int) -> None` — inserts `widget` at the given stack index (0=Library, 1=Activity, 2=Settings).
    - Clicking a nav button calls `self.content.setCurrentIndex(i)`; button 0 starts checked and the stack starts at 0.
    - Window title "EPUB Library", min size 1000x680.

- [ ] **Step 1: Implement `app_shell.py`**

```python
"""Top-level window: fixed nav rail + swappable content stack."""

from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QMainWindow, QStackedWidget,
    QToolButton, QVBoxLayout, QWidget,
)


class AppShell(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("EPUB Library")
        self.setMinimumSize(1000, 680)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        rail = QFrame()
        rail.setObjectName("NavRail")
        rail.setFixedWidth(64)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(8, 12, 8, 12)
        rail_layout.setSpacing(8)

        self.content = QStackedWidget()

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for i, (glyph, tip) in enumerate(
            [("📚", "Library"), ("⚡", "Activity"), ("⚙", "Settings")]
        ):
            btn = QToolButton()
            btn.setObjectName("NavButton")
            btn.setText(glyph)
            btn.setToolTip(tip)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked, idx=i: self.content.setCurrentIndex(idx))
            self._group.addButton(btn, i)
            rail_layout.addWidget(btn)
            if i == 0:
                btn.setChecked(True)
        rail_layout.addStretch(1)

        layout.addWidget(rail)
        layout.addWidget(self.content, 1)
        self.setCentralWidget(central)

    def add_page(self, widget: QWidget, index: int) -> None:
        self.content.insertWidget(index, widget)
        self.content.setCurrentIndex(0)
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.ui.app_shell; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/app_shell.py
git commit -m "feat(ui): app shell with nav rail + content stack"
```

---

### Task 4: Library view (cover grid + import)

**Files:**
- Create: `src/translator/ui/library_view.py`

**Interfaces:**
- Consumes: `AppController` (Task 1).
- Produces:
  - `LibraryView(QWidget)` with `controller: AppController`.
    - Signals: `open_book = Signal(str)` (book_id).
    - Header: a `QLabel#H1` "Library", a stretch, and an "Import EPUB" `QPushButton`.
    - A `QListWidget` in `IconMode` (icon size 140x200, `setResizeMode(Adjust)`, `setWrapping(True)`, `setMovement(Static)`, `setSpacing(16)`), each item = one book: icon = cover pixmap (scaled) or a placeholder, text = title (elided by the view), tooltip = author + status summary, item data (`Qt.UserRole`) = book_id.
    - `.refresh() -> None` — clears and repopulates from `controller.list_books()`; computes a status summary per book as `f"{done}/{total} done"` from `book.chapters`.
    - Import button opens `QFileDialog.getOpenFileName(filter="EPUB (*.epub)")`; on a chosen path, calls `controller.import_book(path)` (wrapped in try/except that logs the trace and shows a `QMessageBox` on failure) then `refresh()`.
    - Double-clicking an item emits `open_book` with its book_id.

- [ ] **Step 1: Implement `library_view.py`**

```python
"""Library grid: import EPUBs and browse them as cover cards."""

import logging

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

logger = logging.getLogger(__name__)


class LibraryView(QWidget):
    open_book = Signal(str)

    def __init__(self, controller):
        super().__init__()
        self.controller = controller

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        header = QHBoxLayout()
        title = QLabel("Library")
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        import_btn = QPushButton("Import EPUB")
        import_btn.clicked.connect(self._on_import)
        header.addWidget(import_btn)
        root.addLayout(header)

        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setIconSize(QSize(140, 200))
        self.grid.setGridSize(QSize(180, 270))
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setWrapping(True)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setSpacing(16)
        self.grid.setWordWrap(True)
        self.grid.itemDoubleClicked.connect(self._on_open)
        root.addWidget(self.grid, 1)

        self.refresh()

    def _placeholder_icon(self) -> QIcon:
        pm = QPixmap(140, 200)
        pm.fill(Qt.lightGray)
        return QIcon(pm)

    def refresh(self) -> None:
        self.grid.clear()
        for book in self.controller.list_books():
            total = len(book.chapters)
            done = sum(1 for c in book.chapters if c.is_done)
            title = book.metadata.title or "(untitled)"
            item = QListWidgetItem(title)
            item.setData(Qt.UserRole, book.id)
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            author = ", ".join(book.metadata.authors) or "Unknown"
            item.setToolTip(f"{title}\n{author}\n{done}/{total} done")
            cover = self.controller.cover_path(book)
            if cover:
                pm = QPixmap(cover)
                if not pm.isNull():
                    item.setIcon(QIcon(pm.scaled(
                        140, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
                else:
                    item.setIcon(self._placeholder_icon())
            else:
                item.setIcon(self._placeholder_icon())
            self.grid.addItem(item)

    def _on_open(self, item: QListWidgetItem) -> None:
        self.open_book.emit(item.data(Qt.UserRole))

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import EPUB", "", "EPUB (*.epub)")
        if not path:
            return
        try:
            self.controller.import_book(path)
        except Exception as e:
            logger.error("Import failed for %s: %s", path, e, exc_info=True)
            QMessageBox.critical(self, "Import failed", str(e))
            return
        self.refresh()
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.ui.library_view; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/library_view.py
git commit -m "feat(ui): library cover grid with import"
```

---

### Task 5: Entry launcher + wiring (user-verified)

**Files:**
- Create: `run_library.py` (project root)

**Interfaces:**
- Consumes: `AppController`, `apply_theme`, `AppShell`, `LibraryView`.
- Produces: `main()` that builds the app, applies the theme, creates the controller and shell, adds the Library view at index 0 and placeholder widgets ("Activity — coming soon", "Settings — coming soon") at indices 1 and 2, shows the window, runs the event loop.

- [ ] **Step 1: Implement `run_library.py`**

```python
"""Temporary launcher for the new library UI (parallel to the old main.py)."""

import sys

from PySide6.QtWidgets import QApplication, QLabel

from src.translator.library.app_controller import AppController
from src.translator.ui.app_shell import AppShell
from src.translator.ui.library_view import LibraryView
from src.translator.ui.theme import apply_theme


def _placeholder(text):
    label = QLabel(text)
    label.setObjectName("Muted")
    label.setContentsMargins(32, 32, 32, 32)
    return label


def main():
    app = QApplication(sys.argv)
    apply_theme(app, "light")

    controller = AppController()
    shell = AppShell()

    library = LibraryView(controller)
    library.open_book.connect(lambda book_id: print(f"open book {book_id}"))

    shell.add_page(library, 0)
    shell.add_page(_placeholder("Activity — coming soon"), 1)
    shell.add_page(_placeholder("Settings — coming soon"), 2)

    shell.resize(1200, 800)
    shell.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Verify it imports (no event loop)**

Run: `python -c "import run_library; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: User acceptance (manual — the user runs this)**

The user runs `python run_library.py` and confirms:
1. Window opens with the nav rail (📚/⚡/⚙) on the left and an empty Library page.
2. Clicking the ⚡ and ⚙ rail buttons switches to the placeholder pages; 📚 returns to Library.
3. "Import EPUB" → pick a `.epub` → a card appears with its cover and title.
4. Double-clicking a card prints `open book <id>` to the terminal.
5. The look is clean (neutral palette, accent button, rounded surfaces). Note any look changes wanted — these feed a quick theme iteration before Plan 3b.

- [ ] **Step 4: Commit**

```bash
git add run_library.py
git commit -m "feat(ui): library app launcher wiring shell + controller"
```

---

## Self-Review

**Spec coverage:** §4.1 app shell (nav rail + content) — Task 3; §4.2 library view (grid + import) — Task 4; controller wiring config + library — Task 1; clean theme (§4.1 look) — Task 2; runnable app — Task 5.

**Deferred to 3b/3c (not gaps):** opening a book into the book view (3a only emits/prints the id), Activity + Settings real pages, translation, reader, metadata, export. Repointing `main.py` to the new app (3c).

**Placeholder scan:** none — all code complete. UI tasks (2–5) use import-checks + documented manual acceptance instead of pytest, per the "user runs the app" rule; only the controller's pure helpers (Task 1) are pytest-gated.

**Type consistency:** `AppController.list_books()`/`cover_path()`/`import_book()` consumed exactly as defined by `LibraryView`. `open_book = Signal(str)` carries book_id, matched in the launcher. `AppShell.add_page(widget, index)` used with indices 0/1/2 in the launcher. `build_endpoint_config`/`resolve_model`/`resolve_providers_list` signatures consistent between Task 1 definition and tests.
```
