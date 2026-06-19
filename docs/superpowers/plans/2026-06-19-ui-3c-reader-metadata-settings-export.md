# UI Plan 3c — Reader, Metadata, Glossary, Settings, Export

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Complete the app — in-app Reader, Metadata editor with per-field Translate, Glossary editor, global Settings, Export EPUB (with edited metadata + translated TOC) — and repoint `main.py` to the new app.

**Architecture:** `AppController` grows headless capabilities (cached book source, translated-xhtml access, cover replace, config save, and `export_book`). A `MetadataTranslator` does short LLM translations via the OpenAI client. New views (`ReaderView`, `MetadataEditor`, `GlossaryView`, `SettingsView`) bind to the controller. `BookView` enables its previously-disabled tabs + an Export action. `main.py` launches the new shell; the old `main_window` is moved to `ui/legacy/`.

**Tech Stack:** PySide6 (+ `QtWebEngineWidgets` for the reader), `openai` client, Plan 1–3b modules. Export + toc-title helpers are pytest-gated; UI is manual.

## Global Constraints

- Python `>=3.9`; no AI/Claude attribution in commits; try/except prints stack trace + error to terminal.
- Do NOT run the GUI; the user runs it. UI tasks list manual acceptance.
- Export language comes from edited `metadata.language` (default `en` if empty); translated TOC titles applied from `context/{book_id}_toc.json`.
- Metadata per-field Translate runs synchronously with a wait cursor (acceptable for short fields; a known refinement point — not background-threaded in this plan).
- Settings covers the essentials needed to configure translation; advanced keys not surfaced remain editable in `translator_config.json`.

---

### Task 1: Export support + controller extensions

**Files:**
- Modify: `src/translator/library/database.py` (add `update_cover_filename`)
- Modify: `src/translator/library/book_manager.py` (add `set_cover`, `update_cover_filename` passthrough)
- Create: `src/translator/epub/toc_titles.py`
- Modify: `src/translator/library/app_controller.py` (add `book_source`, `translated_xhtml`, `export_book`, `set_cover`, `save_config`)
- Test: `tests/library/test_export.py`

**Interfaces:**
- Produces:
  - `read_toc_titles(toc_json_path: str) -> Dict[int, str]` (in `toc_titles.py`) — reads `context/{id}_toc.json` (`{number: [{"original","translated"}, ...]}`), returns `{number: translated_or_original}`; missing/invalid file → `{}`.
  - `LibraryDatabase.update_cover_filename(book_id: str, filename: str) -> None`.
  - `BookManager.set_cover(book_id: str, src_image_path: str) -> str` — copies the image into the book dir as `cover{ext}`, updates DB, returns the filename.
  - `AppController.book_source(book_id) -> BookSource` (cached), `.translated_xhtml(book_id, number) -> Optional[str]`, `.export_book(book_id, output_path) -> None`, `.set_cover(book_id, src_image_path) -> str`, `.save_config(new_config: Dict) -> None`.

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_export.py`:

```python
import itertools
import json

from ebooklib import epub

from src.translator.epub.toc_titles import read_toc_titles
from src.translator.library.app_controller import AppController


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-1")
    book.set_title("原題")
    book.set_language("ja")
    c1 = epub.EpubHtml(title="P", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    book.add_item(c1)
    book.toc = (epub.Link("ch1.xhtml", "プロローグ", "ch1"),)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1]
    epub.write_epub(str(path), book)
    return str(path)


def test_read_toc_titles(tmp_path):
    p = tmp_path / "toc.json"
    p.write_text(json.dumps({"1": [{"original": "プロローグ", "translated": "Prologue"}]}),
                 encoding="utf-8")
    assert read_toc_titles(str(p)) == {1: "Prologue"}
    assert read_toc_titles(str(tmp_path / "missing.json")) == {}


