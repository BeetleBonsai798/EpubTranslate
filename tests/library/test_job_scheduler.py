from src.translator.library.job_scheduler import Job, JobScheduler


class ManualRunner:
    """Records started jobs; lets the test complete them on demand (synchronous control)."""

    def __init__(self):
        self.started = []
        self._done = {}

    def __call__(self, job, on_done):
        self.started.append(job)
        self._done[(job.book_id, job.chapter_number)] = on_done

    def complete(self, book_id, chapter_number):
        self._done.pop((book_id, chapter_number))()


def test_respects_global_cap():
    runner = ManualRunner()
    sched = JobScheduler(max_concurrent=2, runner=runner)
    sched.submit_book("A", [1, 2, 3, 4], single_worker=False)
    # Only 2 may start immediately.
    assert len(runner.started) == 2
    assert sched.active_count() == 2
    assert sched.pending_count() == 2
    # Completing one frees a slot.
    runner.complete("A", 1)
    assert len(runner.started) == 3
    assert sched.active_count() == 2


def test_single_worker_book_limited_to_one():
    runner = ManualRunner()
    sched = JobScheduler(max_concurrent=4, runner=runner)
    sched.submit_book("A", [1, 2, 3], single_worker=True)
    # Context-on book: only 1 in flight despite global cap of 4.
    assert sched.book_active_count("A") == 1
    assert len(runner.started) == 1
    runner.complete("A", 1)
    assert sched.book_active_count("A") == 1
    assert runner.started[-1] == Job("A", 2)


def test_two_single_worker_books_run_in_parallel():
    runner = ManualRunner()
    sched = JobScheduler(max_concurrent=4, runner=runner)
    sched.submit_book("A", [1, 2], single_worker=True)
    sched.submit_book("B", [1, 2], single_worker=True)
    # One chapter from each book runs simultaneously (the simultaneous-books goal).
    assert sched.book_active_count("A") == 1
    assert sched.book_active_count("B") == 1
    assert sched.active_count() == 2


def test_cancel_book_drops_pending_only():
    runner = ManualRunner()
    sched = JobScheduler(max_concurrent=2, runner=runner)
    sched.submit_book("A", [1, 2, 3, 4], single_worker=False)
    # 2 active, 2 pending
    assert sched.active_count() == 2
    cancelled = sched.cancel_book("A")
    assert sorted(cancelled) == [3, 4]
    assert sched.pending_count() == 0
    assert sched.active_count() == 2  # running jobs untouched


def test_cancel_all_returns_pending_jobs():
    runner = ManualRunner()
    sched = JobScheduler(max_concurrent=1, runner=runner)
    sched.submit_book("A", [1, 2], single_worker=False)
    sched.submit_book("B", [1], single_worker=False)
    jobs = sched.cancel_all()
    assert {(j.book_id, j.chapter_number) for j in jobs} == {("A", 2), ("B", 1)}
    assert sched.pending_count() == 0


def test_raising_cap_starts_more_jobs_live():
    runner = ManualRunner()
    sched = JobScheduler(max_concurrent=1, runner=runner)
    sched.submit_book("A", [1, 2, 3], single_worker=False)
    assert sched.active_count() == 1
    assert sched.pending_count() == 2
    # Raising the cap should immediately pump pending jobs into flight.
    sched.set_max_concurrent(3)
    assert sched.active_count() == 3
    assert sched.pending_count() == 0


def test_all_jobs_eventually_run():
    runner = ManualRunner()
    sched = JobScheduler(max_concurrent=2, runner=runner)
    sched.submit_book("A", [1, 2, 3], single_worker=False)
    # Drain everything by completing whichever jobs are still in flight.
    while sched.active_count() > 0:
        book_id, chapter_number = next(iter(runner._done))
        runner.complete(book_id, chapter_number)
    assert sched.pending_count() == 0
    assert len(runner.started) == 3
