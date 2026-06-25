"""Global-cap scheduler that routes chapter jobs to a runner, Qt-agnostic."""

import logging
import threading
from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, Dict

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    book_id: str
    chapter_number: int


class JobScheduler:
    """Starts jobs up to a global cap, with an optional per-book limit of 1."""

    def __init__(self, max_concurrent: int, runner: Callable[["Job", Callable[[], None]], None]):
        self._max = max_concurrent
        self._runner = runner
        self._lock = threading.Lock()
        self._queue: Deque[Job] = deque()
        self._single_worker: Dict[str, bool] = {}
        self._active_total = 0
        self._active_by_book: Dict[str, int] = {}

    def submit_book(self, book_id, chapter_numbers, single_worker):
        with self._lock:
            self._single_worker[book_id] = single_worker
            for n in chapter_numbers:
                self._queue.append(Job(book_id, n))
        self._pump()

    def set_max_concurrent(self, max_concurrent: int) -> None:
        """Update the global cap live; starts more jobs if the cap was raised."""
        with self._lock:
            self._max = max(1, int(max_concurrent))
        self._pump()

    def active_count(self) -> int:
        with self._lock:
            return self._active_total

    def book_active_count(self, book_id) -> int:
        with self._lock:
            return self._active_by_book.get(book_id, 0)

    def pending_count(self) -> int:
        with self._lock:
            return len(self._queue)

    def cancel_book(self, book_id) -> list:
        """Drop pending (not-yet-started) jobs for a book; return their chapter numbers."""
        with self._lock:
            cancelled = []
            remaining = deque()
            for job in self._queue:
                if job.book_id == book_id:
                    cancelled.append(job.chapter_number)
                else:
                    remaining.append(job)
            self._queue = remaining
            return cancelled

    def cancel_all(self) -> list:
        """Drop all pending jobs; return the removed Job list."""
        with self._lock:
            jobs = list(self._queue)
            self._queue.clear()
            return jobs

    def _book_limit(self, book_id) -> int:
        return 1 if self._single_worker.get(book_id, False) else self._max

    def _pump(self) -> None:
        while True:
            with self._lock:
                if self._active_total >= self._max:
                    return
                chosen = None
                for job in list(self._queue):
                    if self._active_by_book.get(job.book_id, 0) < self._book_limit(job.book_id):
                        chosen = job
                        break
                if chosen is None:
                    return
                self._queue.remove(chosen)
                self._active_total += 1
                self._active_by_book[chosen.book_id] = (
                    self._active_by_book.get(chosen.book_id, 0) + 1
                )
            self._start(chosen)

    def _start(self, job: Job) -> None:
        def on_done() -> None:
            with self._lock:
                self._active_total -= 1
                self._active_by_book[job.book_id] -= 1
            self._pump()

        try:
            self._runner(job, on_done)
        except Exception as e:
            logger.error("runner failed for %s: %s", job, e, exc_info=True)
            on_done()
