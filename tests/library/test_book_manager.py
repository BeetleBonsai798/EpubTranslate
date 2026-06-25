import itertools

import ebooklib
import pytest
from ebooklib import epub

from src.translator.library.book_manager import BookManager, DuplicateBookError


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-123")
    book.set_title("テスト本")
    book.set_language("ja")
    book.add_author("山田太郎")
    book.add_metadata("DC", "description", "説明文")
    book.add_metadata("DC", "subject", "fantasy")
    c1 = epub.EpubHtml(title="Prologue", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    c2 = epub.EpubHtml(title="Chapter One", file_name="ch2.xhtml", lang="ja")
    c2.content = "<html><body><p>本文2</p></body></html>"
    book.add_item(c1)
    book.add_item(c2)
    book.set_cover("cover.jpg", b"\xff\xd8\xff\xe0FAKEJPEG")
    book.toc = (epub.Link("ch1.xhtml", "Prologue", "ch1"),
                epub.Link("ch2.xhtml", "Chapter One", "ch2"))
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]
    epub.write_epub(str(path), book)
    return str(path)


def make_manager(tmp_path):
    counter = itertools.count()
    return BookManager(
        library_root=str(tmp_path / "lib"),
        id_factory=lambda: f"book{next(counter)}",
    )


def test_import_book_persists_and_copies_files(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    book = mgr.import_book(src)

    assert book.id == "book0"
    assert book.metadata.title == "テスト本"
    assert book.source_filename == "src"
    assert len(book.chapters) >= 2

    # Original EPUB copied into the managed folder.
    assert mgr.paths.original_epub("book0").is_file()
    # Cover written into the book folder.
    assert book.cover_filename
    assert (mgr.paths.book_dir("book0") / book.cover_filename).is_file()

    # Reloading from DB returns the same book.
    again = mgr.get_book("book0")
    assert again.metadata.title == "テスト本"
    mgr.close()


def test_duplicate_import_raises(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    mgr.import_book(src)
    with pytest.raises(DuplicateBookError) as exc_info:
        mgr.import_book(src)
    assert exc_info.value.book.id == "book0"
    assert len(mgr.list_books()) == 1
    mgr.close()


def test_duplicate_import_backfills_source_filename(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    book = mgr.import_book(src)
    # Simulate a pre-migration book with no source_filename.
    mgr._db.update_source_filename(book.id, "")
    with pytest.raises(DuplicateBookError) as exc_info:
        mgr.import_book(src)
    assert exc_info.value.book.source_filename == "src"
    reloaded = mgr.get_book(book.id)
    assert reloaded.source_filename == "src"
    mgr.close()


def test_delete_book_removes_folder(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    book = mgr.import_book(src)
    folder = mgr.paths.book_dir(book.id)
    assert folder.is_dir()
    mgr.delete_book(book.id)
    assert not folder.exists()
    assert mgr.get_book(book.id) is None
    mgr.close()


def test_import_book_survives_reopen(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    mgr = make_manager(tmp_path)
    mgr.import_book(src)
    mgr.close()
    # Reopen against the same root; data persists in SQLite.
    mgr2 = BookManager(library_root=str(tmp_path / "lib"), id_factory=lambda: "x")
    assert len(mgr2.list_books()) == 1
    mgr2.close()