def test_export_book_roundtrip(tmp_path):
    counter = itertools.count()
    ctrl = AppController(
        library_root=str(tmp_path / "lib"),
        config={"endpoint_type": "openrouter", "api_key": "K", "model": "m"},
    )
    ctrl.book_manager._id_factory = lambda: f"b{next(counter)}"
    book = ctrl.import_book(build_epub(tmp_path / "src.epub"))

    # Simulate a finished translation: write xhtml + toc translation.
    xhtml_dir = ctrl.book_manager.paths.xhtml_dir(book.id)
    xhtml_dir.mkdir(parents=True, exist_ok=True)
    (xhtml_dir / "1.xhtml").write_text(
        "<html><body><p>Chapter 1 EN</p></body></html>", encoding="utf-8")
    ctx_dir = ctrl.book_manager.paths.context_dir(book.id)
    ctx_dir.mkdir(parents=True, exist_ok=True)
    (ctx_dir / f"{book.id}_toc.json").write_text(
        json.dumps({"1": [{"original": "プロローグ", "translated": "Prologue"}]}),
        encoding="utf-8")

    # Edit metadata then export.
    book.metadata.title = "Translated Title"
    book.metadata.language = "en"
    ctrl.book_manager.update_metadata(book.id, book.metadata)

    out = tmp_path / "out.epub"
    ctrl.export_book(book.id, str(out))

    rebuilt = epub.read_epub(str(out))
    assert rebuilt.get_metadata("DC", "title")[0][0] == "Translated Title"
    htmls = [i for i in rebuilt.get_items() if isinstance(i, epub.EpubHtml)]
    joined = " ".join(i.get_content().decode("utf-8") for i in htmls)
    assert "Chapter 1 EN" in joined
    ctrl.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_export.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.epub.toc_titles'`.

- [ ] **Step 3: Create `toc_titles.py`**

```python
"""Read translated TOC titles for export."""

import json
import logging
from typing import Dict

logger = logging.getLogger(__name__)


def read_toc_titles(toc_json_path: str) -> Dict[int, str]:
    try:
        with open(toc_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        logger.debug("No TOC titles at %s: %s", toc_json_path, e)
        return {}

    titles: Dict[int, str] = {}
    for key, entries in data.items():
        if not entries:
            continue
        first = entries[0]
        title = first.get("translated") or first.get("original") or ""
        if title:
            titles[int(key)] = title
    return titles
```

- [ ] **Step 4: Add `update_cover_filename` to `database.py`**

After `set_chapter_status` in `LibraryDatabase`, add:

```python
    def update_cover_filename(self, book_id: str, filename: str) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE books SET cover_filename=? WHERE id=?", (filename, book_id)
            )
```

- [ ] **Step 5: Add `set_cover` to `book_manager.py`**

Add `import os` is already present. Add this method to `BookManager` (after `update_metadata`):

```python
    def set_cover(self, book_id: str, src_image_path: str) -> str:
        ext = os.path.splitext(src_image_path)[1].lower() or ".jpg"
        filename = "cover" + ext
        dest = self.paths.ensure_book_dir(book_id) / filename
        shutil.copyfile(src_image_path, str(dest))
        self._db.update_cover_filename(book_id, filename)
        return filename
```

- [ ] **Step 6: Extend `app_controller.py`**

Add imports at the top of `app_controller.py`:

```python
from ..epub.book_loader import BookSource, load_book_source
from ..epub.epub_exporter import EpubExporter
from ..epub.toc_titles import read_toc_titles
```

Add to `AppController.__init__` (end of method):

```python
        self._sources = {}
```

Add these methods to `AppController`:

```python
    def book_source(self, book_id: str) -> BookSource:
        if book_id not in self._sources:
            self._sources[book_id] = load_book_source(
                str(self.book_manager.paths.original_epub(book_id))
            )
        return self._sources[book_id]

    def translated_xhtml(self, book_id: str, number: int) -> Optional[str]:
        path = self.book_manager.paths.xhtml_dir(book_id) / f"{number}.xhtml"
        if path.exists():
            return path.read_text(encoding="utf-8")
        return None

    def set_cover(self, book_id: str, src_image_path: str) -> str:
        return self.book_manager.set_cover(book_id, src_image_path)

    def save_config(self, new_config: Dict[str, Any]) -> None:
        self.config = new_config
        if self._config_manager is not None:
            self._config_manager.save_config(new_config)

    def export_book(self, book_id: str, output_path: str) -> None:
        book = self.get_book(book_id)
        paths = self.book_manager.paths
        exporter = EpubExporter(str(paths.original_epub(book_id)))
        exporter.apply_translated_xhtml(str(paths.xhtml_dir(book_id)))
        exporter.apply_metadata(book.metadata)
        cover = self.cover_path(book)
        if cover:
            exporter.apply_cover(cover)
        toc_titles = read_toc_titles(str(paths.context_dir(book_id) / f"{book_id}_toc.json"))
        if toc_titles:
            exporter.apply_toc_titles(toc_titles)
        exporter.write(output_path)
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_export.py -v`
Expected: 2 passed.

- [ ] **Step 8: Run full suite**

Run: `python -m pytest tests/library -q`
Expected: all green.

