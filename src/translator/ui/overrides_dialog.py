"""Per-book settings overrides: override selected global defaults for one book."""

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QVBoxLayout, QWidget,
)


class OverridesDialog(QDialog):
    """Edit the per-book settings_overrides dict against the global defaults."""

    def __init__(self, book, global_config, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Overrides — {book.metadata.title or book.id}")
        self.setMinimumWidth(420)
        self._rows = {}
        ov = book.settings_overrides or {}
        g = global_config

        root = QVBoxLayout(self)
        info = QLabel("Checked rows override the global default for this book.")
        info.setObjectName("Muted")
        info.setWordWrap(True)
        root.addWidget(info)

        form = QFormLayout()
        form.setSpacing(10)
        root.addLayout(form)

        self._add_bool(form, "context_mode", "Context mode", ov, bool(g.get("context_mode", True)))
        self._add_bool(form, "notes_mode", "Notes mode", ov, bool(g.get("notes_mode", False)))
        self._add_line(form, "model", "Model", ov, str(g.get("model", "")), str)
        self._add_line(form, "temperature", "Temperature", ov, str(g.get("temperature", 0.9)), float)
        self._add_line(form, "chunk_tokens", "Chunk tokens", ov, str(g.get("chunk_tokens", 7000)), int)
        self._add_line(form, "max_tokens", "Max tokens", ov, str(g.get("max_tokens", 12000)), int)
        self._add_combo(form, "json_output_mode", "JSON output", ov,
                        ["off", "json_object", "json_schema"], str(g.get("json_output_mode", "off")))

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _wrap(self, cb, editor):
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(cb)
        row.addWidget(editor, 1)
        return container

    def _add_bool(self, form, key, label, ov, default):
        cb = QCheckBox("Override")
        editor = QCheckBox("Enabled")
        is_ov = key in ov
        cb.setChecked(is_ov)
        editor.setEnabled(is_ov)
        editor.setChecked(bool(ov.get(key, default)))
        cb.toggled.connect(editor.setEnabled)
        self._rows[key] = ("bool", cb, editor)
        form.addRow(label, self._wrap(cb, editor))

    def _add_line(self, form, key, label, ov, default, cast):
        cb = QCheckBox("Override")
        editor = QLineEdit(str(ov.get(key, default)))
        is_ov = key in ov
        cb.setChecked(is_ov)
        editor.setEnabled(is_ov)
        cb.toggled.connect(editor.setEnabled)
        self._rows[key] = ("line", cb, editor, cast)
        form.addRow(label, self._wrap(cb, editor))

    def _add_combo(self, form, key, label, ov, choices, default):
        cb = QCheckBox("Override")
        editor = QComboBox()
        editor.addItems(choices)
        current = str(ov.get(key, default))
        idx = editor.findText(current)
        if idx >= 0:
            editor.setCurrentIndex(idx)
        is_ov = key in ov
        cb.setChecked(is_ov)
        editor.setEnabled(is_ov)
        cb.toggled.connect(editor.setEnabled)
        self._rows[key] = ("combo", cb, editor)
        form.addRow(label, self._wrap(cb, editor))

    def get_overrides(self) -> dict:
        out = {}
        for key, row in self._rows.items():
            kind, cb = row[0], row[1]
            if not cb.isChecked():
                continue
            if kind == "bool":
                out[key] = row[2].isChecked()
            elif kind == "combo":
                out[key] = row[2].currentText()
            elif kind == "line":
                editor, cast = row[2], row[3]
                try:
                    out[key] = cast(editor.text().strip())
                except (TypeError, ValueError):
                    pass  # skip unparseable value -> inherit global
        return out
