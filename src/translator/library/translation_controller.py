"""Qt-facing translation orchestration: scheduler + runner + per-book services."""

import logging
from typing import Dict, List

from PySide6.QtCore import QObject, Signal

from ..core.translation_service import TranslationService
from .app_controller import (
    AppController,
    build_endpoint_config,
    resolve_model,
    resolve_providers_list,
)
from .job_scheduler import Job, JobScheduler
from .translation_runner import QtChapterRunner

logger = logging.getLogger(__name__)


class TranslationController(QObject):
    chapter_status_changed = Signal(str, int, str, str)
    worker_log = Signal(str, int, int, str, str)  # book_id, chapter, worker_id, msg, color

    def __init__(self, app_controller: AppController):
        super().__init__()
        self._app = app_controller
        self._services: Dict[str, TranslationService] = {}
        self._qt_runner = QtChapterRunner(
            self._services, app_controller.book_manager, self._emit_status,
            on_log=self._emit_log,
        )
        self._scheduler = JobScheduler(
            max_concurrent=app_controller.config.get("max_concurrent_chapters", 4),
            runner=self._runner,
        )

    def _runner(self, job: Job, on_done):
        self._qt_runner(job, on_done)

    def _emit_status(self, book_id, number, status, error):
        self.chapter_status_changed.emit(book_id, number, status, error)

    def _emit_log(self, book_id, number, worker_id, msg, color):
        self.worker_log.emit(book_id, number, worker_id, msg, color)

    def _ensure_service(self, book_id: str) -> TranslationService:
        if book_id in self._services:
            return self._services[book_id]
        book = self._app.get_book(book_id)
        config = dict(self._app.config)
        config["model"] = resolve_model(config)
        service = TranslationService(
            book=book,
            paths=self._app.book_manager.paths,
            global_config=config,
            endpoint_config=build_endpoint_config(config),
            providers_list=resolve_providers_list(config),
        )
        self._services[book_id] = service
        return service

    def start_translation(self, book_id: str, chapter_numbers: List[int]) -> None:
        if not chapter_numbers:
            return
        try:
            service = self._ensure_service(book_id)
        except Exception as e:
            logger.error("Could not prepare book %s: %s", book_id, e, exc_info=True)
            return
        for n in chapter_numbers:
            self._app.book_manager.set_chapter_status(book_id, n, "queued", "")
            self._emit_status(book_id, n, "queued", "")
        self._scheduler.submit_book(book_id, chapter_numbers, service.single_worker)

    def is_translating(self, book_id: str) -> bool:
        return self._scheduler.book_active_count(book_id) > 0

    def set_max_concurrent(self, max_concurrent: int) -> None:
        """Apply a new global concurrency cap without restarting the app."""
        self._scheduler.set_max_concurrent(max_concurrent)

    def invalidate_book(self, book_id: str) -> None:
        """Drop the cached service so the next translation picks up new overrides."""
        self._services.pop(book_id, None)

    def invalidate_all(self) -> None:
        """Drop every cached service so the next translation of any book picks up
        new global settings (model, temperature, top_p, etc.)."""
        self._services.clear()

    def clear_translation(self, book_id: str) -> None:
        """Stop any in-flight work, delete translated files + context, reset state."""
        self.stop_book(book_id)
        self._app.clear_translation(book_id)
        self.invalidate_book(book_id)

    def clear_chapters(self, book_id: str, numbers) -> None:
        """Delete the translation for specific chapters and reset them to 'new'."""
        self._app.delete_chapter_translations(book_id, numbers)
        for n in numbers:
            self._emit_status(book_id, n, "new", "")

    def stop_book(self, book_id: str) -> None:
        for n in self._scheduler.cancel_book(book_id):
            self._app.book_manager.set_chapter_status(book_id, n, "new", "")
            self._emit_status(book_id, n, "new", "")
        self._qt_runner.stop_book(book_id)

    def stop_all(self) -> None:
        for job in self._scheduler.cancel_all():
            self._app.book_manager.set_chapter_status(job.book_id, job.chapter_number, "new", "")
            self._emit_status(job.book_id, job.chapter_number, "new", "")
        self._qt_runner.stop_all()

    def delete_book(self, book_id: str) -> None:
        """Stop any in-flight/queued translation for the book, then delete it."""
        self.stop_book(book_id)
        self._services.pop(book_id, None)
        self._app.delete_book(book_id)
