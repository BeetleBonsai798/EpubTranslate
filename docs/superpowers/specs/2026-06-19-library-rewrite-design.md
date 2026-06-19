# Library Rewrite — Design Spec

**Date:** 2026-06-19
**Branch:** `library-rewrite`
**Status:** Approved design, pending implementation plan

## 1. Goal

Transform EpubTranslateProd from a single-book-at-a-time translator into a multi-book
**library application**. The user imports EPUBs into a library, edits/translates their
metadata, browses each book's table of contents like a reading app (Kindle/Calibre),
translates chapters (one / a range / all / remaining), runs **multiple books'
translations simultaneously**, reads results in-app, and exports finished EPUBs with the
edited metadata and translated TOC applied.

A later, separate effort will convert this clean desktop app into a commercial product.
That commercialization is explicitly **out of scope** here.

## 2. Approved Decisions

| Topic | Decision |
|-------|----------|
| UI platform | **PySide6 desktop.** Reuse + restructure the translation engine; full clean rewrite of the UI and state layer. Do NOT rewrite the proven translation logic from scratch. |
| Library storage | **Managed folder + SQLite index.** On import, copy the EPUB into a managed library folder; SQLite holds the catalog (metadata, chapter status, settings overrides). |
| Concurrency | **Per-book workers + a single global cap** on concurrent chapter translations. 1 worker per book when that book's context mode is on; more allowed when context is off. |
| Book view | **Chapter list + in-app reader.** TOC list with status + translate actions, plus a rendered reader with Translated / Original / Side-by-side toggle. |
| Metadata | Editable: title, author(s), description, tags/subjects, language, series, publisher, cover (view + replace). **Per-field "Translate" button** uses the configured LLM. |
| Settings scope | **Global defaults + per-book overrides.** Book rows store only the deltas. |
| App shell | **Nav rail (Library / Activity / Settings) + content area.** Nav and content are separate regions so a long title can never cover the rail. |

## 3. Architecture

### 3.1 Package layout

The old `src/translator/ui/main_window.py` monolith (~2185 lines) is **moved aside into a
`legacy/` reference directory, not deleted**. New structure:

```
src/translator/
  library/                  # NEW — the multi-book layer
    book_manager.py         # import / list / delete books; owns the SQLite DB
    models.py               # Book, Chapter dataclasses
    database.py             # SQLite access (schema, migrations, queries)
    job_scheduler.py        # global concurrency cap; routes chapters to per-book workers
  core/                     # REUSED engine, refactored behind a clean interface
    translation_worker.py   # internals intact (translate_chunk, failover, fence repair, XML parse, chunking, context extraction)
    translation_service.py  # NEW — per-book wrapper that owns a TranslationWorker-equivalent for one book
    context_manager.py      # unchanged — still reads/writes per-book JSON
    context_filter.py       # unchanged
    prompts.py              # unchanged (global prompts)
    providers.py            # unchanged
  epub/                     # NEW — split out of epub_rebuilder
    epub_importer.py        # read metadata + cover + chapter list (+ nav TOC titles)
    epub_exporter.py        # refactor of epub_rebuilder; applies edited metadata, cover, translated TOC
  ui/                       # FULL REWRITE
    app_shell.py            # nav rail + content stack
    library_view.py         # cover grid, import, search/sort
    book_view.py            # header + Chapters / Reader / Metadata / Glossary sub-tabs
    reader_view.py          # QWebEngineView with Translated/Original/Side-by-side toggle
    metadata_editor.py      # field editor + per-field Translate buttons
    glossary_view.py        # per-book characters/places/terms/notes view + edit
    activity_view.py        # global running/queued jobs + per-job logs
    settings_view.py        # global defaults
    theme.py                # light/dark QSS palette
  legacy/                   # OLD main_window.py etc., kept for reference
```

### 3.2 Reused vs rewritten

- **Reused (do not rewrite from scratch):** `translate_chunk`, provider failover/retries,
  fence-repair logic, XML response parsing, token chunking, context extraction, the
  pandoc XHTML↔markdown pipeline, `ContextManager`, `ContextFilter`, `prompts`,
  `providers`. These encode hard-won bug fixes (e.g. the missing-closing-tag and
  fence-mismatch failures). They are wrapped, not replaced.
- **Rewritten / removed:** `main_window.py` and all global single-book state
  (`self.epub_book`, `self.chapters`, file-existence status checks, single
  `last_session.json`, worker-tab UI).

### 3.3 Data split — SQLite is the catalog, files are the working data

**SQLite (`library/library.db`):**
- `books` — id, title, author(s), description, tags, language, series, publisher,
  cover path, original epub path, book folder path, import timestamp, settings-overrides
  (JSON column), source language.
