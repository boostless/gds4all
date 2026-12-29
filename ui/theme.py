"""Colors and the stylesheet. Status colors always come with a word next to them."""
import os

from PySide6 import QtSvg  # noqa: F401 - the arrows are SVGs, this gets the plugin into installed builds
from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QColor, QIcon, QPalette

from utils import BASE_DIR

ASSETS = os.path.join(BASE_DIR, 'ui', 'assets')
SURFACE = '#ffffff'
PAGE = '#f3f4f6'
INK = '#191919'
INK_SECONDARY = '#5c6370'
GRID = '#e7e7e7'
AXIS = '#c2c2c2'
SERIES = '#257de0'
ACCENT = '#1b64be'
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
        (roles.HighlightedText, SURFACE), (roles.Accent, '#1b64be'), (roles.Link, '#1b64be'), (roles.LinkVisited, '#1b64be'), (roles.Light, SURFACE), (roles.Midlight, '#eef0f3'),
        (roles.Mid, '#b8bec7'), (roles.Dark, '#9aa0a9'), (roles.Shadow, '#7b828d'),
    ):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    QLocale.setDefault(QLocale.c())  # 5.0 everywhere, like in the values and files
    app.setWindowIcon(QIcon(os.path.join(ASSETS, 'icon.ico')))
    app.setStyleSheet(STYLESHEET.replace('ASSETS', ASSETS.replace(os.sep, '/')))


STYLESHEET = '''
* { font-family: "Segoe UI", "Noto Sans", sans-serif; font-size: 9pt; color: #191919; }
QMainWindow, QDialog, QMessageBox { background: #f3f4f6; }
QToolBar { background: #ffffff; border: 0; border-bottom: 1px solid #d5d8dd; padding: 6px 8px; spacing: 6px; }
QStatusBar { background: #ffffff; border-top: 1px solid #d5d8dd; }
QDockWidget::title { background: #f3f4f6; padding: 8px 10px 4px; }
QTabWidget::pane { border: 0; border-top: 1px solid #d5d8dd; background: #ffffff; }
QTabBar QToolButton { padding: 0; border: 0; background: #f3f4f6; }
QTabBar::tab { padding: 8px 10px; border: 0; background: transparent; color: #5c6370; }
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
QLineEdit, QComboBox, QDoubleSpinBox { background: #ffffff; border: 1px solid #c3c8d0; border-radius: 3px; padding: 4px 6px; min-height: 17px; }
QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled { color: #7b828d; background: #f3f4f6; border-color: #dcdfe4; }
QDoubleSpinBox:focus { border-color: #1b64be; }
QComboBox QLineEdit { border: 0; padding: 0; min-height: 0; }
QComboBox::drop-down { border: 0; width: 22px; }
QComboBox::down-arrow { image: url(ASSETS/down.svg); width: 12px; height: 12px; }
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { border: 0; width: 18px; background: transparent; subcontrol-origin: border; }
QDoubleSpinBox::up-button { subcontrol-position: top right; margin-top: 2px; }
QDoubleSpinBox::down-button { subcontrol-position: bottom right; margin-bottom: 2px; }
QDoubleSpinBox::up-arrow { image: url(ASSETS/up.svg); width: 10px; height: 10px; }
QDoubleSpinBox::down-arrow { image: url(ASSETS/down.svg); width: 10px; height: 10px; }
QCheckBox { spacing: 7px; }
QCheckBox::indicator, QTableView::indicator { width: 14px; height: 14px; border: 1px solid #9aa0a9; border-radius: 3px; background: #ffffff; }
QCheckBox::indicator:hover, QTableView::indicator:hover { border-color: #1b64be; }
QCheckBox::indicator:checked, QTableView::indicator:checked { background: #1b64be; border-color: #1b64be; image: url(ASSETS/check.svg); }
QCheckBox::indicator:disabled { background: #f3f4f6; border-color: #dcdfe4; }
QComboBox QAbstractItemView { background: #ffffff; border: 1px solid #c3c8d0; selection-background-color: #dbe8f8; selection-color: #191919; outline: 0; }
QComboBox QAbstractItemView::item { min-height: 24px; padding: 0 6px; }
QToolTip { background: #ffffff; color: #191919; border: 1px solid #c3c8d0; padding: 4px 6px; }
QTableView, QTreeView, QListView, QPlainTextEdit { background: #ffffff; border: 1px solid #d5d8dd; alternate-background-color: #fafbfc;
  selection-background-color: #dbe8f8; selection-color: #191919; gridline-color: #eceef1; }
QTableView, QTreeView { outline: 0; }
QTableView::item { padding: 0 7px; }
QTreeView::item { min-height: 24px; }
QTreeView::item:selected, QTableView::item:selected { background: #dbe8f8; color: #191919; }
QHeaderView::section { background: #f3f4f6; border: 0; border-right: 1px solid #e2e5e9; border-bottom: 1px solid #d5d8dd; padding: 5px 8px; color: #5c6370; }
QPlainTextEdit#log { font-family: Consolas, "DejaVu Sans Mono", monospace; }
QLabel#heading { font-size: 12pt; font-weight: 600; }
QFrame#activity { background: #eef4fc; border: 0; border-bottom: 1px solid #c5d8f0; }
QLabel#jobtitle { font-weight: 600; }
QLabel#jobcount { color: #5c6370; }
QProgressBar { background: #d5e2f3; border: 0; border-radius: 3px; }
QProgressBar::chunk { background: #1b64be; border-radius: 3px; }
QLabel#secondary { color: #5c6370; }
QLabel#error { background: #fbefee; border: 1px solid #d49a96; border-radius: 3px; padding: 8px 10px; }
QLabel#warning { background: #fff6e0; border: 1px solid #ecd39a; border-radius: 3px; padding: 8px 10px; }
QLabel#simulation { background: #fbb315; color: #0b0b0b; font-weight: 600; padding: 4px 10px; border-radius: 3px; }
QSplitter::handle { background: transparent; }
QMainWindow::separator { width: 1px; background: #d5d8dd; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 0; }
QScrollBar::handle { background: #c3c8d0; border-radius: 4px; margin: 2px; min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: #9aa0a9; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QStatusBar::item { border: 0; }
QStatusBar QLabel { padding: 2px 8px; color: #5c6370; }
'''
