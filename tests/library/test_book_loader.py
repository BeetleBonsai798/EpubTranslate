from ebooklib import epub

from src.translator.epub.book_loader import BookSource, load_book_source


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
    book.toc = (epub.Link("ch1.xhtml", "プロローグ", "ch1"),
                epub.Link("ch2.xhtml", "第一章", "ch2"))
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]
    epub.write_epub(str(path), book)
    return str(path)


def test_load_book_source(tmp_path):
    p = build_epub(tmp_path / "t.epub")
    src = load_book_source(p)
    assert isinstance(src, BookSource)
    # chapter HTML strings present and decoded
    assert any("本文1" in h for h in src.chapters_html)
    # toc_map keyed by chapter number, with original+href
    all_titles = [e["original"] for entries in src.toc_map.values() for e in entries]
    assert "プロローグ" in all_titles
    assert "第一章" in all_titles
    for entries in src.toc_map.values():
        for e in entries:
            assert "original" in e and "href" in e