- `chapters` — id, book_id (FK), chapter_number (positional, 1-indexed), display_title,
  spine_href, status (`new` / `queued` / `translating` / `done` / `failed`),
  last_error, started_at, completed_at.
- `settings` — global defaults (single row or key/value).

This replaces the fragile "does `3.xhtml` exist?" status check and the single
`last_session.json` resume file.

**Per-book folder (`library/{book_id}/`):**
- `original.epub` — the imported copy (user's source untouched).
- `xhtml/{n}.xhtml` — translated chapters (written by the engine, unchanged).
- `context/*.json` — characters / places / terms / notes / toc, read+written by the
  **existing** `ContextManager` unchanged (near-zero engine churn).
- `cover.*` — extracted cover image (or replaced one).

### 3.4 Chapter model

A chapter remains **one spine HTML document, numbered positionally** — identical to today,
so the engine's chunking and output are unchanged. On import, the EPUB nav TOC is mapped
onto those documents to assign a best-effort **display title** per chapter (same idea as
today's `_build_toc_map`). The reading list shows real titles; translation units are
unchanged.

### 3.5 Job scheduler

A single `JobScheduler` owns the **global cap** (e.g. "max 4 concurrent chapter
translations"). Each book contributes a queue of `queued` chapters; the scheduler pulls
across books up to the cap while enforcing **1 worker per book when that book has context
mode on**. It drives the Activity panel and emits Qt signals for live status updates.
Threading model stays QThread-based (reusing the existing worker pattern), routed
per-book instead of from one shared global queue.

### 3.6 TOC-in-export fix

Today the translated TOC is computed but never written into the exported EPUB (stored only
to JSON). The new `epub_exporter` will **apply translated titles to the nav/TOC** and write
edited metadata + cover into the output EPUB.

### 3.7 No migration

Existing `*_translated/` folders are not imported. The user has saved the name list and
will redo translations in the new library.

## 4. UI

### 4.1 App shell

Slim left **nav rail**: 📚 Library, ⚡ Activity, ⚙ Settings. Main content area swaps.
Light + dark themes, neutral palette, one accent color, system font, generous spacing,
semantic status colors. Clean and restrained — not default-Qt, not over-styled.

### 4.2 Library view

Responsive grid of book cards: cover thumbnail, title, author, status ring/bar
("45% · 12/27 chapters"). Top bar: **+ Import**, search, sort. Click card → open book.
Right-click → Export / Delete / Reveal folder.

### 4.3 Book view

Opens in content area with a back arrow. Header: cover + title + **Translate ▾**
(Selected / Range… / All / Remaining) + **⋯** menu (Export EPUB, per-book settings
overrides, delete). Sub-tabs:
- **Chapters** (primary): TOC list/tree — number, title, status badge
  (new / queued / translating·% / done / failed). Multi-select for range/selected;
  per-row translate + retry.
- **Reader**: chapter rendered in `QWebEngineView`; toggle Translated / Original /
  Side-by-side.
- **Metadata**: edit title, author(s), description, tags/subjects, language, series,
  publisher; cover view/replace. Each text field has a per-field **Translate** button.
  Saved to SQLite; applied on export.
- **Glossary**: per-book characters / places / terms / notes — viewable and editable
  (previously read-only tabs).

### 4.4 Activity view

Global list of running + queued translations across all books: book title, chapter,
progress bar, expandable per-job **log** (replaces today's per-worker log tabs). Shows the
global cap; allows pause/stop of a job or a whole book.

### 4.5 Settings view

Global defaults: API keys, provider/endpoint, model, tuning (temperature, chunk tokens,
reasoning, timeouts, retries), global concurrency cap, theme. Per-book overrides live in
the book's ⋯ menu and store only deltas.

## 5. Core Flows

- **Import:** pick EPUB → copy to `library/{id}/original.epub` → extract metadata + cover
  + chapter list (with nav titles) → write `books` + `chapters` rows → appears in Library
  as "new."
- **Translate:** choose Selected / Range / All / Remaining → chapters → `queued` →
  JobScheduler runs under the global cap (1 worker/book if context on) → Activity +
  Chapters update live via signals → each completed chapter writes `xhtml/{n}.xhtml` and
  flips its row to `done` (or `failed` + error on failure).
- **Export:** build EPUB from `original.epub` + translated `xhtml/` + edited
  metadata/cover + translated TOC titles → save to a user-chosen location.

## 6. Out of Scope (YAGNI)

- Accounts, cloud, licensing, multi-user — the later commercial pass.
- In-app editing of translated chapter *text* (edit via re-translate or post-export).
- Importing existing `*_translated/` folders.
- Web frontend / backend API.

## 7. Database Change Note

This introduces a new SQLite database (`library/library.db`) with `books`, `chapters`, and
`settings` tables. There is no pre-existing DB schema to migrate; this is the initial
schema. The exact column definitions will be finalized in the implementation plan.
