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
    build_epub(paths.original_epub(book_id))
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
