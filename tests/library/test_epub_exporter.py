import ebooklib
from ebooklib import epub

from src.translator.epub.epub_exporter import EpubExporter
from src.translator.library.models import BookMetadata


def build_epub(path):
    book = epub.EpubBook()
    book.set_identifier("id-123")
    book.set_title("テスト本")
    book.set_language("ja")
    book.add_author("山田太郎")
    c1 = epub.EpubHtml(title="Prologue", file_name="ch1.xhtml", lang="ja")
    c1.content = "<html><body><p>本文1</p></body></html>"
    c2 = epub.EpubHtml(title="Chapter One", file_name="ch2.xhtml", lang="ja")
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


def test_apply_translated_xhtml(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    xhtml_dir = tmp_path / "xhtml"
    xhtml_dir.mkdir()
    (xhtml_dir / "1.xhtml").write_text("<html><body><p>Chapter 1 EN</p></body></html>", encoding="utf-8")

    exporter = EpubExporter(src)
    mapping = exporter.apply_translated_xhtml(str(xhtml_dir))
    assert any("Chapter 1 EN" in v for v in mapping.values())

    out = tmp_path / "out.epub"
    exporter.write(str(out))
    rebuilt = epub.read_epub(str(out))
    htmls = [i for i in rebuilt.get_items() if isinstance(i, epub.EpubHtml)]
    joined = " ".join(i.get_content().decode("utf-8") for i in htmls)
    assert "Chapter 1 EN" in joined


def test_apply_metadata_and_toc_titles(tmp_path):
    src = build_epub(tmp_path / "src.epub")
    exporter = EpubExporter(src)
    exporter.apply_metadata(BookMetadata(
        title="Test Book", authors=["Taro Yamada"], description="A desc",
        tags=["fantasy"], language="en", publisher="Pub",
    ))
    exporter.apply_toc_titles({1: "Prologue", 2: "Chapter One"})

    out = tmp_path / "out.epub"
    exporter.write(str(out))
    rebuilt = epub.read_epub(str(out))
    assert rebuilt.get_metadata("DC", "title")[0][0] == "Test Book"
    assert rebuilt.get_metadata("DC", "language")[0][0] == "en"

    titles = []

    def collect(item):
        if isinstance(item, epub.Link):
            titles.append(item.title)
        elif isinstance(item, tuple):
            sec, kids = item
            if isinstance(sec, epub.Link):
                titles.append(sec.title)
            for k in kids:
                collect(k)

    for t in rebuilt.toc:
        collect(t)
    assert "Prologue" in titles
    assert "Chapter One" in titles
