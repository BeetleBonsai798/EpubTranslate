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

# Columns
COL_CHECK, COL_NUM, COL_TITLE, COL_STATUS = 0, 1, 2, 3


class ChaptersView(QWidget):
    translate_requested = Signal(list)
    read_requested = Signal(int)
    delete_translation_requested = Signal(list)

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
        select_all_btn = QPushButton("Select all")
        select_all_btn.setObjectName("Ghost")
        select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        header.addWidget(select_all_btn)
        clear_sel_btn = QPushButton("Clear selection")
        clear_sel_btn.setObjectName("Ghost")
        clear_sel_btn.clicked.connect(lambda: self._set_all_checked(False))
        header.addWidget(clear_sel_btn)
        translate_btn = QPushButton("Translate ▾")
        translate_btn.setMenu(self._build_menu())
        header.addWidget(translate_btn)
        root.addLayout(header)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "#", "Title", "Status"])
        self.table.verticalHeader().setVisible(False)
        # The checkbox column is the only selection mechanism — disable Qt's
        # native row highlight so there aren't two competing "selections".
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnWidth(COL_CHECK, 34)
        self.table.setColumnWidth(COL_NUM, 48)
        self.table.setColumnWidth(COL_STATUS, 120)
        self.table.horizontalHeader().setSectionResizeMode(COL_TITLE, QHeaderView.Stretch)
        self.table.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        root.addWidget(self.table, 1)

        self.refresh(book)

    def _on_header_clicked(self, section) -> None:
        # Clicking the checkbox column header toggles all rows.
        if section == COL_CHECK:
            any_unchecked = any(
                self.table.item(r, COL_CHECK).checkState() != Qt.Checked
                for r in range(self.table.rowCount())
            )
            self._set_all_checked(any_unchecked)

    def _set_all_checked(self, checked) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for r in range(self.table.rowCount()):
            item = self.table.item(r, COL_CHECK)
            if item is not None:
                item.setCheckState(state)

    def _show_context_menu(self, pos) -> None:
        nums = self._selected_numbers()
        if not nums:
            # Fall back to the row under the cursor when nothing is checked.
            item = self.table.itemAt(pos)
            if item is not None:
                check_item = self.table.item(item.row(), COL_CHECK)
                if check_item is not None:
                    nums = [check_item.data(Qt.UserRole)]
        if not nums:
            return
        menu = QMenu(self)
        label = ("Delete translation" if len(nums) == 1
                 else f"Delete translation ({len(nums)} chapters)")
        delete_act = menu.addAction(label)
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen == delete_act:
            self.delete_translation_requested.emit(nums)

    def _on_double_click(self, item) -> None:
        if item.column() == COL_CHECK:
            return  # let the checkbox toggle instead of opening the reader
        check_item = self.table.item(item.row(), COL_CHECK)
        if check_item is not None:
            self.read_requested.emit(check_item.data(Qt.UserRole))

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
            check_item = QTableWidgetItem()
            check_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check_item.setCheckState(Qt.Unchecked)
            check_item.setData(Qt.UserRole, ch.number)
            num_item = QTableWidgetItem(str(ch.number))
            num_item.setData(Qt.UserRole, ch.number)
            title_item = QTableWidgetItem(ch.title or f"Chapter {ch.number}")
            status_item = QTableWidgetItem(ch.status)
            status_item.setForeground(QColor(STATUS_COLORS.get(ch.status, "#78716c")))
            self.table.setItem(row, COL_CHECK, check_item)
            self.table.setItem(row, COL_NUM, num_item)
            self.table.setItem(row, COL_TITLE, title_item)
            self.table.setItem(row, COL_STATUS, status_item)

    def set_status(self, number, status) -> None:
        row = self._row_by_number.get(number)
        if row is None:
            return
        item = self.table.item(row, COL_STATUS)
        if item is not None:
            item.setText(status)
            item.setForeground(QColor(STATUS_COLORS.get(status, "#78716c")))

    def _selected_numbers(self):
        nums = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, COL_CHECK)
            if item is not None and item.checkState() == Qt.Checked:
                nums.append(item.data(Qt.UserRole))
        return sorted(nums)

    def _emit_selected(self):
        nums = self._selected_numbers()
        if not nums:
            QMessageBox.information(
                self, "No selection",
                "Tick the checkbox next to one or more chapters first.")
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
