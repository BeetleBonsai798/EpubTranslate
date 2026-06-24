"""Global activity: live status of queued/running chapters across all books."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .chapters_view import STATUS_COLORS


class ActivityView(QWidget):
    stop_all = Signal()

    def __init__(self):
        super().__init__()
        self._rows = {}
        self._title_lookup = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        header = QHBoxLayout()
        title = QLabel("Activity")
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        stop_btn = QPushButton("Stop all")
        stop_btn.setObjectName("Ghost")
        stop_btn.clicked.connect(self.stop_all.emit)
        header.addWidget(stop_btn)
        root.addLayout(header)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Book", "Chapter", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

    def set_title_lookup(self, fn) -> None:
        self._title_lookup = fn

    def on_chapter_status(self, book_id, number, status, error) -> None:
        key = (book_id, number)
        if status in ("done", "new"):
            # done = finished; new = reset by a stop — neither is "active".
            self._remove(key)
            return
        title = self._title_lookup(book_id) if self._title_lookup else book_id
        if key not in self._rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._rows[key] = row
            book_item = QTableWidgetItem(title)
            book_item.setData(Qt.UserRole, book_id)
            self.table.setItem(row, 0, book_item)
            self.table.setItem(row, 1, QTableWidgetItem(str(number)))
            self.table.setItem(row, 2, QTableWidgetItem(status))
        row = self._rows[key]
        status_item = self.table.item(row, 2)
        status_item.setText(status)
        status_item.setForeground(QColor(STATUS_COLORS.get(status, "#78716c")))

    def _remove(self, key) -> None:
        row = self._rows.pop(key, None)
        if row is None:
            return
        self.table.removeRow(row)
        self._reindex()

    def _reindex(self) -> None:
        new_map = {}
        for r in range(self.table.rowCount()):
            book_item = self.table.item(r, 0)
            num_item = self.table.item(r, 1)
            if book_item is None or num_item is None:
                continue
            new_map[(book_item.data(Qt.UserRole), int(num_item.text()))] = r
        self._rows = new_map
