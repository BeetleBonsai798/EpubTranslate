from src.translator.library.models import (
    Book,
    BookMetadata,
    Chapter,
    CHAPTER_STATUSES,
)


def test_chapter_defaults():
    ch = Chapter(number=1)
    assert ch.number == 1
    assert ch.title == ""
    assert ch.status == "new"
    assert ch.is_done is False


def test_chapter_is_done():
    assert Chapter(number=2, status="done").is_done is True


def test_chapter_statuses_constant():
    assert CHAPTER_STATUSES == ("new", "queued", "translating", "done", "failed")


def test_book_metadata_independent_list_defaults():
    a = BookMetadata()
    b = BookMetadata()
    a.authors.append("X")
    assert b.authors == []  # default_factory, not shared mutable default


def test_book_holds_metadata_and_chapters():
    book = Book(id="abc", metadata=BookMetadata(title="t"))
    book.chapters.append(Chapter(number=1, title="Prologue"))
    assert book.id == "abc"
    assert book.metadata.title == "t"
    assert book.chapters[0].title == "Prologue"
