"""Library grid: import EPUBs and browse them as cover cards."""

import logging
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressDialog,
    QPushButton, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from ..library.book_manager import DuplicateBookError
from ..library.chapter_select import all_chapter_numbers, remaining_chapter_numbers
from .theme import current_palette

logger = logging.getLogger(__name__)

PROGRESS_ROLE = Qt.UserRole + 1


class _CardDelegate(QStyledItemDelegate):
    """Paints the default cover card, then a thin progress bar beneath it."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        progress = index.data(PROGRESS_ROLE)
        if progress is None:
            return
        p = current_palette()
        rect = option.rect
        margin, bar_h = 14, 6
        bar = QRect(rect.left() + margin, rect.bottom() - bar_h - 10,
                    rect.width() - 2 * margin, bar_h)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p["progress_track"]))
        painter.drawRoundedRect(bar, 3, 3)
        if progress > 0:
            w = max(1, int(bar.width() * min(progress, 1.0)))
            fill = QRect(bar.left(), bar.top(), w, bar.height())
            color = p["progress_done"] if progress >= 1.0 else p["accent"]
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(fill, 3, 3)
        painter.restore()


class LibraryView(QWidget):
    open_book = Signal(str)

    def __init__(self, controller, translator=None):
        super().__init__()
        self.controller = controller
        self.translator = translator
        self._item_by_book = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        header = QHBoxLayout()
        title = QLabel("Library")
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search title or author...")
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self.refresh)
        header.addWidget(self.search)
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(["Recently added", "Title", "Progress"])
        self.sort_combo.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.sort_combo)
        translate_btn = QPushButton("Translate ▾")
        translate_btn.setMenu(self._build_translate_menu())
        translate_btn.setEnabled(self.translator is not None)
        header.addWidget(translate_btn)
        export_btn = QPushButton("Export ▾")
        export_btn.setMenu(self._build_export_menu())
        header.addWidget(export_btn)
        import_btn = QPushButton("Import EPUB")
        import_btn.clicked.connect(self._on_import)
        header.addWidget(import_btn)
        root.addLayout(header)

        self.empty_label = QLabel("No books yet — import an EPUB to get started.")
        self.empty_label.setObjectName("Muted")
        self.empty_label.setAlignment(Qt.AlignCenter)
        root.addWidget(self.empty_label)

        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setIconSize(QSize(140, 200))
        self.grid.setGridSize(QSize(180, 280))
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setWrapping(True)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setSpacing(16)
        self.grid.setWordWrap(True)
        self.grid.setSelectionMode(QListWidget.ExtendedSelection)
        self.grid.setItemDelegate(_CardDelegate(self.grid))
        self.grid.itemDoubleClicked.connect(self._on_open)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._show_menu)
        root.addWidget(self.grid, 1)

        self.refresh()

    def _build_translate_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction("Remaining (selected books)",
                       lambda: self._bulk_translate("remaining"))
        menu.addAction("All chapters (selected books)",
                       lambda: self._bulk_translate("all"))
        return menu

    def _build_export_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction("Export EPUBs to folder...",
                       lambda: self._bulk_export(subfolder=False))
        menu.addAction("Export to per-book subfolders...",
                       lambda: self._bulk_export(subfolder=True))
        return menu

    def _bulk_export(self, subfolder: bool) -> None:
        items = self.grid.selectedItems()
        if not items:
            QMessageBox.information(
                self, "No selection",
                "Select one or more books to export "
                "(Ctrl/Shift-click to select several).")
            return
        dest = QFileDialog.getExistingDirectory(self, "Choose export folder")
        if not dest:
            return

        progress = QProgressDialog("Exporting EPUBs...", "Cancel", 0, len(items), self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        saved, failures = [], []
        for i, item in enumerate(items):
            if progress.wasCanceled():
                break
            book_id = item.data(Qt.UserRole)
            book = self.controller.get_book(book_id)
            title = (book.metadata.title if book else book_id) or book_id
            progress.setLabelText(f"Exporting “{title}”...")
            progress.setValue(i)
            QApplication.processEvents()
            try:
                out = self.controller.export_book_to_folder(
                    book_id, dest, subfolder=subfolder)
                saved.append(out)
            except Exception as e:
                logger.error("Export failed for %s: %s", book_id, e, exc_info=True)
                failures.append((title, str(e)))
        progress.setValue(len(items))

        if failures:
            lines = "\n".join(f"• {t}: {err}" for t, err in failures)
            QMessageBox.warning(
                self, "Export finished with errors",
                f"Exported {len(saved)} of {len(items)} book(s).\n\n"
                f"Failed:\n{lines}")
        elif saved:
            QMessageBox.information(
                self, "Exported",
                f"Exported {len(saved)} book(s) to:\n{dest}")

    def _bulk_translate(self, mode: str) -> None:
        if self.translator is None:
            return
        items = self.grid.selectedItems()
        if not items:
            QMessageBox.information(
                self, "No selection",
                "Select one or more books in the library first "
                "(Ctrl/Shift-click to select several).")
            return
        started = 0
        for item in items:
            book_id = item.data(Qt.UserRole)
            book = self.controller.get_book(book_id)
            if book is None:
                continue
            nums = (all_chapter_numbers(book) if mode == "all"
                    else remaining_chapter_numbers(book))
            if not nums:
                continue
            self.translator.start_translation(book_id, nums)
            started += 1
        if started == 0:
            QMessageBox.information(
                self, "Nothing to translate",
                "The selected book(s) have no chapters left to translate.")

    def _show_menu(self, pos) -> None:
        item = self.grid.itemAt(pos)
        if item is None:
            return
        selected = self.grid.selectedItems()
        menu = QMenu(self)
        if self.translator is not None and len(selected) > 1:
            menu.addAction(f"Translate remaining ({len(selected)} books)",
                           lambda: self._bulk_translate("remaining"))
            menu.addAction(f"Translate all ({len(selected)} books)",
                           lambda: self._bulk_translate("all"))
            menu.addSeparator()
        open_act = menu.addAction("Open")
        folder_act = menu.addAction("Open folder")
        menu.addSeparator()
        clear_act = menu.addAction("Clear translation data")
        delete_act = menu.addAction("Delete")
        chosen = menu.exec(self.grid.viewport().mapToGlobal(pos))
        book_id = item.data(Qt.UserRole)
        if chosen == open_act:
            self.open_book.emit(book_id)
        elif chosen == folder_act:
            folder = self.controller.book_manager.paths.book_dir(book_id)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        elif chosen == clear_act:
            self._clear_translation(book_id, item.text())
        elif chosen == delete_act:
            self._delete(book_id, item.text())

    def _clear_translation(self, book_id, title) -> None:
        confirm = QMessageBox.question(
            self, "Clear translation",
            f"Delete all translated files and context for “{title}”?\n\n"
            "The book and its metadata are kept; every chapter resets to "
            "untranslated. This cannot be undone.",
        )
        if confirm != QMessageBox.Yes:
            return
        try:
            if self.translator is not None:
                self.translator.clear_translation(book_id)
            else:
                self.controller.clear_translation(book_id)
        except Exception as e:
            logger.error("Clear translation failed for %s: %s", book_id, e, exc_info=True)
            QMessageBox.critical(self, "Clear failed", str(e))
            return
        self.update_book_progress(book_id)

    def _delete(self, book_id, title) -> None:
        confirm = QMessageBox.question(
            self, "Delete book",
            f"Delete “{title}” and all its translations? This cannot be undone.",
        )
        if confirm != QMessageBox.Yes:
            return
        try:
            if self.translator is not None:
                self.translator.delete_book(book_id)
            else:
                self.controller.delete_book(book_id)
        except Exception as e:
            logger.error("Delete failed for %s: %s", book_id, e, exc_info=True)
            QMessageBox.critical(self, "Delete failed", str(e))
            return
        self.refresh()

    def _placeholder_icon(self) -> QIcon:
        p = current_palette()
        pm = QPixmap(140, 200)
        pm.fill(QColor(p["border"]))
        painter = QPainter(pm)
        painter.setPen(QColor(p["muted"]))
        painter.setFont(painter.font())
        painter.drawText(pm.rect(), Qt.AlignCenter, "No\ncover")
        painter.end()
        return QIcon(pm)

    def _progress(self, book) -> float:
        total = len(book.chapters)
        if not total:
            return 0.0
        return sum(1 for c in book.chapters if c.is_done) / total

    def _visible_books(self):
        books = self.controller.list_books()
        query = self.search.text().strip().lower() if hasattr(self, "search") else ""
        if query:
            def matches(b):
                hay = (b.metadata.title + " " + " ".join(b.metadata.authors)).lower()
                return query in hay
            books = [b for b in books if matches(b)]
        mode = self.sort_combo.currentText() if hasattr(self, "sort_combo") else "Recently added"
        if mode == "Title":
            books.sort(key=lambda b: (b.metadata.title or "").lower())
        elif mode == "Progress":
            books.sort(key=self._progress, reverse=True)
        else:
            books = list(reversed(books))
        return books

    def _apply_card(self, item: QListWidgetItem, book) -> None:
        total = len(book.chapters)
        done = sum(1 for c in book.chapters if c.is_done)
        title = book.metadata.title or "(untitled)"
        item.setText(f"{title}\n{done}/{total}" if total else title)
        author = ", ".join(book.metadata.authors) or "Unknown"
        item.setToolTip(f"{title}\n{author}\n{done}/{total} done")
        item.setData(PROGRESS_ROLE, (done / total) if total else 0.0)

    def refresh(self) -> None:
        self.grid.clear()
        self._item_by_book = {}
        books = self._visible_books()
        has_books = bool(books)
        self.empty_label.setVisible(not has_books)
        self.grid.setVisible(has_books)
        for book in books:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, book.id)
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            cover = self.controller.cover_path(book)
            if cover:
                pm = QPixmap(cover)
                if not pm.isNull():
                    item.setIcon(QIcon(pm.scaled(
                        140, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
                else:
                    item.setIcon(self._placeholder_icon())
            else:
                item.setIcon(self._placeholder_icon())
            self._apply_card(item, book)
            self.grid.addItem(item)
            self._item_by_book[book.id] = item

    def update_book_progress(self, book_id) -> None:
        item = self._item_by_book.get(book_id)
        if item is None:
            return
        book = self.controller.get_book(book_id)
        if book is None:
            return
        self._apply_card(item, book)
        self.grid.viewport().update()

    def _on_open(self, item: QListWidgetItem) -> None:
        self.open_book.emit(item.data(Qt.UserRole))

    def _on_import(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import EPUBs", "", "EPUB (*.epub)")
        if not paths:
            return
        failures, skipped = [], []
        for path in paths:
            try:
                self.controller.import_book(path)
            except DuplicateBookError as e:
                skipped.append(Path(path).name)
            except Exception as e:
                logger.error("Import failed for %s: %s", path, e, exc_info=True)
                failures.append((path, str(e)))
        self.refresh()
        parts = []
        if skipped:
            parts.append(f"Already in library (skipped):\n"
                         + "\n".join(f"• {n}" for n in skipped))
        if failures:
            parts.append(f"Failed:\n"
                         + "\n".join(f"• {Path(p).name}: {err}" for p, err in failures))
        if parts:
            QMessageBox.information(
                self, "Import results", "\n\n".join(parts))
