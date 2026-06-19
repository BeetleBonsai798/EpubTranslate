# Engine Refactor + Job Scheduler Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wrap the existing `TranslationWorker` engine behind a clean per-book interface and add a global-cap `JobScheduler` so multiple books can translate simultaneously, respecting "1 worker per book when context mode is on."

**Architecture:** `resolve_settings()` merges global defaults with per-book overrides into a flat settings dict. `load_book_source()` reads a book's `original.epub` into the chapter HTML list + `toc_map` the engine expects. `TranslationService` builds a `TranslationWorker` for one book over a chosen set of chapter numbers, writing into that book's managed folder. `JobScheduler` owns a global concurrency cap and per-book active-worker accounting; its scheduling logic is Qt-agnostic via an injected `runner` callable, so it is fully unit-testable. The real runner (Qt threads) is wired in the last task and verified by running the app.

**Tech Stack:** Python 3.9+, existing `TranslationWorker` (`src/translator/core/translation_worker.py:32-228`, 28-kwarg constructor), `ebooklib`, `pytest`. Reuses `BookManager.paths` and `Book`/`Chapter` from Plan 1.

## Global Constraints

- Python `requires-python = ">=3.9"` — no 3.10+-only syntax in evaluated annotations.
- No backwards compatibility with the old single-book flow.
- Never add AI/Claude attribution or `Co-Authored-By` lines in commits.
- try/except must print stack trace AND error to the terminal (`logging.error(..., exc_info=True)`), not only UI.
- Do NOT run the GUI; testable tasks are verified via pytest. The final Qt-wiring task (Task 5) is verified by the user running the app — its acceptance is documented, not pytest-gated.
- Chapter numbering stays 1-indexed/positional over `EpubHtml` items, identical to Plan 1's importer and the existing engine, so `xhtml/{n}.xhtml` paths line up.
- Context mode ⇒ exactly 1 concurrent worker for that book (engine constraint: workers share the per-book context DB).
- Per-book working data lives under `BookManager.paths.book_dir(book_id)`; `output_folder` passed to the worker is that book dir, `epub_name` is the `book_id`.

---

### Task 1: Settings resolution

**Files:**
- Create: `src/translator/library/settings.py`
- Test: `tests/library/test_settings.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `DEFAULT_OVERRIDABLE_KEYS: tuple` — the setting keys a book may override: `("model", "temperature", "max_tokens", "chunk_tokens", "context_mode", "notes_mode", "frequency_penalty", "top_p", "top_k", "json_output_mode")`.
  - `resolve_settings(global_config: Dict[str, Any], overrides: Dict[str, Any]) -> Dict[str, Any]` — returns a new dict = `global_config` updated by only the keys in `overrides` that are in `DEFAULT_OVERRIDABLE_KEYS` (ignores unknown override keys; never mutates inputs).

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_settings.py`:

```python
from src.translator.library.settings import (
    DEFAULT_OVERRIDABLE_KEYS,
    resolve_settings,
)


def test_resolve_returns_global_when_no_overrides():
    g = {"model": "m1", "temperature": 0.9, "context_mode": True}
    out = resolve_settings(g, {})
    assert out == g
    assert out is not g  # new dict, no mutation


def test_overrides_apply_for_allowed_keys():
    g = {"model": "m1", "temperature": 0.9, "context_mode": True}
    out = resolve_settings(g, {"model": "m2", "context_mode": False})
    assert out["model"] == "m2"
    assert out["context_mode"] is False
    assert out["temperature"] == 0.9


def test_unknown_override_keys_ignored():
    g = {"model": "m1"}
    out = resolve_settings(g, {"api_key": "secret", "model": "m2"})
    assert "api_key" not in out
    assert out["model"] == "m2"


def test_inputs_not_mutated():
    g = {"model": "m1"}
    overrides = {"model": "m2"}
    resolve_settings(g, overrides)
    assert g == {"model": "m1"}
    assert overrides == {"model": "m2"}


def test_overridable_keys_constant():
    assert "context_mode" in DEFAULT_OVERRIDABLE_KEYS
    assert "model" in DEFAULT_OVERRIDABLE_KEYS
    assert "api_key" not in DEFAULT_OVERRIDABLE_KEYS
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_settings.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.library.settings'`.

- [ ] **Step 3: Implement `settings.py`**

