import itertools
import json

from ebooklib import epub

from src.translator.epub.toc_titles import read_toc_titles
from src.translator.library.app_controller import AppController


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-1")
    book.set_title("原題")
    book.set_language("ja")
    c1 = epub.EpubHtml(title="P", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    book.add_item(c1)
    book.toc = (epub.Link("ch1.xhtml", "プロローグ", "ch1"),)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1]
    epub.write_epub(str(path), book)
    return str(path)


def test_read_toc_titles(tmp_path):
    p = tmp_path / "toc.json"
    p.write_text(json.dumps({"1": [{"original": "プロローグ", "translated": "Prologue"}]}),
                 encoding="utf-8")
    assert read_toc_titles(str(p)) == {1: "Prologue"}
    assert read_toc_titles(str(tmp_path / "missing.json")) == {}


def test_export_book_roundtrip(tmp_path):
    counter = itertools.count()
    ctrl = AppController(
        library_root=str(tmp_path / "lib"),
        config={"endpoint_type": "openrouter", "api_key": "K", "model": "m"},
    )
    ctrl.book_manager._id_factory = lambda: f"b{next(counter)}"
    book = ctrl.import_book(build_epub(tmp_path / "src.epub"))

    # Simulate a finished translation: write xhtml + toc translation.
    xhtml_dir = ctrl.book_manager.paths.xhtml_dir(book.id)
    xhtml_dir.mkdir(parents=True, exist_ok=True)
    (xhtml_dir / "1.xhtml").write_text(
        "<html><body><p>Chapter 1 EN</p></body></html>", encoding="utf-8")
    ctx_dir = ctrl.book_manager.paths.context_dir(book.id)
    ctx_dir.mkdir(parents=True, exist_ok=True)
    (ctx_dir / f"{book.id}_toc.json").write_text(
        json.dumps({"1": [{"original": "プロローグ", "translated": "Prologue"}]}),
        encoding="utf-8")

    # Edit metadata then export.
    book.metadata.title = "Translated Title"
    book.metadata.language = "en"
    ctrl.book_manager.update_metadata(book.id, book.metadata)

    out = tmp_path / "out.epub"
    ctrl.export_book(book.id, str(out))

    rebuilt = epub.read_epub(str(out))
    assert rebuilt.get_metadata("DC", "title")[0][0] == "Translated Title"
    htmls = [i for i in rebuilt.get_items() if isinstance(i, epub.EpubHtml)]
    joined = " ".join(i.get_content().decode("utf-8") for i in htmls)
    assert "Chapter 1 EN" in joined
    ctrl.close()
