import pytest

from src.translator.library.chapter_select import (
    all_chapter_numbers,
    parse_range_spec,
    remaining_chapter_numbers,
)
from src.translator.library.models import Book, BookMetadata, Chapter


def make_book():
    b = Book(id="x", metadata=BookMetadata())
    b.chapters = [
        Chapter(number=1, status="done"),
        Chapter(number=2, status="new"),
        Chapter(number=3, status="failed"),
    ]
    return b


def test_all_and_remaining():
    b = make_book()
    assert all_chapter_numbers(b) == [1, 2, 3]
    assert remaining_chapter_numbers(b) == [2, 3]


def test_parse_range_simple():
    assert parse_range_spec("1-5", 10) == [1, 2, 3, 4, 5]


def test_parse_csv_mixed():
    assert parse_range_spec("1,3,5-7", 10) == [1, 3, 5, 6, 7]


def test_parse_dedups_sorts_and_clamps():
    assert parse_range_spec("5,3,3,1-2", 4) == [1, 2, 3]  # 5 out of range dropped


def test_parse_invalid_raises():
    with pytest.raises(ValueError):
        parse_range_spec("abc", 10)
