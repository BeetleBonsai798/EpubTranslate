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
        on_log: Callable[[str, int, int, str, str], None] = None,
    ):
        self._services = services_by_book
        self._book_manager = book_manager
        self._on_chapter_status = on_chapter_status
        self._on_log = on_log
        self._threads = {}
        self._workers = {}
        self._book_by_worker = {}
        self._worker_seq = 0

    def stop_book(self, book_id: str) -> None:
        for wid, bid in list(self._book_by_worker.items()):
            if bid == book_id:
                worker = self._workers.get(wid)
                if worker is not None:
                    worker.stop()

    def stop_all(self) -> None:
        for worker in list(self._workers.values()):
            worker.stop()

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

            if self._on_log is not None:
                worker.update_progress.connect(
                    lambda msg, wid, color, b=job.book_id, n=job.chapter_number:
                    self._on_log(b, n, wid, msg, color)
                )

            def finalize():
                # Runs on the worker thread when its run() loop finishes.
                xhtml_file = service.paths.xhtml_dir(job.book_id).joinpath(
                    f"{job.chapter_number}.xhtml"
                )
                if xhtml_file.exists():
                    status = "done"
                elif not worker._is_running:
                    status = "new"  # user-initiated stop, not a failure
                else:
                    status = "failed"
                self._book_manager.set_chapter_status(
                    job.book_id, job.chapter_number, status, ""
                )
                self._on_chapter_status(job.book_id, job.chapter_number, status, "")
                thread.quit()  # ask the thread's event loop to stop
                on_done()

            def cleanup(_wid=worker_id):
                # Runs on the main thread after the thread has actually stopped;
                # only now is it safe to drop references and delete the objects.
                w = self._workers.pop(_wid, None)
                t = self._threads.pop(_wid, None)
                self._book_by_worker.pop(_wid, None)
                if w is not None:
                    w.deleteLater()
                if t is not None:
                    t.deleteLater()

            thread.started.connect(worker.run)
            worker.finished.connect(finalize)
            thread.finished.connect(cleanup)
            self._threads[worker_id] = thread
            self._workers[worker_id] = worker
            self._book_by_worker[worker_id] = job.book_id
            thread.start()
        except Exception as e:
            logger.error("Failed to start chapter %s: %s", job, e, exc_info=True)
            self._book_manager.set_chapter_status(
                job.book_id, job.chapter_number, "failed", str(e)
            )
            on_done()
