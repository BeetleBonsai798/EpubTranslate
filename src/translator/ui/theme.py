"""Clean, restrained QSS theme for the library app (light + dark)."""

from PySide6.QtGui import QFont

PALETTES = {
    "light": {
        "bg": "#f5f5f4", "surface": "#ffffff", "surface_alt": "#fafaf9",
        "text": "#1c1917", "muted": "#78716c", "border": "#e7e5e4",
        "accent": "#2563eb", "accent_text": "#ffffff", "danger": "#dc2626",
    },
    "dark": {
        "bg": "#1c1917", "surface": "#292524", "surface_alt": "#231f1d",
        "text": "#fafaf9", "muted": "#a8a29e", "border": "#44403c",
        "accent": "#3b82f6", "accent_text": "#ffffff", "danger": "#ef4444",
    },
}


def build_qss(p) -> str:
    return f"""
    QWidget {{
        background: {p['bg']};
        color: {p['text']};
        font-size: 14px;
    }}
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
        font-size: 20px;
    }}
    QToolButton#NavButton:hover {{ background: {p['surface_alt']}; }}
    QToolButton#NavButton:checked {{
        background: {p['accent']};
        color: {p['accent_text']};
    }}
    QFrame#Surface, QScrollArea, QListWidget {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 10px;
    }}
    QLabel#H1 {{ font-size: 22px; font-weight: 600; }}
    QLabel#Muted {{ color: {p['muted']}; }}
    QPushButton {{
        background: {p['accent']};
        color: {p['accent_text']};
        border: none;
        border-radius: 8px;
        padding: 8px 16px;
        font-weight: 600;
    }}
    QPushButton:hover {{ opacity: 0.9; }}
    QPushButton#Ghost {{
        background: transparent;
        color: {p['text']};
        border: 1px solid {p['border']};
    }}
    QLineEdit {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 8px;
    }}
    QListWidget {{ padding: 8px; }}
    QListWidget::item {{
        color: {p['text']};
        border-radius: 8px;
        padding: 6px;
    }}
    QListWidget::item:selected {{
        background: {p['surface_alt']};
        color: {p['text']};
    }}
    """


def apply_theme(app, mode: str = "light") -> None:
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(build_qss(PALETTES.get(mode, PALETTES["light"])))
