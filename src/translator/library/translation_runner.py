"""Wires the JobScheduler to real Qt threads running TranslationWorkers."""

import logging
from typing import Callable, Dict

from PySide6.QtCore import QThread

from ..core.translation_service import TranslationService
from ..core.translation_worker import TranslationWorker
from .book_manager import BookManager
from .job_scheduler import Job

logger = logging.getLogger(__name__)


class QtChapterRunner:
    """Runner callable for JobScheduler: one QThread + TranslationWorker per chapter."""

    def __init__(
        self,
        services_by_book: Dict[str, TranslationService],
        book_manager: BookManager,
        on_chapter_status: Callable[[str, int, str, str], None],
    ):
        self._services = services_by_book
        self._book_manager = book_manager
        self._on_chapter_status = on_chapter_status
        self._threads = {}
        self._workers = {}
        self._worker_seq = 0

    def __call__(self, job: Job, on_done: Callable[[], None]) -> None:
        try:
            service = self._services[job.book_id]
            self._worker_seq += 1
            worker_id = self._worker_seq
            kwargs = service.build_worker_kwargs([job.chapter_number], worker_id)

            self._book_manager.set_chapter_status(
                job.book_id, job.chapter_number, "translating", ""
            )
            self._on_chapter_status(job.book_id, job.chapter_number, "translating", "")

            thread = QThread()
            worker = TranslationWorker(**kwargs)
            worker.moveToThread(thread)

            def finalize(_wid=worker_id):
                xhtml_file = service.paths.xhtml_dir(job.book_id).joinpath(
                    f"{job.chapter_number}.xhtml"
                )
                status = "done" if xhtml_file.exists() else "failed"
                self._book_manager.set_chapter_status(
                    job.book_id, job.chapter_number, status, ""
                )
                self._on_chapter_status(job.book_id, job.chapter_number, status, "")
                thread.quit()
                self._threads.pop(_wid, None)
                self._workers.pop(_wid, None)
                on_done()

            thread.started.connect(worker.run)
            worker.finished.connect(finalize)
            self._threads[worker_id] = thread
            self._workers[worker_id] = worker
            thread.start()
        except Exception as e:
            logger.error("Failed to start chapter %s: %s", job, e, exc_info=True)
            self._book_manager.set_chapter_status(
                job.book_id, job.chapter_number, "failed", str(e)
            )
            on_done()
