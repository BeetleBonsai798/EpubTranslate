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
