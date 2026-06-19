import ebooklib
from ebooklib import epub

from src.translator.epub.epub_importer import (
    ImportedEpub,
    import_epub,
    read_chapters,
    read_metadata,
)


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-123")
    book.set_title("テスト本")
    book.set_language("ja")
    book.add_author("山田太郎")
    book.add_metadata("DC", "description", "説明文")
    book.add_metadata("DC", "subject", "fantasy")
    book.add_metadata("DC", "subject", "isekai")
    book.add_metadata("DC", "publisher", "出版社")

    c1 = epub.EpubHtml(title="Prologue", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    c2 = epub.EpubHtml(title="Chapter One", file_name="ch2.xhtml", lang="ja")
    c2.content = "<html><body><p>本文2</p></body></html>"
    book.add_item(c1)
    book.add_item(c2)

    cover_data = b"\xff\xd8\xff\xe0FAKEJPEG"
    book.set_cover("cover.jpg", cover_data)

    book.toc = (
        epub.Link("ch1.xhtml", "Prologue", "ch1"),
        epub.Link("ch2.xhtml", "Chapter One", "ch2"),
    )
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]

    epub.write_epub(str(path), book)
    return str(path)


def test_read_metadata(tmp_path):
    p = build_epub(tmp_path / "t.epub")
    book = epub.read_epub(p)
    md = read_metadata(book)
    assert md.title == "テスト本"
    assert md.authors == ["山田太郎"]
    assert md.description == "説明文"
    assert "fantasy" in md.tags and "isekai" in md.tags
    assert md.language == "ja"
    assert md.publisher == "出版社"


def test_read_chapters_numbered_with_titles(tmp_path):
    p = build_epub(tmp_path / "t.epub")
    book = epub.read_epub(p)
    chapters = read_chapters(book)
    # ch1.xhtml and ch2.xhtml are the EpubHtml content docs (nav is EpubNav, excluded)
    numbers = [c.number for c in chapters]
    assert numbers == list(range(1, len(chapters) + 1))
    titles = {c.spine_href: c.title for c in chapters}
    assert titles.get("ch1.xhtml") == "Prologue"
    assert titles.get("ch2.xhtml") == "Chapter One"
    assert all(c.status == "new" for c in chapters)


def test_import_epub_returns_everything(tmp_path):
    p = build_epub(tmp_path / "t.epub")
    result = import_epub(p)
    assert isinstance(result, ImportedEpub)
    assert result.metadata.title == "テスト本"
    assert len(result.chapters) >= 2
    assert result.cover is not None
    filename, data = result.cover
    assert filename.endswith(".jpg")
    assert data.startswith(b"\xff\xd8")