- [ ] **Step 9: Commit**

```bash
git add src/translator/epub/toc_titles.py src/translator/library/database.py src/translator/library/book_manager.py src/translator/library/app_controller.py tests/library/test_export.py
git commit -m "feat(library): export EPUB with metadata + translated TOC, controller extensions"
```

---

### Task 2: Metadata translator (LLM helper)

**Files:**
- Create: `src/translator/core/metadata_translator.py`

**Interfaces:**
- Produces:
  - `MetadataTranslator(endpoint_config: Dict[str, str], model: str)`.
    - `.translate(text: str) -> str` — short LLM call: system "Translate the following book-metadata text to natural English. Output ONLY the translation, no quotes or notes." + user text; returns the stripped completion. Empty input → `""`. On error: logs trace + error and re-raises.

- [ ] **Step 1: Implement `metadata_translator.py`**

```python
"""Small LLM helper to translate book-metadata fields to English."""

import logging

from openai import OpenAI

logger = logging.getLogger(__name__)

_SYSTEM = (
    "Translate the following book-metadata text to natural English. "
    "Output ONLY the translation, with no quotes, labels, or extra commentary."
)


class MetadataTranslator:
    def __init__(self, endpoint_config, model):
        self._model = model
        self._client = OpenAI(
            base_url=endpoint_config.get("base_url"),
            api_key=endpoint_config.get("api_key"),
        )

    def translate(self, text: str) -> str:
        text = (text or "").strip()
        if not text:
            return ""
        try:
            resp = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user", "content": text},
                ],
                temperature=0.3,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            logger.error("Metadata translate failed: %s", e, exc_info=True)
            raise
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.core.metadata_translator; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/core/metadata_translator.py
git commit -m "feat(core): metadata translation helper"
```

---

### Task 3: ReaderView

**Files:**
- Create: `src/translator/ui/reader_view.py`

**Interfaces:**
- Consumes: `AppController` (`book_source`, `translated_xhtml`).
- Produces:
  - `ReaderView(QWidget)`:
    - `__init__(self, book, controller)`.
    - Top bar: a chapter `QComboBox` (1..N labeled by title) and a mode `QComboBox` (Translated / Original / Side-by-side).
    - Body: a `QSplitter` holding two `QWebEngineView`s (left = translated, right = original); in Translated/Original modes one view is hidden and the other fills.
    - Changing chapter or mode reloads: original HTML from `controller.book_source(book.id).chapters_html[n-1]`; translated from `controller.translated_xhtml(book.id, n)` (falls back to a "Not translated yet" message). Uses `setHtml`.

- [ ] **Step 1: Implement `reader_view.py`**

```python
"""In-app reader: translated / original / side-by-side via QWebEngineView."""

import logging

from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QSplitter, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt

logger = logging.getLogger(__name__)

_EMPTY = "<html><body style='font-family:sans-serif;color:#78716c;padding:24px'>Not translated yet.</body></html>"


class ReaderView(QWidget):
    def __init__(self, book, controller):
        super().__init__()
        self.book = book
        self.controller = controller

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Chapter:"))
        self.chapter_combo = QComboBox()
        for ch in book.chapters:
            self.chapter_combo.addItem(f"{ch.number}. {ch.title or 'Chapter ' + str(ch.number)}",
                                       ch.number)
        bar.addWidget(self.chapter_combo, 1)
        bar.addWidget(QLabel("View:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["Translated", "Original", "Side-by-side"])
        bar.addWidget(self.mode_combo)
        root.addLayout(bar)

        self.splitter = QSplitter(Qt.Horizontal)
        self.translated_view = QWebEngineView()
        self.original_view = QWebEngineView()
        self.splitter.addWidget(self.translated_view)
        self.splitter.addWidget(self.original_view)
        root.addWidget(self.splitter, 1)

        self.chapter_combo.currentIndexChanged.connect(self._reload)
        self.mode_combo.currentIndexChanged.connect(self._reload)
        if book.chapters:
            self._reload()

    def _current_number(self):
        return self.chapter_combo.currentData()

    def _reload(self):
        number = self._current_number()
        if number is None:
            return
        try:
            source = self.controller.book_source(self.book.id)
            original = source.chapters_html[number - 1]
        except Exception as e:
            logger.error("Reader original load failed: %s", e, exc_info=True)
            original = _EMPTY
        translated = self.controller.translated_xhtml(self.book.id, number) or _EMPTY

        self.translated_view.setHtml(translated)
        self.original_view.setHtml(original)

        mode = self.mode_combo.currentText()
        self.translated_view.setVisible(mode in ("Translated", "Side-by-side"))
        self.original_view.setVisible(mode in ("Original", "Side-by-side"))
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.ui.reader_view; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/reader_view.py
git commit -m "feat(ui): in-app reader (translated/original/side-by-side)"
```

