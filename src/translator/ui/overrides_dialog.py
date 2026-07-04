"""Per-book settings overrides: override selected global defaults for one book."""

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget,
)

REASONING_EFFORTS = ["minimal", "low", "medium", "high", "xhigh"]


class OverridesDialog(QDialog):
    """Edit the per-book settings_overrides dict against the global defaults.

    Every translation-affecting global setting can be overridden here. Each row
    has an "Override" checkbox; only checked rows are written to the book's
    settings_overrides, everything else inherits the global default. Connection
    settings (endpoint, API key, URL, provider list) stay global by design.
    """

    def __init__(self, book, global_config, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Overrides — {book.metadata.title or book.id}")
        self.setMinimumWidth(480)
        self.resize(500, 640)
        self._rows = {}
        ov = book.settings_overrides or {}
        g = global_config

        root = QVBoxLayout(self)
        info = QLabel("Checked rows override the global default for this book.")
        info.setObjectName("Muted")
        info.setWordWrap(True)
        root.addWidget(info)

        # Long list -> scrollable body.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.setSpacing(10)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        self._section(form, "Model & tuning")
        self._add_line(form, "model", "Model", ov, str(g.get("model", "")), str)
        self._add_line(form, "temperature", "Temperature", ov, g.get("temperature", 0.9), float)
        self._add_line(form, "top_p", "Top-p", ov, g.get("top_p", 0.95), float)
        self._add_line(form, "top_k", "Top-k", ov, g.get("top_k", 0), int)
        self._add_line(form, "frequency_penalty", "Frequency penalty", ov, g.get("frequency_penalty", 0.0), float)
        self._add_line(form, "chunk_tokens", "Chunk tokens", ov, g.get("chunk_tokens", 7000), int)
        self._add_line(form, "max_tokens", "Max tokens", ov, g.get("max_tokens", 12000), int)
        self._add_line(form, "timeout", "Timeout (s)", ov, g.get("timeout", 10.0), float)
        self._add_line(form, "retries_per_provider", "Retries per provider", ov, g.get("retries_per_provider", 2), int)

        self._section(form, "Reasoning")
        self._add_bool(form, "reasoning_enabled", "Enable reasoning", ov, bool(g.get("reasoning_enabled", False)))
        self._add_combo(form, "reasoning_effort", "Effort", ov, REASONING_EFFORTS, str(g.get("reasoning_effort", "medium")))
        self._add_line(form, "reasoning_max_tokens", "Reasoning max tokens", ov, g.get("reasoning_max_tokens", 0), int)
        self._add_bool(form, "reasoning_exclude", "Exclude reasoning from output", ov, bool(g.get("reasoning_exclude", False)))

        self._section(form, "Previous context")
        self._add_bool(form, "send_previous", "Send previous chapters", ov, bool(g.get("send_previous", False)))
        self._add_line(form, "previous_chapters", "Previous chapters", ov, g.get("previous_chapters", 1), int)
        self._add_bool(form, "send_previous_chunks", "Send previous chunks", ov, bool(g.get("send_previous_chunks", False)))
        self._add_line(form, "previous_toc_count", "Previous TOC count", ov, g.get("previous_toc_count", 10), int)

        self._section(form, "Context & notes")
        self._add_bool(form, "context_mode", "Context mode", ov, bool(g.get("context_mode", True)))
        self._add_bool(form, "notes_mode", "Notes mode", ov, bool(g.get("notes_mode", False)))
        self._add_bool(form, "context_filter_enabled", "Context filter (relevance)", ov, bool(g.get("context_filter_enabled", False)))
        self._add_bool(form, "context_filter_characters", "Filter characters", ov, bool(g.get("context_filter_characters", False)))
        self._add_bool(form, "context_filter_places", "Filter places", ov, bool(g.get("context_filter_places", True)))
        self._add_bool(form, "context_filter_terms", "Filter terms", ov, bool(g.get("context_filter_terms", True)))

        self._section(form, "Advanced")
        self._add_bool(form, "log_requests", "Log full request to Debug", ov, bool(g.get("log_requests", True)))
        self._add_bool(form, "loosen_restrictions", "Loosen restrictions (accept missing closing tag)", ov, bool(g.get("loosen_restrictions", True)))
        self._add_bool(form, "repair_attribute_blocks", "Repair mangled {#id .class} attribute blocks", ov, bool(g.get("repair_attribute_blocks", True)))
        self._add_bool(form, "reject_structural_mismatch", "Reject on ::: fence / {#id} count mismatch", ov, bool(g.get("reject_structural_mismatch", True)))

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _section(self, form, text):
        label = QLabel(text)
        label.setObjectName("H2")
        sep = QFrame()
        sep.setObjectName("SectionSep")
        sep.setFrameShape(QFrame.HLine)
        form.addRow(sep)
        form.addRow(label)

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

    def _add_combo(self, form, key, label, ov, options, default):
        cb = QCheckBox("Override")
        editor = QComboBox()
        editor.addItems(options)
        idx = editor.findText(str(ov.get(key, default)))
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