```python
"""Resolve effective per-book settings from global defaults + overrides."""

from typing import Any, Dict

DEFAULT_OVERRIDABLE_KEYS = (
    "model",
    "temperature",
    "max_tokens",
    "chunk_tokens",
    "context_mode",
    "notes_mode",
    "frequency_penalty",
    "top_p",
    "top_k",
    "json_output_mode",
)


def resolve_settings(
    global_config: Dict[str, Any], overrides: Dict[str, Any]
) -> Dict[str, Any]:
    """Return global_config with allowed override keys applied. Inputs untouched."""
    resolved = dict(global_config)
    for key in DEFAULT_OVERRIDABLE_KEYS:
        if key in overrides:
            resolved[key] = overrides[key]
    return resolved
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_settings.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/translator/library/settings.py tests/library/test_settings.py
git commit -m "feat(library): per-book settings resolution"
```

---

### Task 2: Book source loader

**Files:**
- Create: `src/translator/epub/book_loader.py`
- Test: `tests/library/test_book_loader.py`

**Interfaces:**
- Consumes: `_collect_toc_links` (reuse from `epub_importer.py`, Task 4 of Plan 1).
- Produces:
  - `BookSource` dataclass: `chapters_html: List[str]`, `toc_map: Dict[int, List[Dict[str, str]]]`, `book: "epub.EpubBook"`.
  - `load_book_source(original_epub_path: str) -> BookSource` — reads the EPUB, returns the chapter HTML strings (decoded, in `EpubHtml` order, 1-indexed) and `toc_map` shaped exactly like the engine's existing `_build_toc_map` output: `{chapter_number: [{"original": title, "href": href}, ...]}`.

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_book_loader.py`:

```python
from ebooklib import epub

from src.translator.epub.book_loader import BookSource, load_book_source


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-1")
    book.set_title("T")
    book.set_language("ja")
    c1 = epub.EpubHtml(title="P", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    c2 = epub.EpubHtml(title="One", file_name="ch2.xhtml", lang="ja")
    c2.content = "<html><body><p>本文2</p></body></html>"
    book.add_item(c1)
    book.add_item(c2)
    book.toc = (epub.Link("ch1.xhtml", "プロローグ", "ch1"),
                epub.Link("ch2.xhtml", "第一章", "ch2"))
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]
    epub.write_epub(str(path), book)
    return str(path)


def test_load_book_source(tmp_path):
    p = build_epub(tmp_path / "t.epub")
    src = load_book_source(p)
    assert isinstance(src, BookSource)
    # chapter HTML strings present and decoded
    assert any("本文1" in h for h in src.chapters_html)
    # toc_map keyed by chapter number, with original+href
    all_titles = [e["original"] for entries in src.toc_map.values() for e in entries]
    assert "プロローグ" in all_titles
    assert "第一章" in all_titles
    for entries in src.toc_map.values():
        for e in entries:
            assert "original" in e and "href" in e
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_book_loader.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.epub.book_loader'`.

- [ ] **Step 3: Implement `book_loader.py`**

```python
"""Load a book's original EPUB into the chapter HTML + toc_map the engine expects."""

import logging
from dataclasses import dataclass, field
from typing import Dict, List

from ebooklib import epub

from .epub_importer import _collect_toc_links

logger = logging.getLogger(__name__)


@dataclass
class BookSource:
    chapters_html: List[str] = field(default_factory=list)
    toc_map: Dict[int, List[Dict[str, str]]] = field(default_factory=dict)
    book: "epub.EpubBook" = None


def load_book_source(original_epub_path: str) -> BookSource:
    try:
        book = epub.read_epub(original_epub_path)
    except Exception as e:
        logger.error("Failed to read EPUB %s: %s", original_epub_path, e, exc_info=True)
        raise

    html_items = [i for i in book.get_items() if isinstance(i, epub.EpubHtml)]
    chapters_html = [item.content.decode("utf-8") for item in html_items]
    file_to_number = {item.file_name: i for i, item in enumerate(html_items, start=1)}

    links = []
    for entry in book.toc:
        _collect_toc_links(entry, links)

    toc_map: Dict[int, List[Dict[str, str]]] = {}
    for link in links:
        href = link.href or ""
        file_path = href.split("#")[0] if "#" in href else href
        for fname, number in file_to_number.items():
            if fname == file_path or fname.endswith("/" + file_path) or file_path.endswith("/" + fname):
                toc_map.setdefault(number, []).append(
                    {"original": link.title or "", "href": link.href or ""}
                )
                break

    return BookSource(chapters_html=chapters_html, toc_map=toc_map, book=book)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_book_loader.py -v`
Expected: 1 passed.

- [ ] **Step 5: Commit**

