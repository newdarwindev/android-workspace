"""Shared visual language for the Android Workspace desktop dashboard."""

from PySide6.QtGui import QColor, QFont


COLORS = {
    "canvas": "#0b1017",
    "surface": "#111923",
    "surface_raised": "#17222e",
    "surface_soft": "#1b2937",
    "line": "#263747",
    "text": "#edf5fb",
    "muted": "#93a8b8",
    "dim": "#6f8393",
    "mint": "#83e3bd",
    "mint_dark": "#19382f",
    "blue": "#8dbdff",
    "amber": "#f0c47c",
    "red": "#ff8f89",
}


def color(name: str) -> QColor:
    return QColor(COLORS.get(name, name))


def app_stylesheet() -> str:
    c = COLORS
    return f"""
        QWidget {{ color: {c['text']}; font-family: 'Inter', 'Segoe UI', sans-serif;
                   font-size: 13px; }}
        QMainWindow, QWidget#root, QScrollArea, QScrollArea > QWidget > QWidget {{
            background: {c['canvas']}; }}
        QLabel {{ background: transparent; }}
        QFrame#topbar {{ background: {c['surface']}; border-bottom: 1px solid {c['line']}; }}
        QFrame#tile {{ background: {c['surface']}; border: 1px solid {c['line']};
                       border-radius: 14px; }}
        QFrame#tile[selected="true"] {{ border: 2px solid {c['mint']}; }}
        QFrame#tile[offline="true"] {{ border-color: #43505c; }}
        QFrame#tile[zoomed="true"] {{ border-color: {c['blue']}; }}
        QFrame#screen {{ background: #101923; border: 1px solid #304252;
                         border-radius: 10px; }}
        QFrame#pane_shell {{ background: {c['surface_raised']}; border-radius: 10px;
                             border: 1px solid {c['line']}; }}
        QFrame#toolbar {{ background: transparent; }}
        QPushButton {{ color: {c['muted']}; background: {c['surface_raised']};
                       border: 1px solid {c['line']}; border-radius: 8px;
                       padding: 7px 10px; min-height: 20px; }}
        QPushButton:hover {{ background: {c['surface_soft']}; color: {c['text']}; }}
        QPushButton:checked {{ background: {c['mint_dark']}; border-color: {c['mint']};
                               color: {c['mint']}; }}
        QPushButton:focus {{ outline: 2px solid {c['blue']}; }}
        QPushButton#primary {{ background: {c['mint']}; color: #10231d;
                               border-color: {c['mint']}; font-weight: 700; }}
        QPushButton#quiet {{ background: transparent; }}
        QComboBox {{ color: {c['text']}; background: {c['surface_raised']};
                     border: 1px solid {c['line']}; border-radius: 8px;
                     padding: 6px 26px 6px 10px; min-height: 20px; }}
        QComboBox:hover {{ background: {c['surface_soft']}; border-color: {c['blue']}; }}
        QComboBox:focus {{ border: 2px solid {c['blue']}; }}
        QComboBox::drop-down {{ border: 0; width: 23px; }}
        QComboBox QAbstractItemView {{ color: {c['text']}; background: {c['surface_raised']};
                                      selection-color: {c['text']};
                                      selection-background-color: #315277;
                                      border: 1px solid {c['line']}; outline: 0; }}
        QDialog {{ background: {c['surface']}; }}
        QLineEdit {{ color: {c['text']}; background: #0c131b; border: 1px solid {c['line']};
                     border-radius: 7px; padding: 7px 9px; selection-background-color: #315277; }}
        QLineEdit:focus {{ border-color: {c['blue']}; }}
        QMenu {{ color: {c['text']}; background: {c['surface_raised']};
                 border: 1px solid {c['line']}; padding: 5px; }}
        QMenu::item {{ padding: 7px 22px; border-radius: 5px; }}
        QMenu::item:selected {{ color: {c['text']}; background: #315277; }}
        QMenu::separator {{ height: 1px; background: {c['line']}; margin: 4px 7px; }}
        QLabel#eyebrow {{ color: {c['mint']}; font-size: 10px; font-weight: 700;
                         letter-spacing: 1px; }}
        QLabel#title {{ font-size: 22px; font-weight: 750; }}
        QLabel#device_name {{ font-size: 15px; font-weight: 700; }}
        QLabel#subtle {{ color: {c['muted']}; }}
        QLabel#tiny {{ color: {c['dim']}; font-size: 11px; }}
        QLabel#status_pill {{ color: {c['mint']}; background: {c['mint_dark']};
                              border-radius: 9px; padding: 4px 8px; font-size: 11px;
                              font-weight: 650; }}
        QLabel#status_pill[warning="true"] {{ color: {c['amber']}; background: #3b3020; }}
        QLabel#status_pill[offline="true"] {{ color: {c['muted']}; background: #25303a; }}
        QLabel#screen_caption {{ color: {c['muted']}; font-size: 11px; }}
        QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 6px 10px;
                        border-bottom: 2px solid transparent; }}
        QTabBar::tab:selected {{ color: {c['text']}; border-bottom-color: {c['mint']}; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 3px; }}
        QScrollBar::handle:vertical {{ background: #34485a; border-radius: 5px;
                                       min-height: 28px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QSplitter::handle {{ background: {c['line']}; }}
        QSplitter::handle:horizontal {{ width: 5px; }}
        QSplitter::handle:vertical {{ height: 5px; }}
        QPlainTextEdit, QTextEdit {{ background: #0c131b; color: #cbd9e5;
                                     border: 0; selection-background-color: #315277;
                                     font-family: 'Cascadia Code', 'DejaVu Sans Mono', monospace;
                                     font-size: 11px; }}
        QToolTip {{ background: {c['surface_raised']}; color: {c['text']};
                    border: 1px solid {c['line']}; padding: 5px; }}
    """


def heading_font(size: int, *, bold: bool = False) -> QFont:
    font = QFont("Inter")
    font.setPointSize(size)
    font.setBold(bold)
    return font
