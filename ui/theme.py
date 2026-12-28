"""Colors and the stylesheet. Status colors always come with a word next to them."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

SURFACE = '#ffffff'
PAGE = '#f3f4f6'
INK = '#191919'
INK_SECONDARY = '#5c6370'
GRID = '#e7e7e7'
AXIS = '#c2c2c2'
SERIES = '#257de0'
GOOD, WARNING, CRITICAL = '#006c10', '#8a5a00', '#b3261e'

def apply(app) -> None:
    """A light theme whatever the system uses, so that status colors keep their contrast"""
    app.setStyle('Fusion')
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, color in (
        (roles.Window, PAGE), (roles.Base, SURFACE), (roles.AlternateBase, '#fafbfc'), (roles.Button, '#e6e9ed'),
        (roles.Text, INK), (roles.WindowText, INK), (roles.ButtonText, INK), (roles.ToolTipBase, SURFACE),
        (roles.ToolTipText, INK), (roles.PlaceholderText, '#7b828d'), (roles.Highlight, '#1b64be'),
        (roles.HighlightedText, SURFACE), (roles.Accent, '#1b64be'), (roles.Light, SURFACE), (roles.Midlight, '#eef0f3'),
        (roles.Mid, '#b8bec7'), (roles.Dark, '#9aa0a9'), (roles.Shadow, '#7b828d'),
    ):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)


STYLESHEET = '''
* { font-family: "Segoe UI", "Noto Sans", sans-serif; font-size: 9pt; color: #191919; }
QMainWindow, QDialog, QMessageBox { background: #f3f4f6; }
QToolBar { background: #ffffff; border: 0; border-bottom: 1px solid #d5d8dd; padding: 6px 8px; spacing: 6px; }
QStatusBar { background: #ffffff; border-top: 1px solid #d5d8dd; }
QDockWidget::title { background: #f3f4f6; padding: 8px 10px 4px; }
QTabWidget::pane { border: 0; border-top: 1px solid #d5d8dd; background: #ffffff; }
QTabBar::tab { padding: 8px 14px; border: 0; background: transparent; color: #5c6370; }
QTabBar::tab:selected { color: #191919; border-bottom: 2px solid #1b64be; }
QTabBar::tab:hover { color: #191919; }
QPushButton, QToolButton { background: #ffffff; border: 1px solid #c3c8d0; border-radius: 3px; padding: 5px 12px; }
QPushButton:hover, QToolButton:hover { background: #f0f4fa; border-color: #8fa6c4; }
QPushButton:pressed { background: #dfe8f5; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border-color: #1b64be; }
QPushButton:disabled { color: #9aa0a9; background: #f3f4f6; border-color: #dcdfe4; }
QPushButton#primary { background: #1b64be; border-color: #1b64be; color: #ffffff; }
QPushButton#primary:hover { background: #1757ac; }
QPushButton#primary:disabled { background: #b9c7da; border-color: #b9c7da; }
QPushButton#danger { color: #b3261e; border-color: #d49a96; }
QPushButton#danger:hover { background: #fbefee; }
QPushButton#danger:disabled { color: #9aa0a9; border-color: #dcdfe4; }
QLineEdit, QComboBox, QDoubleSpinBox { background: #ffffff; border: 1px solid #c3c8d0; border-radius: 3px; padding: 4px 6px; }
QComboBox QAbstractItemView { background: #ffffff; selection-background-color: #dbe8f8; selection-color: #191919; }
QTableView, QTreeView, QListView, QPlainTextEdit { background: #ffffff; border: 1px solid #d5d8dd; alternate-background-color: #fafbfc;
  selection-background-color: #dbe8f8; selection-color: #191919; gridline-color: #eceef1; }
QHeaderView::section { background: #f3f4f6; border: 0; border-right: 1px solid #e2e5e9; border-bottom: 1px solid #d5d8dd; padding: 5px 8px; color: #5c6370; }
QPlainTextEdit#log { font-family: Consolas, "DejaVu Sans Mono", monospace; }
QLabel#heading { font-size: 12pt; font-weight: 600; }
QLabel#secondary { color: #5c6370; }
QLabel#warning { background: #fff6e0; border: 1px solid #ecd39a; border-radius: 3px; padding: 8px 10px; }
QLabel#simulation { background: #fbb315; color: #0b0b0b; font-weight: 600; padding: 4px 10px; border-radius: 3px; }
QSplitter::handle { background: #e2e5e9; }
'''
