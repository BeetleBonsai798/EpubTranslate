# EpubTranslate — Library

A PySide6 desktop application for translating EPUB books with LLMs, organised as a
multi-book **library**. Import EPUBs, translate chapters (one, a range, all, or only the
remaining) across **multiple books simultaneously**, read the results in-app, edit and
translate metadata, and export finished EPUBs.

Optimised for **DeepSeek v3.1 / v3.2** via OpenRouter or a custom OpenAI-compatible
endpoint, but any compatible model works.

## Features

- **Library** — import EPUBs into a managed library (the originals are copied in, never
  modified); browse them as a cover grid with search and sort.
- **Per-book view** with tabs:
  - **Chapters** — the table of contents with live status badges
    (new / queued / translating / done / failed); translate Selected, a Range, All, or
    Remaining. Double-click a chapter to read it.
  - **Reader** — in-app rendering with a Translated / Original / Side-by-side toggle.
  - **Metadata** — edit title, author(s), description, tags, language, series, publisher;
    replace the cover; per-field **Translate** button.
  - **Glossary** — view/edit the per-book characters, places, terms, and notes databases.
- **Simultaneous translation** — multiple books translate at once under a single global
  concurrency cap; each book uses one worker when context mode is on.
- **Activity** — live status of every running/queued chapter across all books, with a
  **Stop** (per book) and **Stop all** control.
- **Debug** — a live, color-coded log stream per worker (chunking, context filtering,
  extracted entities, errors).
- **Context management** — character/place/term/notes databases keep names and
  terminology consistent; optional relevance filtering trims what's sent per chunk.
- **Per-book overrides** — any book can override global defaults (model, temperature,
  context mode, etc.) from its **Book settings** dialog.
- **Export** — rebuilds the EPUB with translated chapters, your edited metadata and cover,
  and translated table-of-contents titles.

## Installation

### Prerequisites
- Python 3.9+
- A system installation of **Pandoc** (used via pypandoc for HTML/Markdown conversion).
- An API key from [OpenRouter](https://openrouter.ai/) or a custom LLM endpoint.

### Setup (with `uv`)
```bash
uv sync
# or, with pip:
pip install -e .
```

Configure secrets and settings:
```bash
cp .env.example .env                                       # add your API keys
cp translator_config.json.example translator_config.json  # optional; tune defaults
```

`.env` holds API keys (e.g. `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`,
`CUSTOM_ENDPOINT_URL`, `CUSTOM_ENDPOINT_KEY`). You can also set provider/model and keys
in-app from the **Settings** screen.

## Usage

```bash
python main.py
```

1. **Import** an EPUB (Library → Import EPUB).
2. **Open** a book; in **Chapters**, choose **Translate ▾** → Selected / Range… / All /
   Remaining.
3. Watch progress live in the chapter list, the **Activity** screen, and the **Debug**
   log. Start more books to translate them in parallel.
4. **Read** translations in the **Reader** tab; refine **Metadata** and **Glossary**.
5. **Export EPUB** from the book header when you're done.

Configure the model, provider, API keys, tuning, concurrency cap, and context filtering
under **Settings** (⚙). Override any of these for a single book via **Book settings**.

## Library layout

The managed library lives at `~/.epub-translator/library/`:
```
library/
├── library.db                  # SQLite catalog: books, chapters, status, overrides
└── {book_id}/
    ├── original.epub           # imported copy of the source
    ├── cover.*                 # extracted/replaced cover
    ├── xhtml/{n}.xhtml         # translated chapters
    └── context/                # characters/places/terms/notes/toc JSON
```

## Architecture

- **`src/translator/library/`** — the multi-book layer:
  - `book_manager.py` (import/list/delete; owns the catalog) · `database.py` (SQLite,
    thread-safe) · `models.py` (Book/Chapter/BookMetadata) · `paths.py` ·
    `settings.py` (global defaults + per-book overrides) ·
    `job_scheduler.py` (global concurrency cap) ·
    `translation_runner.py` / `translation_controller.py` (Qt threads → engine) ·
    `app_controller.py` (top-level orchestration).
- **`src/translator/epub/`** — `epub_importer.py` (metadata/cover/chapters),
  `book_loader.py` (chapters + TOC map), `epub_exporter.py` (rebuild with metadata +
  translated TOC), `toc_titles.py`.
- **`src/translator/core/`** — the translation engine: `translation_worker.py`
  (chunking, LLM calls with provider failover, response parsing, context extraction),
  `translation_service.py` (per-book worker setup), `context_manager.py`,
  `context_filter.py`, `prompts.py`, `metadata_translator.py`, `providers.py`.
- **`src/translator/ui/`** — `app_shell.py` (nav rail + content), `library_view.py`,
  `book_view.py`, `chapters_view.py`, `reader_view.py`, `metadata_editor.py`,
  `glossary_view.py`, `activity_view.py`, `debug_view.py`, `settings_view.py`,
  `overrides_dialog.py`, `theme.py`.

## Testing

The headless layers are unit-tested:
```bash
uv pip install "pytest>=8.0"     # the project venv has no pip; use uv
python -m pytest tests/library -q
```
The UI is verified by running the app.

## Configuration files

- **`.env`** — API keys and endpoints (git-ignored).
- **`translator_config.json`** — runtime settings (git-ignored; created from the example).
- **`prompts_config.json`** — the LLM system prompt and instruction templates
  (git-tracked, rarely edited).

## License

MIT — see [LICENSE](LICENSE).

*Developed by BEETLEBONSAI PRIVATE LIMITED*
