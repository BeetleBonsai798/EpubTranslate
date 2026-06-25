"""Dialogs for picking a fetched model and ordering OpenRouter providers."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)


class ModelPickerDialog(QDialog):
    """Searchable list of fetched models; returns the chosen model id."""

    def __init__(self, models, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select model")
        self.resize(560, 520)
        self._selected = ""

        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter models…")
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _i: self._accept())
        layout.addWidget(self.list, 1)

        for entry in models:
            if isinstance(entry, dict):
                model_id = entry.get("id", "")
                ctx = entry.get("context_length") or 0
                pricing = entry.get("pricing") or {}
                prompt = float(pricing.get("prompt", 0) or 0) * 1_000_000
                label = model_id
                if ctx:
                    label += f"   ·   ctx {ctx:,}"
                if prompt:
                    label += f"   ·   ${prompt:.3f}/1M in"
            else:
                model_id = str(entry)
                label = model_id
            if not model_id:
                continue
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, model_id)
            self.list.addItem(item)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _filter(self, text):
        text = text.lower()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(text not in item.text().lower())

    def _accept(self):
        item = self.list.currentItem()
        if item is not None:
            self._selected = item.data(Qt.UserRole)
        self.accept()

    def selected_id(self) -> str:
        return self._selected


class ProviderPickerDialog(QDialog):
    """Check + order providers for a model; returns the ordered list of ids."""

    def __init__(self, provider_details, current_order, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select & order providers")
        self.resize(640, 560)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Check providers to use, in priority order. Use ↑ / ↓ to reorder."))

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        layout.addWidget(self.list, 1)

        details_by_id = {d["provider_id"]: d for d in provider_details}
        # Checked + ordered first (per current_order), then the rest unchecked.
        ordered_ids = [pid for pid in current_order if pid in details_by_id]
        ordered_ids += [d["provider_id"] for d in provider_details
                        if d["provider_id"] not in current_order]
        for pid in ordered_ids:
            self._add_item(details_by_id[pid], checked=pid in current_order)

        controls = QHBoxLayout()
        up = QPushButton("↑")
        up.clicked.connect(lambda: self._move(-1))
        down = QPushButton("↓")
        down.clicked.connect(lambda: self._move(1))
        controls.addWidget(up)
        controls.addWidget(down)
        controls.addStretch(1)
        layout.addLayout(controls)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_item(self, detail, checked):
        text = (f"{detail['provider_id']}   ·   {detail.get('pricing', '')}"
                f"   ·   ctx {detail.get('context_length', '?')}"
                f"   ·   {detail.get('quantization', '')}"
                f"   ·   up {detail.get('uptime', 'N/A')}")
        item = QListWidgetItem(text)
        item.setData(Qt.UserRole, detail["provider_id"])
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.list.addItem(item)

    def _move(self, delta):
        row = self.list.currentRow()
        if row < 0:
            return
        new_row = row + delta
        if not (0 <= new_row < self.list.count()):
            return
        item = self.list.takeItem(row)
        self.list.insertItem(new_row, item)
        self.list.setCurrentRow(new_row)

    def selected_ids(self):
        ids = []
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.checkState() == Qt.Checked:
                ids.append(item.data(Qt.UserRole))
        return ids
