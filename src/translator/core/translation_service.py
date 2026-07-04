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
            "previous_toc_count": r.get("previous_toc_count", 10),
            "log_requests": r.get("log_requests", False),
            "loosen_restrictions": r.get("loosen_restrictions", True),
            "repair_attribute_blocks": r.get("repair_attribute_blocks", True),
            "reject_structural_mismatch": r.get("reject_structural_mismatch", True),
            "reasoning_config": {
                "enabled": r.get("reasoning_enabled", False),
                "effort": r.get("reasoning_effort", "medium"),
                "max_tokens": r.get("reasoning_max_tokens", 0),
                "exclude": r.get("reasoning_exclude", False),
            },
            "embedding_config": {
                "enabled": r.get("context_filter_enabled", False),
                "filter_characters": r.get("context_filter_characters", False),
                "filter_places": r.get("context_filter_places", True),
                "filter_terms": r.get("context_filter_terms", True),
            },
        }