```bash
git add src/translator/epub/book_loader.py tests/library/test_book_loader.py
git commit -m "feat(epub): book source loader (chapters + toc_map)"
```

---

### Task 3: Job scheduler (Qt-agnostic core)

**Files:**
- Create: `src/translator/library/job_scheduler.py`
- Test: `tests/library/test_job_scheduler.py`

**Interfaces:**
- Consumes: nothing (runner injected).
- Produces:
  - `Job` dataclass: `book_id: str`, `chapter_number: int`.
  - `JobScheduler(max_concurrent: int, runner: Callable[[Job, Callable[[], None]], None])` where `runner(job, on_done)` starts the work for one chapter and must call `on_done()` exactly once when that chapter finishes (success or failure). The scheduler never blocks inside `runner`.
    - `.submit_book(book_id: str, chapter_numbers: List[int], single_worker: bool) -> None` — enqueues chapters for a book; `single_worker=True` caps that book to 1 in-flight chapter at a time. Triggers a pump.
    - `.active_count() -> int` — total in-flight chapters.
    - `.book_active_count(book_id: str) -> int` — in-flight chapters for a book.
    - `.pending_count() -> int` — queued-but-not-started chapters across all books.
    - Internal `_pump()` — starts jobs while `active_count() < max_concurrent` and the next runnable job's book is under its per-book limit (1 if `single_worker`, else `max_concurrent`). On each `on_done`, decrement counters and pump again.
  - Thread-safety: guard counters/queues with a `threading.Lock` (real runners call `on_done` from worker threads).

- [ ] **Step 1: Write the failing test**

Create `tests/library/test_job_scheduler.py`:

```python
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


def test_all_jobs_eventually_run():
    runner = ManualRunner()
    sched = JobScheduler(max_concurrent=2, runner=runner)
    sched.submit_book("A", [1, 2, 3], single_worker=False)
    # Drain everything.
    while sched.active_count() > 0:
        job = runner.started[-1]
        runner.complete(job.book_id, job.chapter_number)
    assert sched.pending_count() == 0
    assert len(runner.started) == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_job_scheduler.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.library.job_scheduler'`.

- [ ] **Step 3: Implement `job_scheduler.py`**

```python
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

    def __init__(self, max_concurrent: int, runner: Callable[[Job, Callable[[], None]], None]):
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

    def active_count(self) -> int:
        with self._lock:
            return self._active_total

    def book_active_count(self, book_id) -> int:
        with self._lock:
            return self._active_by_book.get(book_id, 0)

    def pending_count(self) -> int:
        with self._lock:
            return len(self._queue)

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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_job_scheduler.py -v`
Expected: 4 passed.

> Note on `_start` outside the lock: the runner is invoked without holding `_lock` so a synchronous runner that calls `on_done()` immediately won't deadlock (re-entrant `_pump`). The `ManualRunner` test stores `on_done` instead of calling it, exercising the async path.

- [ ] **Step 5: Commit**

```bash
git add src/translator/library/job_scheduler.py tests/library/test_job_scheduler.py
git commit -m "feat(library): global-cap job scheduler"
```

---

### Task 4: TranslationService input building

**Files:**
- Create: `src/translator/core/translation_service.py`
- Test: `tests/library/test_translation_service.py`

