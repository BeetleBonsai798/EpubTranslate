"""Global activity: per-book translation progress across the library."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

ACTIVE_STATUSES = ("queued", "translating")


class ActivityView(QWidget):
    stop_all = Signal()

    def __init__(self):
        super().__init__()
        # book_id -> {"statuses": {chapter_number: status}, "total": int, "title": str}
        self._books = {}
        self._row_by_book = {}
        self._bar_by_book = {}
        self._book_lookup = None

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

        self.empty_label = QLabel("No active translations.")
        self.empty_label.setObjectName("Muted")
        self.empty_label.setAlignment(Qt.AlignCenter)
        root.addWidget(self.empty_label)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Book", "Progress", "Detail"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.Stretch)
        header_view.setSectionResizeMode(1, QHeaderView.Fixed)
        header_view.setSectionResizeMode(2, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 240)
        self.table.setColumnWidth(2, 200)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.hide()
        root.addWidget(self.table, 1)

    def set_book_lookup(self, fn) -> None:
        """fn(book_id) -> Book (with .metadata and .chapters), or None."""
        self._book_lookup = fn

    def on_chapter_status(self, book_id, number, status, error) -> None:
        if book_id not in self._books:
            self._seed(book_id)
        info = self._books.get(book_id)
        if info is None:
            return
        info["statuses"][number] = status
        self._recompute(book_id)

    def _seed(self, book_id) -> None:
        book = self._book_lookup(book_id) if self._book_lookup else None
        if book is None:
            statuses, total, title = {}, 0, book_id
        else:
            statuses = {c.number: c.status for c in book.chapters}
            total = len(book.chapters)
            title = book.metadata.title or book_id
        self._books[book_id] = {"statuses": statuses, "total": total, "title": title}
        self._add_row(book_id)

    def _add_row(self, book_id) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._row_by_book[book_id] = row

        book_item = QTableWidgetItem(self._books[book_id]["title"])
        book_item.setData(Qt.UserRole, book_id)
        self.table.setItem(row, 0, book_item)

        bar = QProgressBar()
        bar.setTextVisible(True)
        bar.setFormat("%v / %m")
        self.table.setCellWidget(row, 1, bar)
        self._bar_by_book[book_id] = bar

        self.table.setItem(row, 2, QTableWidgetItem(""))
        self._update_visibility()

    def _recompute(self, book_id) -> None:
        info = self._books[book_id]
        statuses = info["statuses"].values()
        done = sum(1 for s in statuses if s == "done")
        running = sum(1 for s in statuses if s in ACTIVE_STATUSES)
        failed = sum(1 for s in statuses if s == "failed")
        total = info["total"] or len(info["statuses"])

        if running == 0:
            # Nothing left queued/translating for this book — drop it from the
            # live view (finished, stopped, or failed-out).
            self._remove(book_id)
            return

        bar = self._bar_by_book.get(book_id)
        if bar is not None:
            bar.setMaximum(max(total, 1))
            bar.setValue(done)
        detail = f"{done}/{total} done · {running} running"
        if failed:
            detail += f" · {failed} failed"
        row = self._row_by_book.get(book_id)
        if row is not None:
            cell = self.table.item(row, 2)
            if cell is not None:
                cell.setText(detail)

    def _remove(self, book_id) -> None:
        self._books.pop(book_id, None)
        self._bar_by_book.pop(book_id, None)
        row = self._row_by_book.pop(book_id, None)
        if row is None:
            return
        self.table.removeRow(row)
        self._reindex()
        self._update_visibility()

    def _reindex(self) -> None:
        new_map = {}
        for r in range(self.table.rowCount()):
            book_item = self.table.item(r, 0)
            if book_item is None:
                continue
            new_map[book_item.data(Qt.UserRole)] = r
        self._row_by_book = new_map

    def _update_visibility(self) -> None:
        has_rows = self.table.rowCount() > 0
        self.table.setVisible(has_rows)
        self.empty_label.setVisible(not has_rows)
