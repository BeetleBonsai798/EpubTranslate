"""Per-book glossary: view/edit characters/places/terms/notes JSON."""

import json
import logging

from PySide6.QtGui import QFont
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
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(12)

        self.tabs = QTabWidget()
        for kind in _KINDS:
            page = QWidget()
            layout = QVBoxLayout(page)
            editor = QPlainTextEdit()
            editor.setFont(QFont("Consolas", 10))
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
