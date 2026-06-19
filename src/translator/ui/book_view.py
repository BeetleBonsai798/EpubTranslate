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
