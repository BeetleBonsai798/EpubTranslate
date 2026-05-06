# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

EpubTranslateProd is a PySide6 desktop application that translates EPUB books using LLM APIs (OpenRouter or custom OpenAI-compatible endpoints). It converts EPUB chapters to Markdown, chunks them by token count, sends them to an LLM for translation, and reassembles the translated content back into an EPUB.

## Setup & Installation

```bash
pip install -r requirements.txt
# or
pip install -e .
```

Requires Python >= 3.9 and a system installation of Pandoc (used via pypandoc for HTML/Markdown conversion).

Configuration: copy `.env.example` to `.env` and `translator_config.json.example` to `translator_config.json`.

Entry point: `python main.py` (also installable as `epub-translate` console script).

## Architecture

**Threading model**: `TranslationWorker` instances are `QObject`s moved to `QThread`s. Multiple concurrent workers pull from a shared `queue.Queue`. All UI updates happen via Qt signals back to the main thread. Concurrency must be 1 when context mode is enabled.

**Translation pipeline per chapter**:
1. SVG preprocessing (BeautifulSoup) → HTML to Markdown (pypandoc) → token-based chunking (tiktoken, `cl100k_base`)
2. Each chunk: build LLM messages (XML-tagged system prompt with role/style/formatting/rules/schema/few-shot example, then a single user message with `<glossary>` + `<text_to_translate>` + `<task>`) → call OpenAI-compatible API with provider retry logic → parse JSON response
3. Extract `translation`, `characters`, `places`, `terms`, `notes`, `toc_entries` from response → update `ContextManager` (alias-aware merge + dedupe pass)
4. Reassemble chunks → Markdown to XHTML (pypandoc) → write to `{output}/xhtml/{n}.xhtml`

**Final build**: `EpubRebuilder` loads the original EPUB, injects translated XHTMLs, and `TocTranslationWorker` translates the table of contents in batches.

**Context schema** (concept-oriented, all forms of one concept under one entry):
- Characters: `{primary: {translated, gender, aliases:[{original,translated}], speech_style}}`
- Places:     `{primary: {translated, aliases:[{original,translated}]}}`
- Terms:      `{primary: {translated, category, aliases:[{original,translated}]}}`
- Notes:      `{key: {category, rule}}` where category is `style | convention | narrative` (broad rendering rules only — never entity-specific).

The update path merges incoming entries by primary OR any alias overlap; renames swap the primary key and demote the old name to an alias. A dedupe pass after each batch catches weak-model failures where the same concept was emitted as two top-level entries (matches by exact name overlap, or CJK substring + shared translated word + non-conflicting gender).

## Key Modules

- `src/translator/core/translation_worker.py` — Core translation engine. Handles chunking, LLM API calls with provider failover, JSON response parsing, and context extraction.
- `src/translator/core/context_manager.py` — Persists characters/places/terms/notes as JSON databases in `{output}/context/`. Generates context prompts injected into LLM messages.
- `src/translator/core/context_filter.py` — Relevance-based filtering of context entries for the current chunk. Handles CJK-specific matching (hiragana/katakana normalization).
- `src/translator/core/prompts.py` — Loads prompt templates from `prompts_config.json` at import time.
- `src/translator/ui/main_window.py` — Entire GUI (~1940 lines). Left panel: settings. Right panel: tabbed output (per-worker logs, chapter overview, context databases, raw JSON).
- `src/translator/core/epub_rebuilder.py` — Constructs final translated EPUB using ebooklib.
- `src/translator/config/config_manager.py` — Reads/writes `translator_config.json` and `.env`. Separates secrets from settings.
- `src/translator/api/openrouter_fetcher.py` — Background QThread fetching available models/providers from OpenRouter API.

## Configuration Files

- `.env` — API keys (`OPENROUTER_API_KEY`, `CUSTOM_ENDPOINT_URL`, `CUSTOM_ENDPOINT_KEY`). Git-ignored.
- `translator_config.json` — All runtime settings (model, tokens, temperature, providers, window geometry). Git-ignored.
- `prompts_config.json` — LLM system prompt and instruction templates. Git-tracked and rarely edited.

## Output Structure

Translations are written to `{epub_name}_translated/` at the project root:
- `xhtml/{n}.xhtml` — Translated chapter files
- `context/{characters,places,terms,notes,toc}.json` — Persistent context databases (filenames are NOT prefixed with the EPUB name; the per-EPUB folder already disambiguates)
- `last_session.json` — Resume support

## Notes

- No test suite exists.
- The LLM is instructed to return strict JSON containing the translation and extracted context entities. `_build_system_prompt`, `_build_user_message`, and `_build_json_schema` in `translation_worker.py` dynamically assemble the system message (XML-structured) and the per-chunk user message.
- `prompts_config.json` is decomposed into XML blocks (role / style / formatting / per-field rules / task / few-shot example). It's git-tracked and rarely needs editing.