---

### Task 4: MetadataEditor

**Files:**
- Create: `src/translator/ui/metadata_editor.py`

**Interfaces:**
- Consumes: `AppController` (`update`/`set_cover`/`cover_path`/`endpoint_config`/`model`), `MetadataTranslator` (Task 2), `BookMetadata`.
- Produces:
  - `MetadataEditor(QWidget)`:
    - `__init__(self, book, controller)`.
    - A form: cover preview (`QLabel`) + "Replace cover…" button; fields Title, Author(s) (comma-joined), Description (`QPlainTextEdit`), Tags (comma-joined), Language, Series, Publisher. Title/Description/Tags each have a small "Translate" button.
    - "Save" button writes a `BookMetadata` back via `controller.book_manager.update_metadata` (authors/tags split on commas, trimmed).
    - Translate buttons: build a `MetadataTranslator(controller.endpoint_config(), controller.model())`, set a wait cursor, translate the field's current text, replace it; on error show a `QMessageBox`.

- [ ] **Step 1: Implement `metadata_editor.py`**

```python
"""Edit a book's metadata, with per-field LLM translate buttons."""

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..core.metadata_translator import MetadataTranslator
from ..library.models import BookMetadata

logger = logging.getLogger(__name__)


class MetadataEditor(QWidget):
    def __init__(self, book, controller):
        super().__init__()
        self.book = book
        self.controller = controller

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(16)

        top = QHBoxLayout()
        self.cover_label = QLabel()
        self.cover_label.setFixedSize(120, 170)
        self.cover_label.setScaledContents(True)
        self._load_cover()
        top.addWidget(self.cover_label)
        replace_btn = QPushButton("Replace cover…")
        replace_btn.setObjectName("Ghost")
        replace_btn.clicked.connect(self._replace_cover)
        top.addWidget(replace_btn)
        top.addStretch(1)
        root.addLayout(top)

        form = QFormLayout()
        form.setSpacing(12)
        md = book.metadata
        self.title = QLineEdit(md.title)
        self.authors = QLineEdit(", ".join(md.authors))
        self.description = QPlainTextEdit(md.description)
        self.description.setFixedHeight(120)
        self.tags = QLineEdit(", ".join(md.tags))
        self.language = QLineEdit(md.language)
        self.series = QLineEdit(md.series)
        self.publisher = QLineEdit(md.publisher)

        form.addRow("Title", self._with_translate(self.title))
        form.addRow("Author(s)", self.authors)
        form.addRow("Description", self._with_translate(self.description))
        form.addRow("Tags", self._with_translate(self.tags))
        form.addRow("Language", self.language)
        form.addRow("Series", self.series)
        form.addRow("Publisher", self.publisher)
        root.addLayout(form)

        save = QPushButton("Save")
        save.clicked.connect(self._save)
        root.addWidget(save)
        root.addStretch(1)

    def _with_translate(self, field):
        row = QHBoxLayout()
        container = QWidget()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(field, 1)
        btn = QPushButton("Translate")
        btn.setObjectName("Ghost")
        btn.clicked.connect(lambda: self._translate_field(field))
        row.addWidget(btn)
        container.setLayout(row)
        return container

    def _field_text(self, field):
        return field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()

    def _set_field_text(self, field, text):
        if isinstance(field, QPlainTextEdit):
            field.setPlainText(text)
        else:
            field.setText(text)

    def _translate_field(self, field):
        text = self._field_text(field)
        if not text.strip():
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            translator = MetadataTranslator(
                self.controller.endpoint_config(), self.controller.model()
            )
            result = translator.translate(text)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            logger.error("Translate failed: %s", e, exc_info=True)
            QMessageBox.critical(self, "Translate failed", str(e))
            return
        QApplication.restoreOverrideCursor()
        if result:
            self._set_field_text(field, result)

    def _load_cover(self):
        cover = self.controller.cover_path(self.book)
        if cover:
            pm = QPixmap(cover)
            if not pm.isNull():
                self.cover_label.setPixmap(pm)
                return
        self.cover_label.setText("No cover")

    def _replace_cover(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose cover image", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        try:
            self.controller.set_cover(self.book.id, path)
        except Exception as e:
            logger.error("Cover replace failed: %s", e, exc_info=True)
            QMessageBox.critical(self, "Cover failed", str(e))
            return
        self.book = self.controller.get_book(self.book.id)
        self._load_cover()

    def _split(self, text):
        return [p.strip() for p in text.split(",") if p.strip()]

    def _save(self):
        md = BookMetadata(
            title=self.title.text().strip(),
            authors=self._split(self.authors.text()),
            description=self.description.toPlainText().strip(),
            tags=self._split(self.tags.text()),
            language=self.language.text().strip(),
            series=self.series.text().strip(),
            publisher=self.publisher.text().strip(),
        )
        try:
            self.controller.book_manager.update_metadata(self.book.id, md)
        except Exception as e:
            logger.error("Metadata save failed: %s", e, exc_info=True)
            QMessageBox.critical(self, "Save failed", str(e))
            return
        QMessageBox.information(self, "Saved", "Metadata saved.")
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.ui.metadata_editor; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/metadata_editor.py
git commit -m "feat(ui): metadata editor with per-field translate + cover replace"
```

