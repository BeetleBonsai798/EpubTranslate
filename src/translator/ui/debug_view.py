"""Debug view: live, color-coded log stream, one tab per active worker."""

from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)


class DebugView(QWidget):
    def __init__(self):
        super().__init__()
        self._panes = {}  # worker_id -> QTextEdit

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        header = QHBoxLayout()
        title = QLabel("Debug — worker logs")
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        clear_btn = QPushButton("Clear")
        clear_btn.setObjectName("Ghost")
        clear_btn.clicked.connect(self.clear)
        header.addWidget(clear_btn)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        root.addWidget(self.tabs, 1)

    def on_worker_log(self, book_id, chapter, worker_id, msg, color):
        pane = self._panes.get(worker_id)
        if pane is None:
            pane = QTextEdit()
            pane.setReadOnly(True)
            pane.setLineWrapMode(QTextEdit.WidgetWidth)
            pane.setFont(QFont("Consolas", 10))
            self._panes[worker_id] = pane
            self.tabs.addTab(pane, f"ch{chapter} · W{worker_id}")
        # Insert as PLAIN text (HTML would collapse spaces/indentation) at the end,
        # coloring via a char format. Streamed fragments concatenate inline; literal
        # spaces and newlines are preserved exactly.
        scrollbar = pane.verticalScrollBar()
        # Follow-tail only if the user is already at the bottom; otherwise leave
        # their scroll position alone so they can read back through the log.
        at_bottom = scrollbar.value() >= scrollbar.maximum() - 4

        # Use a standalone cursor so the user's visible cursor/viewport isn't moved.
        cursor = QTextCursor(pane.document())
        cursor.movePosition(QTextCursor.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color or "#1c1917"))
        cursor.insertText(msg, fmt)

        if at_bottom:
            scrollbar.setValue(scrollbar.maximum())

    def _close_tab(self, index):
        widget = self.tabs.widget(index)
        for wid, pane in list(self._panes.items()):
            if pane is widget:
                self._panes.pop(wid, None)
                break
        self.tabs.removeTab(index)

    def clear(self):
        self.tabs.clear()
        self._panes.clear()


class BookDebugManager:
    """Owns one persistent DebugView per book, always capturing that book's
    worker logs.

    A book's Debug tab borrows its DebugView from here, so the view keeps its
    full history across navigation and reopens — and keeps accumulating even
    while the book isn't open — mirroring the always-on global Debug screen.
    """

    def __init__(self, translator=None):
        self._views = {}  # book_id -> DebugView
        if translator is not None:
            translator.worker_log.connect(self._on_log)

    def _on_log(self, book_id, chapter, worker_id, msg, color):
        self.view_for(book_id).on_worker_log(book_id, chapter, worker_id, msg, color)

    def view_for(self, book_id):
        view = self._views.get(book_id)
        if view is None:
            view = DebugView()
            self._views[book_id] = view
        return view
