import itertools

from ebooklib import epub

from src.translator.library.app_controller import (
    AppController,
    build_endpoint_config,
    resolve_model,
    resolve_providers_list,
)


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-1")
    book.set_title("テスト")
    book.set_language("ja")
    c1 = epub.EpubHtml(title="P", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文</p></body></html>"
    book.add_item(c1)
    book.set_cover("cover.jpg", b"\xff\xd8\xff\xe0JPG")
    book.toc = (epub.Link("ch1.xhtml", "P", "ch1"),)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1]
    epub.write_epub(str(path), book)
    return str(path)


def test_build_endpoint_config_openrouter():
    cfg = {"endpoint_type": "openrouter", "api_key": "K", "model": "m"}
    ec = build_endpoint_config(cfg)
    assert ec["endpoint_type"] == "openrouter"
    assert ec["api_key"] == "K"
    assert ec["base_url"] == "https://openrouter.ai/api/v1"


def test_build_endpoint_config_custom_url():
    cfg = {"endpoint_type": "deepseek", "deepseek_api_key": "D",
           "deepseek_endpoint_url": "https://x/v1", "deepseek_model": "dm"}
    ec = build_endpoint_config(cfg)
    assert ec["api_key"] == "D"
    assert ec["base_url"] == "https://x/v1"


def test_resolve_model_and_providers():
    cfg = {"endpoint_type": "openrouter", "model": "m1",
           "selected_providers": ["p/a", "p/b"]}
    assert resolve_model(cfg) == "m1"
    assert resolve_providers_list(cfg) == ["p/a", "p/b"]
    # deepseek uses its own model key, empty providers
    cfg2 = {"endpoint_type": "deepseek", "deepseek_model": "dm"}
    assert resolve_model(cfg2) == "dm"
    assert resolve_providers_list(cfg2) == []


def test_controller_import_and_list(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    counter = itertools.count()
    ctrl = AppController(
        library_root=str(tmp_path / "lib"),
        config={"endpoint_type": "openrouter", "api_key": "K", "model": "m"},
    )
    ctrl.book_manager._id_factory = lambda: f"b{next(counter)}"
    book = ctrl.import_book(src)
    assert book.metadata.title == "テスト"
    assert len(ctrl.list_books()) == 1
    cover = ctrl.cover_path(book)
    assert cover is not None and cover.endswith(".jpg")
    ctrl.close()
