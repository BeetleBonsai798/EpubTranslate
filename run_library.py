"""Launcher for the new library UI (parallel to the old main.py)."""

import sys

from PySide6.QtWidgets import QApplication, QLabel

from src.translator.library.app_controller import AppController
from src.translator.library.translation_controller import TranslationController
from src.translator.ui.activity_view import ActivityView
from src.translator.ui.app_shell import AppShell
from src.translator.ui.book_view import BookView
from src.translator.ui.library_view import LibraryView
from src.translator.ui.theme import apply_theme


def main():
    app = QApplication(sys.argv)
    apply_theme(app, "light")

    controller = AppController()
    translator = TranslationController(controller)
    shell = AppShell()

    library = LibraryView(controller)
    activity = ActivityView()
    activity.set_title_lookup(
        lambda book_id: (
            controller.get_book(book_id).metadata.title
            if controller.get_book(book_id) else book_id
        )
    )

    state = {"book_view": None}

    def open_book(book_id):
        book = controller.get_book(book_id)
        if book is None:
            return
        view = BookView(book, controller)
        view.back.connect(lambda: (shell.show_library(), library.refresh()))
        view.translate_requested.connect(translator.start_translation)
        state["book_view"] = view
        shell.open_detail(view)

    def on_status(book_id, number, status, error):
        activity.on_chapter_status(book_id, number, status, error)
        bv = state["book_view"]
        if bv is not None:
            bv.on_chapter_status(book_id, number, status, error)

    library.open_book.connect(open_book)
    translator.chapter_status_changed.connect(on_status)

    shell.add_page(library, 0)
    shell.add_page(activity, 1)
    settings_placeholder = QLabel("Settings — coming soon")
    settings_placeholder.setObjectName("Muted")
    shell.add_page(settings_placeholder, 2)

    shell.resize(1200, 800)
    shell.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