---

### Task 5: GlossaryView

**Files:**
- Create: `src/translator/ui/glossary_view.py`

**Interfaces:**
- Consumes: `AppController.book_manager.paths.context_dir`.
- Produces:
  - `GlossaryView(QWidget)`:
    - `__init__(self, book, controller)`.
    - A `QTabWidget` with tabs Characters / Places / Terms / Notes; each shows the corresponding `context/{book_id}_{kind}.json` content in a `QPlainTextEdit` (pretty-printed JSON; empty `{}` if absent) and a "Save" button writing the edited JSON back (validates `json.loads`, shows a `QMessageBox` on parse error).
    - A "Reload" button re-reads all four files from disk.

- [ ] **Step 1: Implement `glossary_view.py`**

```python
"""Per-book glossary: view/edit characters/places/terms/notes JSON."""

import json
import logging

from PySide6.QtWidgets import (
    QHBoxLayout, QMessageBox, QPlainTextEdit, QPushButton, QTabWidget,
    QVBoxLayout, QWidget,
)

logger = logging.getLogger(__name__)

_KINDS = ["characters", "places", "terms", "notes"]


class GlossaryView(QWidget):
    def __init__(self, book, controller):
        super().__init__()
        self.book = book
        self.controller = controller
        self._editors = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(12)

        self.tabs = QTabWidget()
        for kind in _KINDS:
            page = QWidget()
            layout = QVBoxLayout(page)
            editor = QPlainTextEdit()
            self._editors[kind] = editor
            layout.addWidget(editor, 1)
            save = QPushButton(f"Save {kind}")
            save.clicked.connect(lambda _c=False, k=kind: self._save(k))
            layout.addWidget(save)
            self.tabs.addTab(page, kind.capitalize())
        root.addWidget(self.tabs, 1)

        reload_btn = QPushButton("Reload")
        reload_btn.setObjectName("Ghost")
        reload_btn.clicked.connect(self.reload)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(reload_btn)
        root.addLayout(bar)

        self.reload()

    def _path(self, kind):
        return self.controller.book_manager.paths.context_dir(self.book.id) / f"{self.book.id}_{kind}.json"

    def reload(self):
        for kind in _KINDS:
            path = self._path(kind)
            text = "{}"
            if path.exists():
                try:
                    text = json.dumps(json.loads(path.read_text(encoding="utf-8")),
                                      ensure_ascii=False, indent=2)
                except (OSError, ValueError) as e:
                    logger.error("Glossary read %s failed: %s", path, e, exc_info=True)
            self._editors[kind].setPlainText(text)

    def _save(self, kind):
        editor = self._editors[kind]
        try:
            data = json.loads(editor.toPlainText())
        except ValueError as e:
            QMessageBox.warning(self, "Invalid JSON", f"{kind}: {e}")
            return
        path = self._path(kind)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as e:
            logger.error("Glossary save %s failed: %s", path, e, exc_info=True)
            QMessageBox.critical(self, "Save failed", str(e))
            return
        QMessageBox.information(self, "Saved", f"{kind} saved.")
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.ui.glossary_view; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/glossary_view.py
git commit -m "feat(ui): glossary view (characters/places/terms/notes)"
```

---

### Task 6: SettingsView

**Files:**
- Create: `src/translator/ui/settings_view.py`

