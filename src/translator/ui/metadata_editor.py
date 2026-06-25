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
        root.setContentsMargins(24, 24, 24, 24)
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
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(field, 1)
        btn = QPushButton("Translate")
        btn.setObjectName("Ghost")
        btn.clicked.connect(lambda: self._translate_field(field))
        row.addWidget(btn)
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
