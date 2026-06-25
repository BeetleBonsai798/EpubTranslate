"""Clean, restrained QSS theme for the library app (light + dark)."""

from pathlib import Path

from PySide6.QtGui import QFont

_CHECK_SVG = (Path(__file__).parent / "assets" / "check.svg").as_posix()

PALETTES = {
    "light": {
        "bg": "#f5f5f4", "surface": "#ffffff", "surface_alt": "#fafaf9",
        "text": "#1c1917", "muted": "#78716c", "border": "#e7e5e4",
        "accent": "#2563eb", "accent_hover": "#1d4ed8",
        "accent_text": "#ffffff", "danger": "#dc2626", "danger_hover": "#b91c1c",
        "progress_track": "#e7e5e4", "progress_done": "#16a34a",
        "scrollbar": "#d6d3d1", "scrollbar_hover": "#a8a29e",
    },
    "dark": {
        "bg": "#1c1917", "surface": "#292524", "surface_alt": "#231f1d",
        "text": "#fafaf9", "muted": "#a8a29e", "border": "#44403c",
        "accent": "#3b82f6", "accent_hover": "#2563eb",
        "accent_text": "#ffffff", "danger": "#ef4444", "danger_hover": "#dc2626",
        "progress_track": "#44403c", "progress_done": "#22c55e",
        "scrollbar": "#57534e", "scrollbar_hover": "#78716c",
    },
}

_CURRENT_PALETTE = PALETTES["light"]


def current_palette() -> dict:
    return _CURRENT_PALETTE


