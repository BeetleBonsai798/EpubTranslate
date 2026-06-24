"""Library grid: import EPUBs and browse them as cover cards."""

import logging

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

logger = logging.getLogger(__name__)


class LibraryView(QWidget):
    open_book = Signal(str)

    def __init__(self, controller, translator=None):
        super().__init__()
        self.controller = controller
        self.translator = translator  # TranslationController; deletes stop-then-remove

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        header = QHBoxLayout()
        title = QLabel("Library")
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search title or author…")
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self.refresh)
        header.addWidget(self.search)
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(["Recently added", "Title", "Progress"])
        self.sort_combo.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.sort_combo)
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
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._show_menu)
        root.addWidget(self.grid, 1)

        self.refresh()

    def _show_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        if item is None:
            return
        book_id = item.data(Qt.UserRole)
        menu = QMenu(self)
        open_act = menu.addAction("Open")
        folder_act = menu.addAction("Open folder")
        menu.addSeparator()
        delete_act = menu.addAction("Delete")
        chosen = menu.exec(self.grid.viewport().mapToGlobal(pos))
        if chosen == open_act:
            self.open_book.emit(book_id)
        elif chosen == folder_act:
            folder = self.controller.book_manager.paths.book_dir(book_id)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        elif chosen == delete_act:
            self._delete(book_id, item.text())

    def _delete(self, book_id, title) -> None:
        confirm = QMessageBox.question(
            self, "Delete book",
            f"Delete “{title}” and all its translations? This cannot be undone.",
        )
        if confirm != QMessageBox.Yes:
            return
        try:
            # Prefer the translation controller so any in-flight/queued translation
            # is stopped before the book's folder is removed.
            if self.translator is not None:
                self.translator.delete_book(book_id)
            else:
                self.controller.delete_book(book_id)
        except Exception as e:
            logger.error("Delete failed for %s: %s", book_id, e, exc_info=True)
            QMessageBox.critical(self, "Delete failed", str(e))
            return
        self.refresh()

    def _placeholder_icon(self) -> QIcon:
        pm = QPixmap(140, 200)
        pm.fill(Qt.lightGray)
        return QIcon(pm)

    def _progress(self, book) -> float:
        total = len(book.chapters)
        if not total:
            return 0.0
        return sum(1 for c in book.chapters if c.is_done) / total

    def _visible_books(self):
        books = self.controller.list_books()
        query = self.search.text().strip().lower() if hasattr(self, "search") else ""
        if query:
            def matches(b):
                hay = (b.metadata.title + " " + " ".join(b.metadata.authors)).lower()
                return query in hay
            books = [b for b in books if matches(b)]
        mode = self.sort_combo.currentText() if hasattr(self, "sort_combo") else "Recently added"
        if mode == "Title":
            books.sort(key=lambda b: (b.metadata.title or "").lower())
        elif mode == "Progress":
            books.sort(key=self._progress, reverse=True)
        else:  # Recently added (newest first); list_books is oldest-first
            books = list(reversed(books))
        return books

    def refresh(self) -> None:
        self.grid.clear()
        for book in self._visible_books():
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
