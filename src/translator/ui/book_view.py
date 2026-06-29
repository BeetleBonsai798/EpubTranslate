"""A single book's detail view: header + Chapters/Reader/Metadata/Glossary tabs."""

import logging

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QTabWidget, QVBoxLayout, QWidget,
)

from .chapters_view import ChaptersView
from .debug_view import DebugView
from .glossary_view import GlossaryView
from .metadata_editor import MetadataEditor
from .overrides_dialog import OverridesDialog
from .reader_view import ReaderView

logger = logging.getLogger(__name__)


class BookView(QWidget):
    back = Signal()
    translate_requested = Signal(str, list)
    export_requested = Signal(str)
    stop_requested = Signal(str)
    clear_requested = Signal(str)

    def __init__(self, book, controller, translator=None, debug_manager=None):
        super().__init__()
        self.book = book
        self.controller = controller
        self.translator = translator
        self.debug_manager = debug_manager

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
        settings_btn = QPushButton("Book settings")
        settings_btn.setObjectName("Ghost")
        settings_btn.clicked.connect(self._edit_overrides)
        header.addWidget(settings_btn)
        stop_btn = QPushButton("Stop")
        stop_btn.setObjectName("Ghost")
        stop_btn.clicked.connect(lambda: self.stop_requested.emit(self.book.id))
        header.addWidget(stop_btn)
        clear_btn = QPushButton("Clear translation")
        clear_btn.setObjectName("Danger")
        clear_btn.clicked.connect(self._clear_translation)
        header.addWidget(clear_btn)
        import_btn = QPushButton("Import translation data")
        import_btn.setObjectName("Ghost")
        import_btn.clicked.connect(self._import_translation_data)
        header.addWidget(import_btn)
        export_btn = QPushButton("Export EPUB")
        export_btn.clicked.connect(lambda: self.export_requested.emit(self.book.id))
        header.addWidget(export_btn)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.chapters_view = ChaptersView(book)
        self.chapters_view.translate_requested.connect(
            lambda nums: self.translate_requested.emit(self.book.id, nums)
        )
        self.reader_view = ReaderView(book, controller)
        self.chapters_view.read_requested.connect(self._open_reader)
        self.chapters_view.delete_translation_requested.connect(
            self._delete_chapter_translations)
        self.tabs.addTab(self.chapters_view, "Chapters")
        self.tabs.addTab(self.reader_view, "Reader")
        self.tabs.addTab(MetadataEditor(book, controller), "Metadata")
        self.tabs.addTab(GlossaryView(book, controller), "Glossary")

        # Per-book debug: borrow this book's persistent DebugView from the
        # manager so it keeps full history across reopens, like the global one.
        self.debug_view = (
            debug_manager.view_for(book.id) if debug_manager is not None else DebugView()
        )
        self.tabs.addTab(self.debug_view, "Debug")

        root.addWidget(self.tabs, 1)

    def _open_reader(self, number):
        self.reader_view.show_chapter(number)
        self.tabs.setCurrentWidget(self.reader_view)

    def _edit_overrides(self):
        # The raw config stores the model under a provider-specific key
        # (e.g. openrouter_model); resolve it to a plain "model" key so the
        # dialog shows the currently selected model instead of blank.
        global_config = dict(self.controller.config)
        global_config["model"] = self.controller.model()
        dialog = OverridesDialog(self.book, global_config, self)
        if dialog.exec() != QDialog.Accepted:
            return
        overrides = dialog.get_overrides()
        self.controller.update_settings_overrides(self.book.id, overrides)
        self.book.settings_overrides = overrides
        if self.translator is not None:
            self.translator.invalidate_book(self.book.id)

    def _clear_translation(self):
        confirm = QMessageBox.question(
            self, "Clear translation",
            f"Delete all translated files and context for "
            f"“{self.book.metadata.title or self.book.id}”?\n\n"
            "The book, cover and metadata are kept; every chapter resets to "
            "untranslated. This cannot be undone.",
        )
        if confirm == QMessageBox.Yes:
            self.clear_requested.emit(self.book.id)

    def _import_translation_data(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select folder with xhtml/ and context/ directories")
        if not folder:
            return
        try:
            marked = self.controller.import_translation_data(self.book.id, folder)
            for ch in self.book.chapters:
                xhtml_path = self.controller.book_manager.paths.xhtml_dir(
                    self.book.id) / f"{ch.number}.xhtml"
                if xhtml_path.exists():
                    self.chapters_view.set_status(ch.number, "done")
            QMessageBox.information(
                self, "Import complete",
                f"Imported translation data. {marked} chapter(s) marked as done.")
        except Exception as e:
            logger.error("Import translation data failed: %s", e, exc_info=True)
            QMessageBox.critical(self, "Import failed", str(e))

    def _delete_chapter_translations(self, numbers):
        if not numbers:
            return
        n = len(numbers)
        confirm = QMessageBox.question(
            self, "Delete translation",
            f"Delete the translation for {n} selected chapter(s)? "
            "They will reset to untranslated. This cannot be undone.",
        )
        if confirm != QMessageBox.Yes:
            return
        try:
            if self.translator is not None:
                # Routed through the controller so status changes propagate to
                # the chapter list, Activity view and library card.
                self.translator.clear_chapters(self.book.id, numbers)
            else:
                self.controller.delete_chapter_translations(self.book.id, numbers)
                for num in numbers:
                    self.chapters_view.set_status(num, "new")
        except Exception as e:
            logger.error("Delete chapter translation failed: %s", e, exc_info=True)
            QMessageBox.critical(self, "Delete failed", str(e))

    def release_debug(self):
        """Detach the manager-owned Debug view before this BookView is deleted.

        Without this, the borrowed view (a child of our tab widget) would be
        destroyed with us and lose its history. A no-op when the view has
        already moved to another BookView (same-book reopen) — addTab reparents
        it there, so it is no longer in our tab list.
        """
        if self.debug_manager is None or self.debug_view is None:
            return
        idx = self.tabs.indexOf(self.debug_view)
        if idx != -1:
            self.tabs.removeTab(idx)
            self.debug_view.setParent(None)

    def on_chapter_status(self, book_id, number, status, error):
        if book_id == self.book.id:
            self.chapters_view.set_status(number, status)