def build_qss(p) -> str:
    return f"""
    /* ── Base ─────────────────────────────────────────────── */
    QWidget {{
        background: {p['bg']};
        color: {p['text']};
        font-size: 10pt;
    }}
    QDialog {{
        background: {p['bg']};
    }}

    /* ── Nav rail ─────────────────────────────────────────── */
    QFrame#NavRail {{
        background: {p['surface']};
        border-right: 1px solid {p['border']};
    }}
    QToolButton#NavButton {{
        background: transparent;
        border: none;
        border-radius: 8px;
        padding: 10px;
        color: {p['muted']};
        font-size: 15pt;
    }}
    QToolButton#NavButton:hover {{ background: {p['surface_alt']}; }}
    QToolButton#NavButton:checked {{
        background: {p['accent']};
        color: {p['accent_text']};
    }}

    /* ── Surfaces ─────────────────────────────────────────── */
    QFrame#Surface, QScrollArea {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 10px;
    }}
    QScrollArea {{
        border: none;
    }}

    /* ── Typography ───────────────────────────────────────── */
    QLabel#H1 {{ font-size: 16pt; font-weight: 600; }}
    QLabel#H2 {{ font-size: 12pt; font-weight: 600; margin-top: 12px; }}
    QLabel#Muted {{ color: {p['muted']}; }}

    /* ── Buttons ──────────────────────────────────────────── */
    QPushButton {{
        background: {p['accent']};
        color: {p['accent_text']};
        border: none;
        border-radius: 8px;
        padding: 8px 16px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        background: {p['accent_hover']};
    }}
    QPushButton:pressed {{
        background: {p['accent']};
    }}
    QPushButton#Ghost {{
        background: transparent;
        color: {p['text']};
        border: 1px solid {p['border']};
    }}
    QPushButton#Ghost:hover {{
        background: {p['surface_alt']};
    }}
    QPushButton#Danger {{
        background: transparent;
        color: {p['danger']};
        border: 1px solid {p['danger']};
    }}
    QPushButton#Danger:hover {{
        background: {p['danger']};
        color: {p['accent_text']};
    }}

    /* ── Text inputs ──────────────────────────────────────── */
    QLineEdit, QPlainTextEdit {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 8px;
    }}
    QLineEdit:focus, QPlainTextEdit:focus {{
        border: 1px solid {p['accent']};
    }}

    /* ── Combo box ────────────────────────────────────────── */
    QComboBox {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 6px 12px;
        min-height: 20px;
    }}
    QComboBox:hover {{
        border-color: {p['accent']};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}
    QComboBox::down-arrow {{
        image: none;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid {p['muted']};
        margin-right: 6px;
    }}
    QComboBox QAbstractItemView {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 4px;
        selection-background-color: {p['accent']};
        selection-color: {p['accent_text']};
        padding: 4px;
    }}

    /* ── List widget ──────────────────────────────────────── */
    QListWidget {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 10px;
        padding: 8px;
    }}
    QListWidget::item {{
        color: {p['text']};
        border-radius: 8px;
        padding: 6px;
    }}
    QListWidget::item:selected {{
        background: {p['surface_alt']};
        color: {p['text']};
    }}

    /* ── Tab widget ───────────────────────────────────────── */
    QTabWidget::pane {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        top: -1px;
    }}
    QTabBar::tab {{
        background: transparent;
        color: {p['muted']};
        border: none;
        border-bottom: 2px solid transparent;
        padding: 8px 16px;
        font-weight: 600;
    }}
    QTabBar::tab:hover {{
        color: {p['text']};
    }}
    QTabBar::tab:selected {{
        color: {p['accent']};
        border-bottom: 2px solid {p['accent']};
    }}

    /* ── Table ────────────────────────────────────────────── */
    QTableWidget, QTableView {{
        background: {p['surface']};
        alternate-background-color: {p['surface_alt']};
        gridline-color: {p['border']};
        border: none;
        border-radius: 8px;
    }}
    QHeaderView::section {{
        background: {p['bg']};
        color: {p['muted']};
        border: none;
        border-bottom: 1px solid {p['border']};
        padding: 6px 8px;
        font-weight: 600;
        font-size: 9pt;
    }}

    /* ── Progress bar ─────────────────────────────────────── */
    QProgressBar {{
        background: {p['progress_track']};
        border: none;
        border-radius: 4px;
        text-align: center;
        font-size: 9pt;
        color: {p['muted']};
        max-height: 16px;
    }}
    QProgressBar::chunk {{
        background: {p['accent']};
        border-radius: 4px;
    }}

    /* ── Checkboxes / indicators ──────────────────────────── */
    QCheckBox {{ spacing: 8px; }}
    QCheckBox::indicator,
    QTableView::indicator,
    QTreeView::indicator,
    QListView::indicator {{
        width: 16px;
        height: 16px;
        border: 1px solid {p['muted']};
        border-radius: 4px;
        background: {p['surface']};
    }}
    QCheckBox::indicator:hover,
    QTableView::indicator:hover,
    QTreeView::indicator:hover,
    QListView::indicator:hover {{
        border-color: {p['accent']};
    }}
    QCheckBox::indicator:checked,
    QTableView::indicator:checked,
    QTreeView::indicator:checked,
    QListView::indicator:checked {{
        background: {p['accent']};
        border: 1px solid {p['accent']};
        image: url("{_CHECK_SVG}");
    }}

    /* ── Scroll bars ──────────────────────────────────────── */
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background: {p['scrollbar']};
        border-radius: 4px;
        min-height: 32px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p['scrollbar_hover']};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        height: 0; background: none;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 0;
    }}
    QScrollBar::handle:horizontal {{
        background: {p['scrollbar']};
        border-radius: 4px;
        min-width: 32px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {p['scrollbar_hover']};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        width: 0; background: none;
    }}

    /* ── Tooltips ──────────────────────────────────────────── */
    QToolTip {{
        background: {p['surface']};
        color: {p['text']};
        border: 1px solid {p['border']};
        border-radius: 4px;
        padding: 6px 8px;
        font-size: 9pt;
    }}

    /* ── Section separator (used in settings) ─────────────── */
    QFrame#SectionSep {{
        background: {p['border']};
        max-height: 1px;
        min-height: 1px;
        border: none;
    }}

    /* ── Dialog buttons ───────────────────────────────────── */
    QDialogButtonBox QPushButton {{
        min-width: 80px;
    }}
    """


def apply_theme(app, mode: str = "light") -> None:
    global _CURRENT_PALETTE
    _CURRENT_PALETTE = PALETTES.get(mode, PALETTES["light"])
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(build_qss(_CURRENT_PALETTE))
