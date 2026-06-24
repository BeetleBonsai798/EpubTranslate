from src.translator.library.database import LibraryDatabase
from src.translator.library.models import Book, BookMetadata, Chapter


def make_book(book_id="abc"):
    book = Book(
        id=book_id,
        metadata=BookMetadata(
            title="Genius Gene",
            authors=["Author A"],
            description="desc",
            tags=["fantasy", "isekai"],
            language="ja",
            series="S",
            publisher="P",
        ),
        source_language="ja",
        import_timestamp="2026-06-19T00:00:00",
        cover_filename="cover.jpg",
    )
    book.chapters = [
        Chapter(number=1, title="Prologue", spine_href="ch1.xhtml"),
        Chapter(number=2, title="One", spine_href="ch2.xhtml", status="done"),
    ]
    return book


def test_insert_and_get_roundtrip(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    got = db.get_book("abc")
    assert got is not None
    assert got.metadata.title == "Genius Gene"
    assert got.metadata.authors == ["Author A"]
    assert got.metadata.tags == ["fantasy", "isekai"]
    assert got.cover_filename == "cover.jpg"
    assert len(got.chapters) == 2
    assert got.chapters[0].title == "Prologue"
    assert got.chapters[1].status == "done"
    db.close()


def test_get_missing_returns_none(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    assert db.get_book("nope") is None
    db.close()


def test_list_books(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book("a"))
    db.insert_book(make_book("b"))
    books = db.list_books()
    assert {b.id for b in books} == {"a", "b"}
    db.close()


def test_set_chapter_status(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    db.set_chapter_status("abc", 1, "failed", "boom")
    got = db.get_book("abc")
    assert got.chapters[0].status == "failed"
    assert got.chapters[0].last_error == "boom"
    db.close()


def test_update_metadata_and_overrides(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    db.update_metadata("abc", BookMetadata(title="New", authors=["Z"]))
    db.update_settings_overrides("abc", {"context_mode": True})
    got = db.get_book("abc")
    assert got.metadata.title == "New"
    assert got.metadata.authors == ["Z"]
    assert got.settings_overrides == {"context_mode": True}
    db.close()


def test_delete_book_cascades_chapters(tmp_path):
    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    db.delete_book("abc")
    assert db.get_book("abc") is None
    db.close()


def test_cross_thread_access(tmp_path):
    import threading

    db = LibraryDatabase(str(tmp_path / "library.db"))
    db.insert_book(make_book())
    errors = []

    def worker():
        try:
            db.set_chapter_status("abc", 1, "done", "")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    assert not errors, errors
    assert db.get_book("abc").chapters[0].status == "done"
    db.close()