**Interfaces:**
- Consumes: `AppController` (`config`, `save_config`), `PROVIDERS`.
- Produces:
  - `SettingsView(QWidget)`:
    - `__init__(self, controller)`.
    - Essentials form bound to `controller.config`: endpoint type (`QComboBox` over `PROVIDERS` keys), API key (`QLineEdit`, password echo) for the active provider's `api_key_config_key`, endpoint URL (for providers with `url_config_key`), model (`QLineEdit` bound to the active provider's `model_config_key`), selected providers (`QLineEdit` comma list, OpenRouter only), temperature / chunk_tokens / max_tokens / max_concurrent_chapters (`QLineEdit`s), context_mode + notes_mode (`QCheckBox`).
    - Changing endpoint type rebinds the api-key/url/model fields to that provider's config keys.
    - "Save" writes the values back into a copy of `controller.config` and calls `controller.save_config(...)` (numbers parsed with fallback to existing value).

- [ ] **Step 1: Implement `settings_view.py`**

```python
"""Global settings: configure the active provider, model, and core tuning."""

import logging

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QVBoxLayout, QWidget,
)

from ..providers import PROVIDERS

logger = logging.getLogger(__name__)


def _to_number(text, fallback):
    try:
        return type(fallback)(text)
    except (TypeError, ValueError):
        return fallback


class SettingsView(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        cfg = controller.config

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        title = QLabel("Settings")
        title.setObjectName("H1")
        root.addWidget(title)

        form = QFormLayout()
        form.setSpacing(12)

        self.endpoint = QComboBox()
        for key in PROVIDERS:
            self.endpoint.addItem(PROVIDERS[key].display_name, key)
        self._select_combo(self.endpoint, cfg.get("endpoint_type", "openrouter"))
        self.endpoint.currentIndexChanged.connect(self._rebind_provider)
        form.addRow("Endpoint", self.endpoint)

        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        form.addRow("API key", self.api_key)
        self.url = QLineEdit()
        form.addRow("Endpoint URL", self.url)
        self.model = QLineEdit()
        form.addRow("Model", self.model)
        self.providers = QLineEdit()
        form.addRow("Providers (csv)", self.providers)

        self.temperature = QLineEdit(str(cfg.get("temperature", 0.9)))
        form.addRow("Temperature", self.temperature)
        self.chunk_tokens = QLineEdit(str(cfg.get("chunk_tokens", 7000)))
        form.addRow("Chunk tokens", self.chunk_tokens)
        self.max_tokens = QLineEdit(str(cfg.get("max_tokens", 12000)))
        form.addRow("Max tokens", self.max_tokens)
        self.max_concurrent = QLineEdit(str(cfg.get("max_concurrent_chapters", 4)))
        form.addRow("Max concurrent chapters", self.max_concurrent)

        self.context_mode = QCheckBox()
        self.context_mode.setChecked(bool(cfg.get("context_mode", True)))
        form.addRow("Context mode", self.context_mode)
        self.notes_mode = QCheckBox()
        self.notes_mode.setChecked(bool(cfg.get("notes_mode", False)))
        form.addRow("Notes mode", self.notes_mode)

        root.addLayout(form)

        save = QPushButton("Save")
        save.clicked.connect(self._save)
        root.addWidget(save)
        root.addStretch(1)

        self._rebind_provider()

    def _select_combo(self, combo, data):
        idx = combo.findData(data)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _active_provider(self):
        return PROVIDERS[self.endpoint.currentData()]

    def _rebind_provider(self):
        cfg = self.controller.config
        provider = self._active_provider()
        self.api_key.setText(cfg.get(provider.api_key_config_key, ""))
        self.model.setText(cfg.get(provider.model_config_key, provider.default_model))
        if provider.url_config_key:
            self.url.setEnabled(True)
            self.url.setText(cfg.get(provider.url_config_key, "") or provider.default_base_url)
        else:
            self.url.setEnabled(False)
            self.url.setText(provider.default_base_url)
        is_or = provider.can_fetch_providers
        self.providers.setEnabled(is_or)
        self.providers.setText(", ".join(cfg.get("selected_providers", [])) if is_or else "")

    def _save(self):
        cfg = dict(self.controller.config)
        provider = self._active_provider()
        cfg["endpoint_type"] = provider.key
        cfg[provider.api_key_config_key] = self.api_key.text().strip()
        cfg[provider.model_config_key] = self.model.text().strip()
        if provider.url_config_key:
            cfg[provider.url_config_key] = self.url.text().strip()
        if provider.can_fetch_providers:
            cfg["selected_providers"] = [p.strip() for p in self.providers.text().split(",") if p.strip()]
        cfg["temperature"] = _to_number(self.temperature.text(), cfg.get("temperature", 0.9))
        cfg["chunk_tokens"] = _to_number(self.chunk_tokens.text(), cfg.get("chunk_tokens", 7000))
        cfg["max_tokens"] = _to_number(self.max_tokens.text(), cfg.get("max_tokens", 12000))
        cfg["max_concurrent_chapters"] = _to_number(self.max_concurrent.text(), cfg.get("max_concurrent_chapters", 4))
        cfg["context_mode"] = self.context_mode.isChecked()
        cfg["notes_mode"] = self.notes_mode.isChecked()
        try:
            self.controller.save_config(cfg)
        except Exception as e:
            logger.error("Settings save failed: %s", e, exc_info=True)
            QMessageBox.critical(self, "Save failed", str(e))
            return
        QMessageBox.information(self, "Saved", "Settings saved. Restart translations to apply.")
```

