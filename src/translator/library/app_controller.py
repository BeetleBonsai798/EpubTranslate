"""Non-Qt application controller: owns the library and global config."""

import logging
from typing import Any, Dict, List, Optional

from ..config.config_manager import ConfigManager
from ..providers import PROVIDERS
from .book_manager import BookManager
from .models import Book

logger = logging.getLogger(__name__)


def build_endpoint_config(config: Dict[str, Any]) -> Dict[str, str]:
    endpoint_type = config.get("endpoint_type", "openrouter")
    provider = PROVIDERS[endpoint_type]
    api_key = config.get(provider.api_key_config_key, "")
    if provider.url_config_key:
        base_url = config.get(provider.url_config_key) or provider.default_base_url
    else:
        base_url = provider.default_base_url
    return {"endpoint_type": endpoint_type, "base_url": base_url, "api_key": api_key}


def resolve_model(config: Dict[str, Any]) -> str:
    provider = PROVIDERS[config.get("endpoint_type", "openrouter")]
    return config.get(provider.model_config_key, "")


def resolve_providers_list(config: Dict[str, Any]) -> List[str]:
    endpoint_type = config.get("endpoint_type", "openrouter")
    provider = PROVIDERS[endpoint_type]
    if provider.can_fetch_providers:
        return list(config.get("selected_providers") or provider.get_provider_list([]))
    return []


class AppController:
    """Wires the library + config for the UI layer."""

    def __init__(self, library_root: Optional[str] = None,
                 config: Optional[Dict[str, Any]] = None, config_manager=None):
        if config is None:
            self._config_manager = config_manager or ConfigManager()
            self.config = self._config_manager.load_config()
        else:
            self._config_manager = config_manager
            self.config = config
        self.book_manager = BookManager(library_root)

    def import_book(self, epub_path: str) -> Book:
        return self.book_manager.import_book(epub_path)

    def list_books(self) -> List[Book]:
        return self.book_manager.list_books()

    def get_book(self, book_id: str) -> Optional[Book]:
        return self.book_manager.get_book(book_id)

    def delete_book(self, book_id: str) -> None:
        self.book_manager.delete_book(book_id)

    def cover_path(self, book: Book) -> Optional[str]:
        if not book.cover_filename:
            return None
        path = self.book_manager.paths.book_dir(book.id) / book.cover_filename
        return str(path) if path.exists() else None

    def endpoint_config(self) -> Dict[str, str]:
        return build_endpoint_config(self.config)

    def model(self) -> str:
        return resolve_model(self.config)

    def providers_list(self) -> List[str]:
        return resolve_providers_list(self.config)

    def close(self) -> None:
        self.book_manager.close()