**Interfaces:**
- Consumes: `resolve_settings` (Task 1), `load_book_source` (Task 2), `BookManager.paths`/`Book` (Plan 1), `TranslationWorker` (existing).
- Produces:
  - `TranslationService(book: Book, paths: LibraryPaths, global_config: Dict[str, Any], endpoint_config: Dict[str, Any], providers_list: List[str])`.
    - `.resolved: Dict[str, Any]` — `resolve_settings(global_config, book.settings_overrides)` (computed in `__init__`).
    - `.build_worker_kwargs(chapter_numbers: List[int], worker_id: int) -> Dict[str, Any]` — returns the exact kwargs dict for the `TranslationWorker` constructor: `output_folder` = `str(paths.book_dir(book.id))`, `epub_name` = `book.id`, `all_chapters` = full chapter HTML list from `load_book_source`, `epub_book` = the loaded book, `toc_map` = the loaded toc_map, `chapter_queue` = a `queue.Queue` pre-filled with `(n, chapters_html[n-1])` for each requested `n`, plus all tuning fields pulled from `.resolved` (model, temperature, max_tokens, max_tokens_per_chunk=chunk_tokens, frequency_penalty, top_p, top_k, context_mode, notes_mode, json_output_mode), and the passed `endpoint_config`/`providers_list`.
  - `.single_worker -> bool` property — `bool(self.resolved.get("context_mode"))` (drives the scheduler's per-book limit).

- [ ] **Step 1: Write the failing test** (reuses the `build_epub` fixture; copy it in)

Create `tests/library/test_translation_service.py`:

```python
import queue

from ebooklib import epub

from src.translator.core.translation_service import TranslationService
from src.translator.library.models import Book, BookMetadata
from src.translator.library.paths import LibraryPaths


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-1")
    book.set_title("T")
    book.set_language("ja")
    c1 = epub.EpubHtml(title="P", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    c2 = epub.EpubHtml(title="One", file_name="ch2.xhtml", lang="ja")
    c2.content = "<html><body><p>本文2</p></body></html>"
    book.add_item(c1)
    book.add_item(c2)
    book.toc = (epub.Link("ch1.xhtml", "P", "ch1"), epub.Link("ch2.xhtml", "One", "ch2"))
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]
    epub.write_epub(str(path), book)
    return str(path)


def make_service(tmp_path, overrides=None):
    paths = LibraryPaths(str(tmp_path / "lib"))
    book_id = "b1"
    paths.ensure_book_dir(book_id)
    src = build_epub(paths.original_epub(book_id))
    book = Book(id=book_id, metadata=BookMetadata(title="T"),
                settings_overrides=overrides or {})
    global_config = {
        "model": "deepseek/x", "temperature": 0.9, "max_tokens": 12000,
        "chunk_tokens": 7000, "frequency_penalty": 0.0, "top_p": 0.95, "top_k": 0,
        "context_mode": True, "notes_mode": False, "json_output_mode": "off",
        "send_previous": False, "previous_chapters": 1, "send_previous_chunks": False,
        "timeout": 60.0, "retries_per_provider": 2,
    }
    return TranslationService(
        book=book, paths=paths, global_config=global_config,
        endpoint_config={"endpoint_type": "openrouter", "base_url": "u", "api_key": "k"},
        providers_list=["novita/fp8"],
    )


def test_single_worker_follows_context_mode(tmp_path):
    assert make_service(tmp_path).single_worker is True
    assert make_service(tmp_path, {"context_mode": False}).single_worker is False


def test_build_worker_kwargs(tmp_path):
    svc = make_service(tmp_path)
    kw = svc.build_worker_kwargs(chapter_numbers=[1], worker_id=0)
    assert kw["epub_name"] == "b1"
    assert kw["model"] == "deepseek/x"
    assert kw["max_tokens_per_chunk"] == 7000
    assert kw["context_mode"] is True
    assert isinstance(kw["chapter_queue"], queue.Queue)
    # queued one chapter as (number, html)
    n, html = kw["chapter_queue"].get_nowait()
    assert n == 1
    assert "本文1" in html
    # all_chapters holds the full book
    assert len(kw["all_chapters"]) >= 2


def test_overrides_change_resolved_model(tmp_path):
    svc = make_service(tmp_path, {"model": "other/model"})
    assert svc.resolved["model"] == "other/model"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/library/test_translation_service.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.translator.core.translation_service'`.

- [ ] **Step 3: Implement `translation_service.py`**

```python
"""Per-book wrapper that prepares a TranslationWorker for the library engine."""

import queue
from typing import Any, Dict, List

from ..epub.book_loader import load_book_source
from ..library.models import Book
from ..library.paths import LibraryPaths
from ..library.settings import resolve_settings


class TranslationService:
    """Owns the resolved settings + source for one book and builds worker kwargs."""

    def __init__(
        self,
        book: Book,
        paths: LibraryPaths,
        global_config: Dict[str, Any],
        endpoint_config: Dict[str, Any],
        providers_list: List[str],
    ):
        self.book = book
        self.paths = paths
        self.endpoint_config = endpoint_config
        self.providers_list = providers_list
        self.resolved = resolve_settings(global_config, book.settings_overrides)
        self._source = load_book_source(str(paths.original_epub(book.id)))

    @property
    def single_worker(self) -> bool:
        return bool(self.resolved.get("context_mode"))

    def build_worker_kwargs(self, chapter_numbers: List[int], worker_id: int) -> Dict[str, Any]:
        r = self.resolved
        chapters_html = self._source.chapters_html

        chapter_queue: "queue.Queue" = queue.Queue()
        for n in chapter_numbers:
            chapter_queue.put((n, chapters_html[n - 1]))

        return {
            "output_folder": str(self.paths.book_dir(self.book.id)),
            "model": r.get("model"),
            "max_tokens_per_chunk": r.get("chunk_tokens"),
            "send_previous": r.get("send_previous", False),
            "previous_chapters": r.get("previous_chapters", 1),
            "send_previous_chunks": r.get("send_previous_chunks", False),
            "worker_id": worker_id,
            "context_mode": r.get("context_mode", False),
            "notes_mode": r.get("notes_mode", False),
            "epub_name": self.book.id,
            "chapter_queue": chapter_queue,
            "all_chapters": chapters_html,
            "temperature": r.get("temperature"),
            "max_tokens": r.get("max_tokens"),
            "frequency_penalty": r.get("frequency_penalty", 0.0),
            "top_p": r.get("top_p", 1.0),
            "top_k": r.get("top_k", 0),
            "timeout": r.get("timeout", 60.0),
            "providers_list": self.providers_list,
            "epub_book": self._source.book,
            "endpoint_config": self.endpoint_config,
            "retries_per_provider": r.get("retries_per_provider", 1),
            "toc_map": self._source.toc_map,
            "json_output_mode": r.get("json_output_mode", "off"),
        }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/library/test_translation_service.py -v`
Expected: 3 passed.

- [ ] **Step 5: Run the full library suite**

Run: `python -m pytest tests/library -q`
Expected: all green (Plan 1 + Tasks 1-4 here).

- [ ] **Step 6: Commit**

```bash
git add src/translator/core/translation_service.py tests/library/test_translation_service.py
git commit -m "feat(core): per-book TranslationService input building"
```

---

### Task 5: Qt runner wiring (integration; user-verified)

**Files:**
- Create: `src/translator/library/translation_runner.py`

**Interfaces:**
- Consumes: `JobScheduler`/`Job` (Task 3), `TranslationService` (Task 4), `TranslationWorker` (existing), `BookManager` (Plan 1).
- Produces:
  - `QtChapterRunner(services_by_book: Dict[str, TranslationService], book_manager: BookManager, on_chapter_status: Callable[[str, int, str, str], None])` — a callable matching the scheduler's `runner(job, on_done)` contract.
    - For each `job`: build worker kwargs for that single chapter via the book's `TranslationService.build_worker_kwargs([job.chapter_number], worker_id)`, create a `TranslationWorker`, move it to a `QThread`, connect `chapter_completed`/`finished` so that on completion it calls `book_manager.set_chapter_status(...)` → `on_done()` → emits status via `on_chapter_status`.
    - Exposes Qt signals (or forwards the worker's `update_progress`) for the Activity view; that wiring belongs to Plan 3's UI but the runner must expose a hook (`on_chapter_status`).

> **Why no pytest here:** this task instantiates real `QThread`s + `TranslationWorker`, which require a `QApplication` and make network calls. Per the project's "user runs the app" rule, acceptance is manual.

- [ ] **Step 1: Implement `translation_runner.py`**

```python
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
                status = (
                    "done"
                    if service.paths.xhtml_dir(job.book_id).joinpath(
                        f"{job.chapter_number}.xhtml"
                    ).exists()
                    else "failed"
                )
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
```

- [ ] **Step 2: Commit**

```bash
git add src/translator/library/translation_runner.py
git commit -m "feat(library): Qt chapter runner wiring JobScheduler to TranslationWorker"
```

- [ ] **Step 3: User acceptance (manual)**

Verified in Plan 3 once the UI can trigger translation: starting two context-on books runs one chapter from each in parallel; chapter rows flip new → translating → done/failed; the global cap is respected.

---

## Self-Review

**Spec coverage:** §3.2 engine reused behind `TranslationService` (Task 4); §3.5 JobScheduler global cap + 1-worker-per-book (Task 3); per-book settings = global + overrides (Task 1, §"Settings scope" decision); book source/toc_map for the engine (Task 2). Qt integration (Task 5) connects them and updates chapter status in SQLite.

**Deferred to Plan 3 (not gaps):** Activity-view progress display, building `global_config`/`endpoint_config` from the Settings UI, triggering `submit_book` from the book view, pause/stop. The runner exposes `on_chapter_status` as the hook.

**Placeholder scan:** none — all code complete. Task 5 is intentionally pytest-free (Qt+network), with documented manual acceptance.

**Type consistency:** `Job(book_id, chapter_number)` used identically in scheduler + runner. `TranslationService.build_worker_kwargs` returns keys matching the `TranslationWorker.__init__` signature at `translation_worker.py:48-55`. `resolve_settings(global_config, overrides)` signature consistent across Tasks 1 and 4. `load_book_source(...).chapters_html/.toc_map/.book` consumed consistently in Task 4.
```