- [ ] **Step 2: Verify it imports**

Run: `python -c "import src.translator.ui.settings_view; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add src/translator/ui/settings_view.py
git commit -m "feat(ui): global settings view"
```

---

### Task 7: Enable tabs, export action, settings page; repoint main.py (user-verified)

**Files:**
- Modify: `src/translator/ui/book_view.py` (real Reader/Metadata/Glossary tabs + Export button)
- Modify: `run_library.py` (real SettingsView page)
- Create: `src/translator/ui/legacy/__init__.py`
- Move: `src/translator/ui/main_window.py` → `src/translator/ui/legacy/main_window.py`
- Modify: `src/translator/ui/__init__.py` (drop the `EpubTranslatorApp` export)
- Modify: `main.py` (launch the new shell)

**Interfaces:**
- `BookView` gains real tabs and a `export_requested = Signal(str)` (book_id), with an "Export EPUB" button in the header.

- [ ] **Step 1: Rewrite `book_view.py` with real tabs + export**

Replace the entire body of `src/translator/ui/book_view.py` with:

```python
"""A single book's detail view: header + Chapters/Reader/Metadata/Glossary tabs."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from .chapters_view import ChaptersView
from .glossary_view import GlossaryView
from .metadata_editor import MetadataEditor
from .reader_view import ReaderView


class BookView(QWidget):
    back = Signal()
    translate_requested = Signal(str, list)
    export_requested = Signal(str)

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
        export_btn = QPushButton("Export EPUB")
        export_btn.clicked.connect(lambda: self.export_requested.emit(self.book.id))
        header.addWidget(export_btn)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.chapters_view = ChaptersView(book)
        self.chapters_view.translate_requested.connect(
            lambda nums: self.translate_requested.emit(self.book.id, nums)
        )
        self.tabs.addTab(self.chapters_view, "Chapters")
        self.tabs.addTab(ReaderView(book, controller), "Reader")
        self.tabs.addTab(MetadataEditor(book, controller), "Metadata")
        self.tabs.addTab(GlossaryView(book, controller), "Glossary")
        root.addWidget(self.tabs, 1)

    def on_chapter_status(self, book_id, number, status, error):
        if book_id == self.book.id:
            self.chapters_view.set_status(number, status)
```

- [ ] **Step 2: Wire export + SettingsView in `run_library.py`**

In `run_library.py`, replace the `settings_placeholder` block with a real settings view and add export handling. Change the imports to add:

```python
from src.translator.ui.settings_view import SettingsView
from PySide6.QtWidgets import QFileDialog, QMessageBox
```

Replace:

```python
    settings_placeholder = QLabel("Settings — coming soon")
    settings_placeholder.setObjectName("Muted")
    shell.add_page(settings_placeholder, 2)
```

with:

```python
    shell.add_page(SettingsView(controller), 2)
```

And in `open_book`, after connecting `translate_requested`, add an export handler:

```python
        def do_export(book_id):
            path, _ = QFileDialog.getSaveFileName(shell, "Export EPUB", "", "EPUB (*.epub)")
            if not path:
                return
            try:
                controller.export_book(book_id, path)
            except Exception as e:
                QMessageBox.critical(shell, "Export failed", str(e))
                return
            QMessageBox.information(shell, "Exported", f"Saved to {path}")
        view.export_requested.connect(do_export)
```

Remove the now-unused `QLabel` import if present (leave other imports intact).

- [ ] **Step 3: Move the old UI aside**

```bash
mkdir -p src/translator/ui/legacy
git mv src/translator/ui/main_window.py src/translator/ui/legacy/main_window.py
```

Create `src/translator/ui/legacy/__init__.py`:

