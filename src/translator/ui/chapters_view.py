"""Per-book chapter list with status badges and translate actions."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMenu,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..library.chapter_select import (
    all_chapter_numbers,
    parse_range_spec,
    remaining_chapter_numbers,
)

STATUS_COLORS = {
    "new": "#78716c",
    "queued": "#2563eb",
    "translating": "#d97706",
    "done": "#16a34a",
    "failed": "#dc2626",
}


class ChaptersView(QWidget):
    translate_requested = Signal(list)
    read_requested = Signal(int)

    def __init__(self, book):
        super().__init__()
        self._book = book
        self._row_by_number = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.addWidget(QLabel(f"{len(book.chapters)} chapters"))
        header.addStretch(1)
        translate_btn = QPushButton("Translate ▾")
        translate_btn.setMenu(self._build_menu())
        header.addWidget(translate_btn)
        root.addLayout(header)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["#", "Title", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setColumnWidth(0, 56)
        self.table.setColumnWidth(2, 120)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        root.addWidget(self.table, 1)

        self.refresh(book)

    def _on_double_click(self, item) -> None:
        num_item = self.table.item(item.row(), 0)
        if num_item is not None:
            self.read_requested.emit(num_item.data(Qt.UserRole))

    def _build_menu(self) -> QMenu:
        menu = QMenu(self)
        for label, handler in [
            ("Selected", self._emit_selected),
            ("Range…", self._emit_range),
            ("All", self._emit_all),
            ("Remaining", self._emit_remaining),
        ]:
            action = QAction(label, self)
            action.triggered.connect(handler)
            menu.addAction(action)
        return menu

    def refresh(self, book) -> None:
        self._book = book
        self._row_by_number.clear()
        self.table.setRowCount(len(book.chapters))
        for row, ch in enumerate(book.chapters):
            self._row_by_number[ch.number] = row
            num_item = QTableWidgetItem(str(ch.number))
            num_item.setData(Qt.UserRole, ch.number)
            title_item = QTableWidgetItem(ch.title or f"Chapter {ch.number}")
            status_item = QTableWidgetItem(ch.status)
            status_item.setForeground(QColor(STATUS_COLORS.get(ch.status, "#78716c")))
            self.table.setItem(row, 0, num_item)
            self.table.setItem(row, 1, title_item)
            self.table.setItem(row, 2, status_item)

    def set_status(self, number, status) -> None:
        row = self._row_by_number.get(number)
        if row is None:
            return
        item = self.table.item(row, 2)
        if item is not None:
            item.setText(status)
            item.setForeground(QColor(STATUS_COLORS.get(status, "#78716c")))

    def _selected_numbers(self):
        rows = {idx.row() for idx in self.table.selectedIndexes()}
        return sorted(self.table.item(r, 0).data(Qt.UserRole) for r in rows)

    def _emit_selected(self):
        nums = self._selected_numbers()
        if not nums:
            QMessageBox.information(self, "No selection", "Select one or more chapters first.")
            return
        self.translate_requested.emit(nums)

    def _emit_range(self):
        text, ok = QInputDialog.getText(self, "Translate range", "e.g. 1-5 or 1,3,5-7:")
        if not ok or not text.strip():
            return
        try:
            nums = parse_range_spec(text, len(self._book.chapters))
        except ValueError:
            QMessageBox.warning(self, "Invalid range", "Could not parse that range.")
            return
        if nums:
            self.translate_requested.emit(nums)

    def _emit_all(self):
        self.translate_requested.emit(all_chapter_numbers(self._book))

    def _emit_remaining(self):
        self.translate_requested.emit(remaining_chapter_numbers(self._book))
