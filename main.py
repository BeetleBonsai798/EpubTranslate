"""Main entry point for the EPUB Library application."""

import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from src.translator.library.app_controller import AppController
from src.translator.library.translation_controller import TranslationController
from src.translator.ui.activity_view import ActivityView
from src.translator.ui.app_shell import AppShell
from src.translator.ui.book_view import BookView
from src.translator.ui.debug_view import DebugView
from src.translator.ui.library_view import LibraryView
from src.translator.ui.settings_view import SettingsView
from src.translator.ui.theme import apply_theme
from src.translator.utils.logging_config import setup_logging


def main():
    log_dir = Path.home() / ".epub-translator" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    setup_logging(log_file=str(log_dir / "translator.log"), level=logging.INFO, console=True)
    logger = logging.getLogger(__name__)

    try:
        app = QApplication(sys.argv)
        app.setApplicationName("EPUB Library")
        apply_theme(app, "light")

        controller = AppController()
        translator = TranslationController(controller)
        shell = AppShell()

        library = LibraryView(controller, translator=translator)
        activity = ActivityView()
        activity.set_title_lookup(
            lambda book_id: (
                controller.get_book(book_id).metadata.title
                if controller.get_book(book_id) else book_id
            )
        )
        activity.stop_all.connect(translator.stop_all)
        debug = DebugView()
        translator.worker_log.connect(debug.on_worker_log)
        state = {"book_view": None}

        def open_book(book_id):
            book = controller.get_book(book_id)
            if book is None:
                return
            view = BookView(book, controller, translator=translator)
            view.back.connect(lambda: (shell.show_library(), library.refresh()))
            view.translate_requested.connect(translator.start_translation)
            view.stop_requested.connect(translator.stop_book)

            def do_export(bid):
                path, _ = QFileDialog.getSaveFileName(shell, "Export EPUB", "", "EPUB (*.epub)")
                if not path:
                    return
                try:
                    controller.export_book(bid, path)
                except Exception as e:
                    logger.error("Export failed: %s", e, exc_info=True)
                    QMessageBox.critical(shell, "Export failed", str(e))
                    return
                QMessageBox.information(shell, "Exported", f"Saved to {path}")
            view.export_requested.connect(do_export)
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
        shell.add_page(debug, 2)
        shell.add_page(SettingsView(controller), 3)
        shell.resize(1200, 800)
        shell.show()
        sys.exit(app.exec())
    except Exception as e:
        logger.critical("Fatal error in main: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
