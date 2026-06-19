"""Temporary launcher for the new library UI (parallel to the old main.py)."""

import sys

from PySide6.QtWidgets import QApplication, QLabel

from src.translator.library.app_controller import AppController
from src.translator.ui.app_shell import AppShell
from src.translator.ui.library_view import LibraryView
from src.translator.ui.theme import apply_theme


def _placeholder(text):
    label = QLabel(text)
    label.setObjectName("Muted")
    label.setContentsMargins(32, 32, 32, 32)
    return label


def main():
    app = QApplication(sys.argv)
    apply_theme(app, "light")

    controller = AppController()
    shell = AppShell()

    library = LibraryView(controller)
    library.open_book.connect(lambda book_id: print(f"open book {book_id}"))

    shell.add_page(library, 0)
    shell.add_page(_placeholder("Activity — coming soon"), 1)
    shell.add_page(_placeholder("Settings — coming soon"), 2)

    shell.resize(1200, 800)
    shell.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
