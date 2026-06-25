"""In-app reader: translated / original / side-by-side via QWebEngineView."""

import logging

from PySide6.QtCore import Qt
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QSplitter, QVBoxLayout, QWidget,
)

logger = logging.getLogger(__name__)

_EMPTY = "<html><body style='font-family:sans-serif;color:#78716c;padding:24px'>Not translated yet.</body></html>"


class ReaderView(QWidget):
    def __init__(self, book, controller):
        super().__init__()
        self.book = book
        self.controller = controller

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 0)
        root.setSpacing(12)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(QLabel("Chapter:"))
        self.chapter_combo = QComboBox()
        for ch in book.chapters:
            self.chapter_combo.addItem(
                f"{ch.number}. {ch.title or 'Chapter ' + str(ch.number)}", ch.number
            )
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

    def show_chapter(self, number):
        idx = self.chapter_combo.findData(number)
        if idx < 0:
            return
        if self.chapter_combo.currentIndex() == idx:
            self._reload()  # already selected; force a refresh
        else:
            self.chapter_combo.setCurrentIndex(idx)  # triggers _reload via signal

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
