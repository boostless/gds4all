"""Bits shared by the pages"""
import csv

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)


class SortItem(QTableWidgetItem):
    """Sorts numbers as numbers"""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        try:
            return float(self.text()) < float(other.text())
        except ValueError:
            return self.text().lower() < other.text().lower()


def make_table(headers: list[str], stretch: int | None = None, multi: bool = False) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(26)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection if multi
                           else QAbstractItemView.SelectionMode.SingleSelection)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    if stretch is not None:
        table.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    return table


def fill_table(table: QTableWidget, rows: list[list], data: list | None = None) -> None:
    """:param data: object kept with each row, see row_data()"""
    table.setSortingEnabled(False)
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            item = SortItem(str(text))
            item.setToolTip(str(text))
            table.setItem(r, c, item)
        if data is not None:
            table.item(r, 0).setData(Qt.ItemDataRole.UserRole, data[r])
    table.setSortingEnabled(True)


def fill_plain(table: QTableWidget, rows: list[list]) -> None:
    """Like fill_table, but the rows stay in this order"""
    table.setSortingEnabled(False)
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            item = QTableWidgetItem(str(text))
            item.setToolTip(str(text))
            table.setItem(r, c, item)


def row_data(table: QTableWidget):
    row = table.currentRow()
    return table.item(row, 0).data(Qt.ItemDataRole.UserRole) if row >= 0 and table.item(row, 0) else None


def filter_box(table: QTableWidget, placeholder: str) -> QLineEdit:
    box = QLineEdit()
    box.setPlaceholderText(placeholder)
    box.setClearButtonEnabled(True)
    box.setMaximumWidth(260)

    def apply(text: str) -> None:
        for row in range(table.rowCount()):
            cells = (table.item(row, c) for c in range(table.columnCount()))
            table.setRowHidden(row, not any(text.lower() in x.text().lower() for x in cells if x))
    box.textChanged.connect(apply)
    return box


def button(text: str, action, kind: str = '') -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(kind)
    widget.clicked.connect(lambda: action())
    return widget


def label(text: str = '', kind: str = '') -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(kind)
    widget.setWordWrap(kind in ('warning', 'secondary'))
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def row(*widgets) -> QHBoxLayout:
    """None is a stretch"""
    layout = QHBoxLayout()
    layout.setSpacing(8)
    for widget in widgets:
        layout.addStretch(1) if widget is None else layout.addWidget(widget)
    return layout


class Page(QWidget):
    """A tab. `controls` are only enabled while a module is connected"""

    def __init__(self, engine) -> None:
        super().__init__()
        self.engine = engine
        self.definition = None      # shown
        self.online = False
        self.controls: list[QWidget] = []
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 12, 14, 14)
        self.body.setSpacing(10)

    def show_definition(self, definition) -> None:
        self.definition = definition

    def set_online(self, online: bool) -> None:
        self.online = online
        for widget in self.controls:
            widget.setEnabled(online)

    def failed(self, message: str) -> None:
        QMessageBox.warning(self, 'gds4all', message)

    def confirm(self, title: str, text: str, action: str) -> bool:
        box = QMessageBox(QMessageBox.Icon.Warning, title, text, parent=self)
        accept = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is accept

    def save_path(self, name: str, kinds: str) -> str:
        return QFileDialog.getSaveFileName(self, 'Save', name, kinds)[0]

    def export_table(self, table: QTableWidget, name: str) -> None:
        path = self.save_path(name, 'CSV (*.csv)')
        if not path:
            return
        columns = range(table.columnCount())
        try:
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                writer.writerow([table.horizontalHeaderItem(c).text() for c in columns])
                for r in range(table.rowCount()):
                    writer.writerow([table.item(r, c).text() if table.item(r, c) else '' for c in columns])
        except OSError as e:
            self.failed('Saving failed: {}'.format(e))
