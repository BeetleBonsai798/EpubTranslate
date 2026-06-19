from pathlib import Path

from src.translator.library.paths import LibraryPaths, default_library_root


def test_paths_derives_all_locations(tmp_path):
    paths = LibraryPaths(str(tmp_path / "lib"))
    assert paths.root == tmp_path / "lib"
    assert paths.db_path == tmp_path / "lib" / "library.db"
    assert paths.book_dir("abc") == tmp_path / "lib" / "abc"
    assert paths.original_epub("abc") == tmp_path / "lib" / "abc" / "original.epub"
    assert paths.xhtml_dir("abc") == tmp_path / "lib" / "abc" / "xhtml"
    assert paths.context_dir("abc") == tmp_path / "lib" / "abc" / "context"


def test_ensure_book_dir_creates_directory(tmp_path):
    paths = LibraryPaths(str(tmp_path / "lib"))
    created = paths.ensure_book_dir("abc")
    assert created.is_dir()
    assert created == tmp_path / "lib" / "abc"


def test_default_library_root_under_home():
    root = default_library_root()
    assert root.endswith(str(Path(".epub-translator") / "library"))
