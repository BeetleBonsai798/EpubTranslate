import itertools
import json

from ebooklib import epub

from src.translator.epub.toc_titles import read_toc_titles
from src.translator.library.app_controller import AppController, safe_filename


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


def test_safe_filename():
    assert safe_filename('a/b:c*?"<>|d') == "a_b_c______d"
    assert safe_filename("  trailing. ") == "trailing"
    assert safe_filename("") == "book"
    assert safe_filename(None) == "book"


def _prepare_book(tmp_path):
    counter = itertools.count()
    ctrl = AppController(
        library_root=str(tmp_path / "lib"),
        config={"endpoint_type": "openrouter", "api_key": "K", "model": "m"},
    )
    ctrl.book_manager._id_factory = lambda: f"b{next(counter)}"
    book = ctrl.import_book(build_epub(tmp_path / "src.epub"))
    xhtml_dir = ctrl.book_manager.paths.xhtml_dir(book.id)
    xhtml_dir.mkdir(parents=True, exist_ok=True)
    (xhtml_dir / "1.xhtml").write_text(
        "<html><body><p>EN</p></body></html>", encoding="utf-8")
    book.metadata.title = "My Book"
    ctrl.book_manager.update_metadata(book.id, book.metadata)
    return ctrl, book


def test_export_to_subfolder(tmp_path):
    ctrl, book = _prepare_book(tmp_path)
    dest = tmp_path / "out"
    out = ctrl.export_book_to_folder(book.id, str(dest), subfolder=True)
    # Subfolder uses the original epub filename stem, not the metadata title.
    assert out == str(dest / "src_translated" / "My Book.epub")
    assert (dest / "src_translated" / "My Book.epub").exists()
    # Subfolder contains the epub + xhtml and context copies.
    names = sorted(p.name for p in (dest / "src_translated").iterdir())
    assert "My Book.epub" in names
    assert "xhtml" in names
    assert (dest / "src_translated" / "xhtml" / "1.xhtml").exists()
    ctrl.close()


def test_export_flat(tmp_path):
    ctrl, book = _prepare_book(tmp_path)
    dest = tmp_path / "flat"
    out = ctrl.export_book_to_folder(book.id, str(dest), subfolder=False)
    assert out == str(dest / "My Book.epub")
    assert (dest / "My Book.epub").exists()
    ctrl.close()


def test_delete_chapter_translations(tmp_path):
    ctrl, book = _prepare_book(tmp_path)
    xhtml_dir = ctrl.book_manager.paths.xhtml_dir(book.id)
    (xhtml_dir / "2.xhtml").write_text("<p>two</p>", encoding="utf-8")
    ctrl.book_manager.set_chapter_status(book.id, 1, "done", "")

    # Delete only chapter 1's translation.
    ctrl.delete_chapter_translations(book.id, [1])

    assert not (xhtml_dir / "1.xhtml").exists()
    assert (xhtml_dir / "2.xhtml").exists()  # other chapters untouched
    reloaded = ctrl.get_book(book.id)
    assert reloaded.chapters[0].status == "new"
    ctrl.close()


def test_clear_translation(tmp_path):
    ctrl, book = _prepare_book(tmp_path)
    xhtml_dir = ctrl.book_manager.paths.xhtml_dir(book.id)
    ctx_dir = ctrl.book_manager.paths.context_dir(book.id)
    ctx_dir.mkdir(parents=True, exist_ok=True)
    (ctx_dir / f"{book.id}_characters.json").write_text("[]", encoding="utf-8")
    ctrl.book_manager.set_chapter_status(book.id, 1, "done", "")
    assert xhtml_dir.exists()

    ctrl.clear_translation(book.id)

    # Translated files + context are gone; chapters reset; original + metadata kept.
    assert not xhtml_dir.exists()
    assert not ctx_dir.exists()
    assert ctrl.book_manager.paths.original_epub(book.id).exists()
    reloaded = ctrl.get_book(book.id)
    assert reloaded.metadata.title == "My Book"
    assert all(c.status == "new" for c in reloaded.chapters)
    ctrl.close()
