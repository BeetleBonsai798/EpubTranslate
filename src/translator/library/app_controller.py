"""Non-Qt application controller: owns the library and global config."""

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config.config_manager import ConfigManager
from ..epub.book_loader import BookSource, load_book_source
from ..epub.epub_exporter import EpubExporter
from ..epub.toc_titles import read_toc_titles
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


def safe_filename(name: str) -> str:
    """Sanitise a book title for use as a file/folder name."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (name or "").strip())
    name = name.rstrip(". ")
    return name or "book"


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
        self._sources = {}

    def import_book(self, epub_path: str) -> Book:
        return self.book_manager.import_book(epub_path)

    def list_books(self) -> List[Book]:
        return self.book_manager.list_books()

    def get_book(self, book_id: str) -> Optional[Book]:
        return self.book_manager.get_book(book_id)

    def delete_book(self, book_id: str) -> None:
        self._sources.pop(book_id, None)
        self.book_manager.delete_book(book_id)

    def clear_translation(self, book_id: str) -> None:
        """Delete translated files + context and reset chapters to 'new'."""
        self.book_manager.clear_translation(book_id)

    def delete_chapter_translations(self, book_id: str, numbers) -> None:
        """Delete translated XHTML for specific chapters; reset them to 'new'."""
        self.book_manager.delete_chapter_translations(book_id, numbers)

    def import_translation_data(self, book_id: str, source_folder: str) -> int:
        """Import xhtml/ and context/ from an exported subfolder."""
        return self.book_manager.import_translation_data(book_id, source_folder)

    def update_settings_overrides(self, book_id: str, overrides: Dict[str, Any]) -> None:
        self.book_manager.update_settings_overrides(book_id, overrides)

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

    def book_source(self, book_id: str) -> BookSource:
        if book_id not in self._sources:
            self._sources[book_id] = load_book_source(
                str(self.book_manager.paths.original_epub(book_id))
            )
        return self._sources[book_id]

    def translated_xhtml(self, book_id: str, number: int) -> Optional[str]:
        path = self.book_manager.paths.xhtml_dir(book_id) / f"{number}.xhtml"
        if path.exists():
            return path.read_text(encoding="utf-8")
        return None

    def set_cover(self, book_id: str, src_image_path: str) -> str:
        return self.book_manager.set_cover(book_id, src_image_path)

    def save_config(self, new_config: Dict[str, Any]) -> None:
        self.config = new_config
        if self._config_manager is not None:
            self._config_manager.save_config(new_config)

    def export_book(self, book_id: str, output_path: str) -> None:
        book = self.get_book(book_id)
        paths = self.book_manager.paths
        exporter = EpubExporter(str(paths.original_epub(book_id)))
        exporter.apply_translated_xhtml(str(paths.xhtml_dir(book_id)))
        exporter.apply_metadata(book.metadata)
        cover = self.cover_path(book)
        if cover:
            exporter.apply_cover(cover)
        toc_titles = read_toc_titles(str(paths.context_dir(book_id) / f"{book_id}_toc.json"))
        if toc_titles:
            exporter.apply_toc_titles(toc_titles)
        exporter.write(output_path)

    def export_book_to_folder(self, book_id: str, dest_folder: str,
                              subfolder: bool = True) -> str:
        """Build the translated EPUB and save it under ``dest_folder``.

        When ``subfolder`` is True the EPUB lands in
        ``{dest_folder}/{source_filename}_translated/`` alongside copies of the
        translated xhtml and context directories.
        Otherwise it is written flat as ``{dest_folder}/{title}.epub``.
        """
        book = self.get_book(book_id)
        name = safe_filename(book.metadata.title if book else book_id)
        base = Path(dest_folder)
        if subfolder:
            folder_name = safe_filename(book.source_filename if book and book.source_filename else name)
            base = base / f"{folder_name}_translated"
        base.mkdir(parents=True, exist_ok=True)
        out_path = base / f"{name}_translated.epub"
        self.export_book(book_id, str(out_path))
        if subfolder:
            import shutil
            for src_dir, dest_name in [
                (self.book_manager.paths.xhtml_dir(book_id), "xhtml"),
                (self.book_manager.paths.context_dir(book_id), "context"),
            ]:
                if src_dir.exists():
                    dest_dir = base / dest_name
                    if dest_dir.exists():
                        shutil.rmtree(str(dest_dir))
                    shutil.copytree(str(src_dir), str(dest_dir))
        return str(out_path)

    def close(self) -> None:
        self.book_manager.close()
