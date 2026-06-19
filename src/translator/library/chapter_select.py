"""Pure helpers to turn a translate request into a list of chapter numbers."""

from typing import List

from .models import Book


def all_chapter_numbers(book: Book) -> List[int]:
    return [c.number for c in book.chapters]


def remaining_chapter_numbers(book: Book) -> List[int]:
    return [c.number for c in book.chapters if c.status != "done"]


def parse_range_spec(text: str, max_number: int) -> List[int]:
    numbers = set()
    parsed_any = False
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            start_s, end_s = token.split("-", 1)
            start, end = int(start_s), int(end_s)
            for n in range(start, end + 1):
                numbers.add(n)
            parsed_any = True
        else:
            numbers.add(int(token))
            parsed_any = True
    if not parsed_any:
        raise ValueError(f"No chapters parsed from {text!r}")
    return sorted(n for n in numbers if 1 <= n <= max_number)
