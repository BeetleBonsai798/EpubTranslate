"""Top-level window: fixed nav rail + swappable content stack."""

from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QMainWindow, QStackedWidget,
    QToolButton, QVBoxLayout, QWidget,
)


class AppShell(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("EPUB Library")
        self.setMinimumSize(1000, 680)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        rail = QFrame()
        rail.setObjectName("NavRail")
        rail.setFixedWidth(64)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(8, 12, 8, 12)
        rail_layout.setSpacing(8)

        self.content = QStackedWidget()

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for i, (glyph, tip) in enumerate(
            [("📚", "Library"), ("⚡", "Activity"), ("⚙", "Settings")]
        ):
            btn = QToolButton()
            btn.setObjectName("NavButton")
            btn.setText(glyph)
            btn.setToolTip(tip)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked, idx=i: self.content.setCurrentIndex(idx))
            self._group.addButton(btn, i)
            rail_layout.addWidget(btn)
            if i == 0:
                btn.setChecked(True)
        rail_layout.addStretch(1)

        layout.addWidget(rail)
        layout.addWidget(self.content, 1)
        self.setCentralWidget(central)

    def add_page(self, widget: QWidget, index: int) -> None:
        self.content.insertWidget(index, widget)
        self.content.setCurrentIndex(0)