```python
"""Retired single-book UI, kept for reference."""
```

- [ ] **Step 4: Update `src/translator/ui/__init__.py`**

Open it; remove the line importing/exporting `EpubTranslatorApp` (and its entry in `__all__` if present). If the file becomes only a docstring, leave the docstring.

- [ ] **Step 5: Repoint `main.py`**

Replace the body of `main.py` with:

```python
"""Main entry point for the EPUB Library application."""

import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from src.translator.library.app_controller import AppController
from src.translator.library.translation_controller import TranslationController
from src.translator.ui.activity_view import ActivityView
from src.translator.ui.app_shell import AppShell
from src.translator.ui.book_view import BookView
from src.translator.ui.library_view import LibraryView
from src.translator.ui.settings_view import SettingsView
from src.translator.ui.theme import apply_theme
from src.translator.utils.logging_config import setup_logging

from PySide6.QtWidgets import QFileDialog, QMessageBox


def main():
    log_dir = Path.home() / ".epub-translator" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    setup_logging(log_file=str(log_dir / "translator.log"), level=logging.INFO, console=True)
    logger = logging.getLogger(__name__)

    try:
        app = QApplication(sys.argv)
        app.setApplicationName("EPUB Library")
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

            def do_export(bid):
                path, _ = QFileDialog.getSaveFileName(shell, "Export EPUB", "", "EPUB (*.epub)")
                if not path:
                    return
                try:
                    controller.export_book(bid, path)
                except Exception as e:
                    QMessageBox.critical(shell, "Export failed", str(e))
                    return
                QMessageBox.information(shell, "Exported", f"Saved to {path}")
            view.export_requested.connect(do_export)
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
        shell.add_page(SettingsView(controller), 2)
        shell.resize(1200, 800)
        shell.show()
        sys.exit(app.exec())
    except Exception as e:
        logger.critical("Fatal error in main: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
```

- [ ] **Step 6: Verify imports (no event loop)**

Run: `python -c "import src.translator.ui.book_view, run_library, main; print('ok')"`
Expected: `ok`.

- [ ] **Step 7: Full test suite**

Run: `python -m pytest tests/library -q`
Expected: all green.

- [ ] **Step 8: User acceptance (manual — `python main.py`)**

Confirm:
1. App launches into the library (themed shell).
2. Open a book → **Reader** renders a chapter; toggling Translated/Original/Side-by-side works.
3. **Metadata** tab: edit fields, "Translate" fills English (uses your configured model), Save persists; reopen shows saved values; Replace cover updates the preview.
4. **Glossary** tab: shows characters/places/terms/notes JSON; editing + Save persists.
5. ⚙ **Settings**: shows current config; changing model/keys + Save persists to `translator_config.json`/`.env`.
6. **Export EPUB**: produces a `.epub` with translated chapters, edited metadata, and translated TOC titles; opens in a reader.

- [ ] **Step 9: Commit**

```bash
git add -A
git commit -m "feat(ui): enable reader/metadata/glossary/export tabs, settings page, repoint main.py to new app"
```

---

## Self-Review

**Spec coverage:** §4.3 Reader (Task 3), Metadata editor + per-field Translate + cover (Tasks 2,4), Glossary (Task 5); §4.5 Settings (Task 6); §5 Export with metadata + translated TOC (Task 1); old UI moved aside + `main.py` repointed (Task 7). Per-field metadata translate (§"Metadata translation" decision) — Tasks 2,4.

**Deferred / out of scope:** background-threaded metadata translate (synchronous w/ wait cursor here), advanced settings fields (reasoning, top_k, context-filter — still editable via JSON), per-job Activity logs.

**Placeholder scan:** none — complete code or precise edit instructions per step. Export + toc-title helpers are pytest-gated; UI is import-checked + manually accepted.

**Type consistency:** `export_book(book_id, output_path)` and `read_toc_titles(path) -> {int: str}` consistent across Task 1 + `EpubExporter.apply_toc_titles` (Plan 1). `BookView.export_requested = Signal(str)` matches `do_export(book_id)`. `MetadataTranslator(endpoint_config, model)` consumed with `controller.endpoint_config()`/`controller.model()`. `SettingsView` uses provider attributes (`api_key_config_key`, `model_config_key`, `url_config_key`, `can_fetch_providers`) exactly as defined in `providers.py`. `AppController.book_source`/`translated_xhtml`/`set_cover`/`save_config`/`export_book` defined in Task 1 and consumed by Reader/Metadata/Settings/launcher.
```
