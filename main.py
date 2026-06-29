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
from src.translator.ui.debug_view import BookDebugManager, DebugView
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
        activity.set_book_lookup(controller.get_book)
        activity.stop_all.connect(translator.stop_all)
        debug = DebugView()
        translator.worker_log.connect(debug.on_worker_log)
        book_debug = BookDebugManager(translator)
        state = {"book_view": None}

        def open_book(book_id):
            book = controller.get_book(book_id)
            if book is None:
                return
            old_view = state["book_view"]
            view = BookView(book, controller, translator=translator, debug_manager=book_debug)
            # Detach the previous view's borrowed Debug pane so it survives the
            # deleteLater inside open_detail (no-op if it already moved here).
            if old_view is not None and old_view is not view:
                old_view.release_debug()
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

            def do_clear(bid):
                try:
                    translator.clear_translation(bid)
                except Exception as e:
                    logger.error("Clear translation failed: %s", e, exc_info=True)
                    QMessageBox.critical(shell, "Clear failed", str(e))
                    return
                library.update_book_progress(bid)
                open_book(bid)  # rebuild the detail with reset state
            view.clear_requested.connect(do_clear)

            state["book_view"] = view
            shell.open_detail(view)

        def on_status(book_id, number, status, error):
            activity.on_chapter_status(book_id, number, status, error)
            if status in ("done", "failed", "new"):
                library.update_book_progress(book_id)
            bv = state["book_view"]
            if bv is not None:
                bv.on_chapter_status(book_id, number, status, error)

        library.open_book.connect(open_book)
        translator.chapter_status_changed.connect(on_status)

        shell.add_page(library, 0)
        shell.add_page(activity, 1)
        shell.add_page(debug, 2)
        def on_settings_saved(cfg):
            translator.set_max_concurrent(cfg.get("max_concurrent_chapters", 4))
            # Drop cached per-book services so new model/temperature/top_p/etc.
            # take effect on the next translation, even for already-translated books.
            translator.invalidate_all()

        settings = SettingsView(controller, on_saved=on_settings_saved)
        shell.add_page(settings, 3)
        shell.resize(1200, 800)
        shell.show()
        sys.exit(app.exec())
    except Exception as e:
        logger.critical("Fatal error in main: %s", e, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
