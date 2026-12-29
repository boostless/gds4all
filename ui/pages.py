import csv
import html
import time
from datetime import datetime

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QSplitter, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from bcm_tests import bcm_tests
from connection import READ_SERVICES
from data_types import Reading
from frames import Framing
from dtc import decode_kwp_dtc_status, describe_dtc
from dtc_details import DtcDetail, DtcReport, has_readiness, hours
from guided_tests import GuidedTest, TestRun, guided_tests
from special_functions import EXIT_STEP, run_step
from ui import theme
from ui.plot import PlotStack
from ui.widgets import Page, SortItem, button, fill_plain, fill_table, filter_box, label, make_table, row, row_data

MAX_PLOTS = 4
#: GDS' own versions of what is on the Guided tests page
HAS_GUIDED_TEST = ('Ignition Test', 'Front Oxygen', 'Idle RPM')


def pin_warning(setup) -> str:
    """What has to be wired by hand for a module that isn't on the standard K-line pin"""
    if not setup.is_kline or setup.kline_pin == 7:
        return ''
    if setup.kline_pin is None:
        return 'The OBD pin of this module\'s K-line is not known. The adapter uses pin 7.'
    return ('This module\'s K-line is on OBD pin {0}, not 7. The OpenPort 2.0 can only do K-line on pins 7 '
            'and 15, so it needs an adapter lead from pin {0} of the car to pin 7 of the cable.').format(setup.kline_pin)


def split_systems(systems: list, other_pins: bool) -> tuple[list, list]:
    """:return: [(System, [Definition])] that can be reached, [(System, why not)] for the others"""
    jobs, skipped = [], []
    for system, definitions in systems:
        usable, reasons = [], []
        for definition in definitions:
            setup = definition.module.communication_setup
            if setup.unsupported_reason:
                reasons.append(setup.unsupported_reason)
            elif setup.is_kline and setup.kline_pin not in (7, None) and not other_pins:
                reasons.append('Skipped, K-line on OBD pin {}'.format(setup.kline_pin))
            else:
                usable.append(definition)
        if usable:
            jobs.append((system, usable))
        else:
            skipped.append((system, reasons[0] if reasons else 'No definition available'))
    return jobs, skipped


def _other_pins_box() -> QCheckBox:
    box = QCheckBox('Include other K-line pins')
    box.setToolTip('Also try modules that are not on OBD pin 7, like ABS (8) and airbag (12). They need an adapter lead')
    return box


def status_text(dtc) -> str:
    return ', '.join(decode_kwp_dtc_status(dtc.status)) if dtc.status is not None else 'Reported'


class OverviewPage(Page):
    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.title = label('Select a module', 'heading')
        self.warning = label('', 'warning')
        self.warning.hide()
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(24)
        self.values = {}
        for name in ('Definition', 'Protocol', 'Addresses', 'OBD connection', 'Definition contains'):
            self.values[name] = label('–')
            self.values[name].setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.form.addRow(label(name, 'secondary'), self.values[name])
        self.table = make_table(['Identification', 'Value'], 1, empty='Connect to read what the module says about itself')
        self.table.setColumnWidth(0, 240)
        read = button('Read identification', self.read)
        self.controls = [read]
        self.body.addWidget(self.title)
        self.body.addWidget(self.warning)
        self.body.addLayout(self.form)
        self.body.addLayout(row(read, None, button('Export CSV…', lambda: self.export_table(self.table, 'identification.csv'))))
        self.body.addWidget(self.table, 1)

    def show_definition(self, definition) -> None:
        super().show_definition(definition)
        self.table.setRowCount(0)
        if definition is None:
            return
        module, setup = definition.module, definition.module.communication_setup
        self.title.setText('{} {}'.format('ECU', definition.code))
        self.values['Definition'].setText(module.system_id or '–')
        self.values['Protocol'].setText(setup.description)
        ids = [x for x in (setup.tx_id, setup.rx_id) if x is not None]
        self.values['Addresses'].setText(
            '–' if len(ids) < 2 or setup.framing == Framing.BCM
            else 'CAN 0x{:03X} → 0x{:03X}'.format(*ids) if setup.is_can
            else 'Module {}'.format(', '.join('0x{:02X}'.format(x) for x in setup.init_addresses)) if setup.framing == Framing.ISO9141
            else 'Module 0x{:02X}, tester 0x{:02X}'.format(*ids))
        self.values['OBD connection'].setText(
            'CAN, pins 6 and 14, 500 kbit/s' if setup.is_can
            else 'K-line, pin {}, 10400 baud{}'.format(
                setup.kline_pin or 'unknown', ', pin 15 grounded' if setup.ground_pin_15 else '') if setup.is_kline else '–')
        self.values['Definition contains'].setText('{} live values, {} trouble codes, {} actuation tests, {} special functions'.format(
            len(module.current_data), len(module.dtcs), len(module.actuation_tests), len(definition.functions)))
        notes = [setup.unsupported_reason or pin_warning(setup)]
        if setup.framing == Framing.BCM:
            notes.append('The output tests of this module are locked until its variant has been confirmed on a car. Reading works.')
        warning = '\n'.join(x for x in notes if x)
        self.warning.setText(warning)
        self.warning.setVisible(bool(warning))

    def set_online(self, online: bool) -> None:
        super().set_online(online)
        if online:
            self.read()

    def read(self) -> None:
        self.engine.with_connection(
            'Reading identification', lambda c: c.read_identification(),
            lambda rows: fill_table(self.table, rows or [['–', 'The module did not report any identification']]), self.failed)


class DtcPage(Page):
    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.table = make_table(['Code', 'Description', 'Status', 'Status byte'], 1)
        self.read_at = ''
        self.table.setColumnWidth(0, 90)
        self.table.setColumnWidth(2, 170)
        self.table.itemSelectionChanged.connect(self._show_detail)
        self.summary = label('', 'secondary')
        self.known = QCheckBox('Show every code this module can report')
        self.known.toggled.connect(self.refresh)
        read, self.clear_button = button('Read codes', self.read, 'primary'), button('Clear codes…', self.clear, 'danger')
        self.controls = [read, self.clear_button]
        self.report: DtcReport | None = None

        self.detail = make_table(['Selected code', ''], 0)
        self.freeze = make_table(['Freeze frame', 'Value'], 0)
        self.readiness = make_table(['Emission monitors', 'State'], 0)
        self.detail.setToolTip('Times are hours the engine has run, not hours on the clock')
        self.freeze.setToolTip('The conditions when a trouble code was stored. The ECU does not say which code it belongs to')
        self.readiness.setToolTip('Self-tests an emissions inspection looks at. Clearing the codes makes them start over')
        for table, width in ((self.detail, 100), (self.freeze, 100), (self.readiness, 100)):
            table.setSortingEnabled(False)
            table.horizontalHeader().setSortIndicatorShown(False)
            table.setColumnWidth(1, width)
        lower = QWidget()
        layout = QHBoxLayout(lower)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for table in (self.detail, self.freeze, self.readiness):
            layout.addWidget(table)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.table)
        splitter.addWidget(lower)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([360, 260])
        splitter.setStretchFactor(0, 1)
        self.lower = lower

        self.body.addLayout(row(read, self.clear_button, None, filter_box(self.table, 'Filter codes'),
                                button('Export CSV…', lambda: self.export_table(self.table, 'trouble_codes.csv'))))
        self.body.addLayout(row(self.summary, self.known))
        self.body.addWidget(splitter, 1)

    @property
    def dtcs(self) -> list | None:
        return self.report.dtcs if self.report else None

    def show_definition(self, definition) -> None:
        super().show_definition(definition)
        self.report = None
        module = definition.module if definition else None
        # only engines have more to tell
        self.lower.setVisible(bool(module and (definition.dtc_layout or module.freeze_frame or has_readiness(module))))
        self.refresh()

    def refresh(self) -> None:
        self._show_extras()
        if self.known.isChecked() and self.definition:
            codes = self.definition.module.dtcs
            fill_table(self.table, [[x.header, describe_dtc(x) or '(no description)', '', ''] for x in codes])
            self.summary.setText('{} codes in the definition. This is not what the module reports.'.format(len(codes)))
            return
        fill_table(self.table, [
            [x.header, describe_dtc(x) or '(unknown code)', status_text(x),
             '' if x.status is None else '0x{:02X}'.format(x.status)] for x in self.dtcs or []], self.dtcs or [])
        if self.dtcs:
            self.table.selectRow(0)
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 2)
            color = theme.CRITICAL if 'Present' in item.text() else theme.WARNING
            item.setForeground(QColor(color))
        if self.dtcs is None:
            readable = self.definition is None or self.definition.module.dtc_readout is not None
            self.table.set_placeholder('Not read yet. Connect and press "Read codes".' if readable else 'This module has no trouble codes to read.')
            self.summary.setText('')
        else:
            self.table.set_placeholder('No trouble codes stored')
            count = len(self.dtcs)
            self.summary.setText('{}, read at {}'.format(
                'No trouble codes' if not count else '1 trouble code' if count == 1 else '{} trouble codes'.format(count), self.read_at))

    def _show_extras(self) -> None:
        report = self.report
        self.freeze.set_placeholder('Not read yet' if report is None else 'None stored' if not report.dtcs else 'This ECU did not report one')
        self.readiness.set_placeholder('Not read yet' if report is None else 'This ECU did not report them')
        self.detail.set_placeholder('Not read yet' if report is None else 'No trouble codes' if not report.dtcs else 'Select a code')
        fill_plain(self.freeze, [
            [node.name, (reading.text + ' ' + node.unit).strip()] for node, reading in (report.freeze_frame if report else [])])
        readiness = report.readiness if report else None
        fill_plain(self.readiness, [[name, 'Complete' if done else 'Not complete'] for name, done in readiness.monitors] if readiness else [])
        for r in range(self.readiness.rowCount()):
            item = self.readiness.item(r, 1)
            item.setForeground(QColor(theme.GOOD if item.text() == 'Complete' else theme.WARNING))
        fill_plain(self.detail, [])

    def _show_detail(self) -> None:
        dtc = row_data(self.table)
        if self.report is None or dtc is None:
            return
        detail = self.report.details.get(dtc.header) or DtcDetail()
        rows = [['Code', dtc.header]]
        for name, value in (
            ('Times counted', detail.count), ('Appeared', detail.minutes_since), ('Codes last cleared', detail.minutes_since_erased),
        ):
            if value is not None:
                rows.append([name, str(value) if name == 'Times counted' else hours(value) + ' ago'])
        fill_plain(self.detail, rows)

    def _show(self, report) -> None:
        self.report, self.read_at = report, '{:%H:%M:%S}'.format(datetime.now())
        self.known.setChecked(False)
        self.refresh()

    def read(self) -> None:
        layout = self.definition.dtc_layout
        self.engine.with_connection('Reading trouble codes', lambda c: c.read_dtc_report(layout), self._show, self.failed)

    def clear(self) -> None:
        if not self.confirm('Clear trouble codes', 'Clear the trouble codes of {}?\n\nCodes and their freeze frames cannot be '
                            'brought back. Export them first if you need them. The emission monitors start over, which matters before an '
                            'inspection. Ignition on, engine off.'.format(self.definition.code), 'Clear codes'):
            return
        layout = self.definition.dtc_layout

        def work(connection):
            connection.clear_dtcs()
            return connection.read_dtc_report(layout)
        self.engine.with_connection('Clearing trouble codes', work, self._show, self.failed)


class LivePage(Page):
    PLOT, NAME, VALUE, UNIT, LOW, HIGH = range(6)

    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.table = make_table(['Plot', 'Value', 'Current', 'Unit', 'Min', 'Max'], self.NAME, multi=True)
        self.table.placeholder = 'This module has no live values'
        for column, width in ((self.PLOT, 42), (self.VALUE, 78), (self.UNIT, 54), (self.LOW, 64), (self.HIGH, 64)):
            self.table.setColumnWidth(column, width)
        self.table.itemChanged.connect(self._item_changed)
        self.plots = PlotStack('Tick "Plot" on up to four values to chart them')
        self.nodes, self.ranges = [], {}
        self.running = False
        self.log_file = self.log_writer = None
        self.last = 0.0
        self.rate = label('Stopped', 'secondary')
        self.start_button = button('Start', self.toggle, 'primary')
        self.record_button = button('Record to CSV…', self.toggle_recording)
        self.only_selected = QCheckBox('Read selected rows only (faster)')
        self.only_selected.toggled.connect(self._apply)
        self.table.itemSelectionChanged.connect(lambda: self.only_selected.isChecked() and self._apply())
        self.controls = [self.start_button, self.record_button]
        self.body.addLayout(row(self.start_button, self.record_button, button('Reset min/max', self.reset),
                                self.only_selected, None, filter_box(self.table, 'Filter values')))
        splitter = QSplitter()
        splitter.addWidget(self.table)
        splitter.addWidget(self.plots)
        splitter.setSizes([640, 400])
        splitter.setCollapsible(0, False)  # the plots can be dragged away
        splitter.setStretchFactor(0, 1)
        self.body.addWidget(splitter, 1)
        self.body.addWidget(self.rate)
        engine.readings.connect(self.update_readings)

    def show_definition(self, definition) -> None:
        super().show_definition(definition)
        self.stop()
        nodes = definition.module.current_data if definition else []
        self.nodes = [x for x in nodes if x.request is not None and x.request.target == definition.module.communication_setup.tx_id]
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.nodes))
        for r, node in enumerate(self.nodes):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            check.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(r, self.PLOT, check)
            for column, text in ((self.NAME, node.name), (self.VALUE, '–'), (self.UNIT, node.unit), (self.LOW, ''), (self.HIGH, '')):
                item = SortItem(text)
                if column in (self.VALUE, self.LOW, self.HIGH):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, column, item)
            self.table.item(r, self.NAME).setToolTip('{}\nRequest {}, byte {}, {}'.format(
                node.name, node.request.pdu.hex(' ').upper(), node.offset, node.conversion))
        # something worth looking at right away
        wanted = ['Engine Speed', 'Engine Coolant Temperature Sensor', 'Air Flow Rate from Mass Air Flow Sensor']
        for r, node in enumerate(self.nodes):
            if node.name in wanted and node.unit not in ('mV', 'V'):
                wanted.remove(node.name)
                self.table.item(r, self.PLOT).setCheckState(Qt.CheckState.Checked)
        self.table.blockSignals(False)
        self.reset()
        self._update_plots()

    def set_online(self, online: bool) -> None:
        super().set_online(online)
        if not online:
            self.stop()

    def _checked(self) -> list:
        return [x for r, x in enumerate(self.nodes)
                if self.table.item(r, self.PLOT).checkState() == Qt.CheckState.Checked]

    def _item_changed(self, item) -> None:
        if item.column() != self.PLOT:
            return
        if len(self._checked()) > MAX_PLOTS:
            item.setCheckState(Qt.CheckState.Unchecked)
            return
        self._update_plots()

    def _update_plots(self) -> None:
        self.plots.set_nodes(self._checked())

    def _wanted(self) -> list:
        if not self.only_selected.isChecked():
            return self.nodes
        rows = {x.row() for x in self.table.selectionModel().selectedRows()}
        checked = {id(x) for x in self._checked()}
        return [x for r, x in enumerate(self.nodes) if r in rows or id(x) in checked]

    def _apply(self) -> None:
        if self.running:
            self.engine.set_live(self, self._wanted())

    def toggle(self) -> None:
        if self.running:
            self.stop()
            return
        self.running, self.last = True, 0.0
        self.plots.clear()  # no line across the time it was stopped
        self.start_button.setText('Stop')
        self.rate.setText('Waiting for data')
        self._apply()

    def stop(self) -> None:
        self.running = False
        self.engine.set_live(self, [])
        self.start_button.setText('Start')
        self.rate.setText('Stopped')
        self._stop_recording()

    def reset(self) -> None:
        self.ranges = {}
        self.plots.clear()
        for r in range(self.table.rowCount()):
            self.table.item(r, self.LOW).setText('')
            self.table.item(r, self.HIGH).setText('')

    def update_readings(self, when: float, readings: dict) -> None:
        if not self.running:
            return
        for r, node in enumerate(self.nodes):
            if id(node) not in readings:
                continue
            reading: Reading | None = readings[id(node)]
            self.table.item(r, self.VALUE).setText(reading.text if reading else 'n/a')
            if reading is None or reading.value is None or getattr(node.conversion, 'values', None) is not None:
                continue
            low, high = self.ranges.get(id(node), (reading, reading))
            low, high = min(low, reading, key=lambda x: x.value), max(high, reading, key=lambda x: x.value)
            self.ranges[id(node)] = low, high
            self.table.item(r, self.LOW).setText(low.text)
            self.table.item(r, self.HIGH).setText(high.text)
        self.plots.add(when, readings)
        if self.last:
            self.rate.setText('{:.1f} updates per second{}'.format(
                1 / max(when - self.last, 0.001), ', recording to {}'.format(self.log_file.name) if self.log_file else ''))
        self.last = when
        if self.log_writer:
            try:
                self.log_writer.writerow(
                    [datetime.fromtimestamp(when).isoformat(timespec='milliseconds')]
                    + [x.text if (x := readings.get(id(n))) else '' for n in self.nodes])
            except OSError as e:
                self._stop_recording()
                self.failed('Recording stopped: {}'.format(e))

    def toggle_recording(self) -> None:
        if self.log_file:
            self._stop_recording()
            return
        path = self.save_path('log_{}_{:%Y%m%d_%H%M%S}.csv'.format(self.definition.code, datetime.now()), 'CSV (*.csv)')
        if not path:
            return
        try:
            self.log_file = open(path, 'w', newline='', encoding='utf-8-sig')
        except OSError as e:
            self.failed('Saving failed: {}'.format(e))
            return
        self.log_writer = csv.writer(self.log_file)
        self.log_writer.writerow(['Time'] + ['{} [{}]'.format(x.name, x.unit) if x.unit else x.name for x in self.nodes])
        self.record_button.setText('Stop recording')
        if not self.running:
            self.toggle()

    def _stop_recording(self) -> None:
        file, self.log_file, self.log_writer = self.log_file, None, None
        self.record_button.setText('Record to CSV…')
        if file:
            file.close()


class GuidedPage(Page):
    """Guided tests: conditions, live values and an evaluation at the end"""

    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.tests: list[GuidedTest] = []
        self.run: TestRun | None = None
        self.choice = QComboBox()
        self.choice.setMinimumWidth(300)
        self.choice.currentIndexChanged.connect(self.select)
        self.start_button = button('Start test', self.toggle, 'primary')
        self.controls = [self.start_button]
        self.state = label('', 'secondary')
        self.text = QPlainTextEdit(readOnly=True)
        self.conditions = make_table(['Condition', 'State'], 0)
        self.values = make_table(['Measured', 'Current', 'Average'], 0, empty='Shown while the test runs')
        for table in (self.conditions, self.values):
            table.setSortingEnabled(False)
            table.horizontalHeader().setSortIndicatorShown(False)
            table.setMaximumHeight(150)
        self.conditions.setColumnWidth(1, 90)
        self.plots = PlotStack('The measurement is charted here while the test runs')
        self.save_button = button('Save result…', self.save)
        self.save_button.setEnabled(False)
        left = QWidget()
        layout = QVBoxLayout(left)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in (self.conditions, self.values, self.text):
            layout.addWidget(widget)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self.plots)
        splitter.setSizes([520, 520])
        splitter.setChildrenCollapsible(False)
        self.body.addLayout(row(self.choice, self.start_button, None, self.save_button))
        self.body.addWidget(label('These tests only measure, they switch nothing. The evaluation uses rules of thumb, not '
                                  'manufacturer limits.', 'secondary'))
        self.body.addWidget(self.state)
        self.body.addWidget(splitter, 1)
        engine.readings.connect(self.update_readings)

    def show_definition(self, definition) -> None:
        super().show_definition(definition)
        self.stop()
        self.tests = guided_tests(definition) if definition else []
        self.choice.blockSignals(True)
        self.choice.clear()
        self.choice.addItems([x.name for x in self.tests])
        self.choice.blockSignals(False)
        self.select()

    def set_online(self, online: bool) -> None:
        super().set_online(online)
        if not online:
            self.stop()
        self.start_button.setEnabled(online and bool(self.tests))
        if self.tests and self.state.text() in ('Connect to run it', 'Ready'):
            self.state.setText('Ready' if online else 'Connect to run it')

    def _test(self) -> GuidedTest | None:
        index = self.choice.currentIndex()
        return self.tests[index] if 0 <= index < len(self.tests) else None

    def select(self) -> None:
        self.stop()
        test = self._test()
        self.start_button.setEnabled(self.online and test is not None)
        self.save_button.setEnabled(False)
        self.conditions.setRowCount(0)
        self.values.setRowCount(0)
        if test is not None:
            fill_plain(self.conditions, [[x.text, '–'] for x in test.conditions])
        self.plots.set_nodes([])
        self.text.setPlainText(test.text if test else 'There are no guided tests for this module. Select an engine.')
        self.state.setText('Connect to run it' if test and not self.online else 'Ready' if test else '')

    def toggle(self) -> None:
        if self.run is not None:
            self.finish()
            return
        test = self._test()
        if test is not None:
            self.start_button.setEnabled(False)
            self.engine.with_connection('Preparing the test', test.prepare, lambda x: self._begin(test, x), self._not_started)

    def _not_started(self, message: str) -> None:
        self.start_button.setEnabled(self.online)
        self.failed(message)

    def _begin(self, test: GuidedTest, prepared) -> None:
        self.start_button.setEnabled(self.online)
        if test is not self._test() or not self.online:
            return
        self.run = TestRun(test, prepared)
        self.save_button.setEnabled(False)
        self.text.setPlainText(test.text)
        fill_plain(self.conditions, [[x.text, '–'] for x in prepared.conditions])
        fill_plain(self.values, [[x.name + (' ({})'.format(x.unit) if x.unit else ''), '–', '–'] for x in prepared.nodes])
        self.plots.set_nodes(prepared.nodes[:MAX_PLOTS])
        self.plots.clear()
        self.start_button.setText('Stop and evaluate')
        self.choice.setEnabled(False)
        self.engine.set_live(self, self.run.nodes)

    def update_readings(self, when: float, readings: dict) -> None:
        run = self.run
        if run is None or not all(id(x) in readings for x in run.nodes):
            return
        run.add(when, readings)
        self.plots.add(when, readings)
        for r, met in enumerate(run.met):
            item = self.conditions.item(r, 1)
            item.setText('No reading' if met is None else 'Met' if met else 'Not met')
            item.setForeground(QColor(theme.GOOD if met else theme.CRITICAL))
        for r, node in enumerate(run.prepared.nodes):
            reading = readings[id(node)]
            self.values.item(r, 1).setText(reading.text if reading else 'n/a')
            points = run.history.get(r)
            if points:
                self.values.item(r, 2).setText('{:.{}f}'.format(sum(x for _, x in points) / len(points), node.decimal_points))
        self.state.setText('Measuring, {:.0f} of {} s'.format(min(run.measured, run.test.seconds), run.test.seconds) if all(run.met)
                           else 'Waiting for the conditions')
        if run.done:
            self.finish()

    def finish(self) -> None:
        run = self.run
        self.stop()
        if run is not None:
            self.text.setPlainText('Result\n\n{}\n\n\nAbout this test\n\n{}'.format('\n'.join(run.findings()), run.test.text))
            self.state.setText('Finished, measured {:.0f} s'.format(run.measured))
            self.save_button.setEnabled(True)

    def stop(self) -> None:
        if self.run is not None:
            self.run = None
            self.engine.set_live(self, [])
            self.state.setText('Stopped')
        self.start_button.setText('Start test')
        self.choice.setEnabled(True)

    def save(self) -> None:
        path = self.save_path('test_{:%Y%m%d_%H%M%S}.txt'.format(datetime.now()), 'Text (*.txt)')
        if path:
            try:
                with open(path, 'w', encoding='utf-8') as f:
                    f.write('{}\n{} {:%Y-%m-%d %H:%M}\n\n{}\n'.format(
                        self.choice.currentText(), self.definition.code, datetime.now(), self.text.toPlainText()))
            except OSError as e:
                self.failed('Saving failed: {}'.format(e))


class ActuationPage(Page):
    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.table = make_table(['Output', 'Conditions', 'Duration', 'Request'], 0)
        for column, width in ((1, 210), (2, 170), (3, 150)):
            self.table.setColumnWidth(column, width)
        self.seconds = QDoubleSpinBox()
        self.seconds.setRange(0.5, 60)
        self.seconds.setValue(5)
        self.seconds.setDecimals(1)
        self.seconds.setSuffix(' s')
        self.state = label('No test running', 'secondary')
        self.start_button = button('Run test…', self.start, 'primary')
        self.stop_button = button('Stop', engine.stop_test, 'danger')
        self.stop_button.setEnabled(False)
        self.controls = [self.start_button]
        self.body.addWidget(label(
            'Tests switch real outputs on the car. Vehicle standing still, parking brake on, in neutral, hands clear of fans '
            'and belts. Every test is stopped after the time limit, when you disconnect and when you close the program.', 'warning'))
        self.body.addLayout(row(self.start_button, self.stop_button, label('Stop after'), self.seconds, None,
                                filter_box(self.table, 'Filter tests')))
        self.lock = label('', 'secondary')
        self.lock.hide()
        self.body.addWidget(self.lock)
        self.body.addWidget(self.table, 1)
        self.body.addWidget(self.state)
        engine.actuation.connect(self.changed)

    def show_definition(self, definition) -> None:
        super().show_definition(definition)
        tests = definition.module.actuation_tests if definition else []
        # without a way to switch it off again it isn't offered
        tests = [x for x in tests if x.runnable] or (bcm_tests(definition.module) if definition else [])
        self._show_lock()
        fill_table(self.table, [
            [x.name, x.start_condition or '–', x.time or 'Until stopped',
             ', '.join(n.request.pdu.hex(' ').upper() for n in x.start_requests)] for x in tests], tests)
        self.table.set_placeholder('GDS has no tests for this module, or none that can be stopped again safely')

    def _is_bcm(self) -> bool:
        return self.definition is not None and self.definition.module.communication_setup.framing == Framing.BCM

    def _show_lock(self) -> None:
        reason = ''
        if self._is_bcm():
            reason = self.engine.bcm_lock if self.online else 'Connect to find out which BCM this is'
        self.lock.setText('Locked: {}.'.format(reason))
        self.lock.setVisible(bool(reason))
        self.start_button.setEnabled(self.online and not reason)

    def set_online(self, online: bool) -> None:
        super().set_online(online)
        self._show_lock()

    def start(self) -> None:
        test = row_data(self.table)
        if test is None:
            self.failed('Select a test first.')
            return
        text = 'Run "{}" for up to {:g} s?\n\nRequired: {}'.format(
            test.name, self.seconds.value(), test.start_condition or 'not stated in the definition')
        if self._is_bcm():
            text += ('\n\nThis forces an output of the body control module. If the connection breaks, it may stay that way until '
                     'the BCM loses power. Stand still, keep hands clear of the wipers, and keep a key outside the car.')
        if self.confirm('Run actuation test', text, 'Run test'):
            self.engine.start_test(test, self.seconds.value(), self.failed)

    def changed(self, test, reason: str) -> None:
        self.stop_button.setEnabled(test is not None)
        self.state.setText('Running: {}{}'.format(test.name, ', ' + reason if reason else '') if test else 'Test ended: {}'.format(reason))
        if test is None and reason.startswith('STOP WAS NOT'):
            self.failed(reason)


class FunctionsPage(Page):
    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.table = make_table(['Function', 'Availability'], 1)
        self.table.setColumnWidth(0, 280)
        self.text = QPlainTextEdit(readOnly=True)
        self.run_button = button('Start procedure', self.start, 'primary')
        self.step_buttons = row()
        self.function = self.step = None
        self.table.itemSelectionChanged.connect(self.select)
        lower = QWidget()
        layout = QVBoxLayout(lower)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.text)
        layout.addLayout(self.step_buttons)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.table)
        splitter.addWidget(lower)
        splitter.setChildrenCollapsible(False)
        self.body.addLayout(row(self.run_button, None))
        self.body.addWidget(splitter, 1)

    def show_definition(self, definition) -> None:
        super().show_definition(definition)
        functions = definition.functions if definition else []
        guided = bool(definition and guided_tests(definition))
        fill_table(self.table, [
            [x.name, 'Shown only: see the Guided tests tab' if guided and x.name.startswith(HAS_GUIDED_TEST) and x.blocked_reason
             else x.blocked_reason or 'Can be run'] for x in functions], functions)
        self.table.set_placeholder('GDS has no special functions for this module')
        self.end()

    def set_online(self, online: bool) -> None:
        super().set_online(online)
        self.end()

    def select(self) -> None:
        self.end()

    def _show_buttons(self, buttons: list[tuple[str, int]]) -> None:
        while self.step_buttons.count():
            item = self.step_buttons.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for text, jump in buttons:
            self.step_buttons.addWidget(button(text, lambda jump=jump: self.go(jump)))
        self.step_buttons.addStretch(1)

    def end(self) -> None:
        self.step = None
        self.table.setEnabled(True)
        self.function = row_data(self.table)
        self._show_buttons([])
        function = self.function
        self.run_button.setEnabled(bool(self.online and function and not function.blocked_reason))
        if function is None:
            self.text.setPlainText('Service procedures from the definition. Select one to see its steps.')
            return
        lines = [function.name, '']
        for number, step in sorted(function.steps.items()):
            lines.append('{}. {}'.format(number, step.title or 'Step'))
            lines += ['     ' + x for x in step.text.split('\n') if x]
            lines += ['     Sends {}'.format(x.node.request.pdu.hex(' ').upper()) for x in step.requests]
        self.text.setPlainText('\n'.join(lines))

    def start(self) -> None:
        if self.confirm('Start procedure', 'Start "{}"?\n\nIt changes settings stored in the module. Follow the conditions '
                        'shown in each step.'.format(self.function.name), 'Start'):
            self.table.setEnabled(False)
            self.run_button.setEnabled(False)
            self.go(self.function.first)

    def go(self, number: int) -> None:
        if number == EXIT_STEP or self.function is None:
            self.end()
            return
        step = self.step = self.function.steps[number]
        self.text.setPlainText('{}\n\n{}'.format(step.title, step.text or 'Working…'))
        self._show_buttons(step.buttons + ([('Close', EXIT_STEP)] if step.buttons and not any(
            jump == EXIT_STEP for _, jump in step.buttons) else []))
        if step.requests:
            self.engine.with_connection(self.function.name, lambda c: run_step(c, step), self.go, self._step_failed)

    def _step_failed(self, message: str) -> None:
        self.end()
        self.failed(message)


class ScanPage(Page):
    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.table = make_table(['System', 'ECU', 'Result', 'Codes', 'Trouble codes'], 4, empty='Press "Scan vehicle" to check every module of the selected vehicle')
        for column, width in ((0, 220), (1, 62), (2, 205), (3, 58)):
            self.table.setColumnWidth(column, width)
        self.results: list[dict] = []
        self.get_job = None         # set by the main window: () -> (vehicle name, port, [(System, [Definition])])
        self.vehicle = ''
        self.other_pins = _other_pins_box()
        self.scan_button = button('Scan vehicle', self.scan, 'primary')
        self.state = label('', 'secondary')
        self.report_button = button('Save report…', self.report)
        self.report_button.setEnabled(False)
        self.body.addLayout(row(self.scan_button, self.other_pins, None, self.report_button))
        self.body.addWidget(label('Reads identification and trouble codes of every module of the selected vehicle. Nothing is '
                                  'changed. Modules the car does not have show up as not responding.', 'secondary'))
        self.body.addWidget(self.table, 1)
        self.body.addWidget(self.state)

    def scan(self) -> None:
        self.vehicle, port, systems = self.get_job()
        if not port:
            self.failed('Select an adapter first.')
            return
        self.results = []
        self.table.setRowCount(0)
        jobs, skipped = split_systems(systems, self.other_pins.isChecked())
        for system, reason in skipped:
            self.add({'system': system, 'definition': None, 'dtcs': None, 'information': [], 'problem': reason})
        self._running(True)
        self.engine.scan(jobs, port, self.add, self._done, self._scan_failed)

    def _done(self, complete: bool) -> None:
        self._running(False)
        self.state.setText('Finished' if complete else 'Aborted. The systems that are not listed were not checked.')

    def _scan_failed(self, message: str) -> None:
        self._running(False)
        self.failed(message)

    def _running(self, running: bool) -> None:
        self.scan_button.setEnabled(not running)
        self.other_pins.setEnabled(not running)
        self.state.setText('')
        self.report_button.setEnabled(not running and bool(self.results))

    def add(self, result: dict) -> None:
        self.results.append(result)
        fill_table(self.table, [self.describe(x) for x in self.results])

    @staticmethod
    def describe(result: dict) -> list[str]:
        definition, dtcs = result['definition'], result['dtcs']
        state = result['problem'] or 'OK'
        if definition is None and state.startswith('No response'):
            state = 'No response'
        return [result['system'].title, definition.code if definition else '–', state,
                '' if dtcs is None else str(len(dtcs)), ', '.join(x.header for x in dtcs or [])]

    def report(self) -> None:
        path = self.save_path('report_{:%Y%m%d_%H%M}.html'.format(datetime.now()), 'HTML (*.html)')
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(self.build_report())
        except OSError as e:
            self.failed('Saving failed: {}'.format(e))

    def build_report(self) -> str:
        e = html.escape
        parts = ['<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>Vehicle report</title><style>'
                 'body{font:14px "Segoe UI",sans-serif;max-width:900px;margin:32px auto;padding:0 16px;color:#191919}'
                 'h2{font-size:16px;margin:28px 0 6px}table{border-collapse:collapse;width:100%}'
                 'td,th{text-align:left;padding:5px 8px;border-bottom:1px solid #ddd}p{color:#5c6370}</style>',
                 '<h1>Vehicle report</h1><p>{}<br>{:%Y-%m-%d %H:%M}</p>'.format(e(self.vehicle), datetime.now())]
        for result in self.results:
            name, code, state, _, _ = self.describe(result)
            parts.append('<h2>{}</h2><p>ECU {}: {}</p>'.format(e(name), e(code), e(state)))
            rows = ''.join('<tr><td>{}</td><td>{}</td></tr>'.format(e(k), e(v)) for k, v in result['information'])
            if rows:
                parts.append('<table>{}</table>'.format(rows))
            if result['dtcs']:
                parts.append('<table><tr><th>Code</th><th>Description</th><th>Status</th></tr>{}</table>'.format(''.join(
                    '<tr><td>{}</td><td>{}</td><td>{}</td></tr>'.format(e(x.header), e(describe_dtc(x)), e(status_text(x)))
                    for x in result['dtcs'])))
            elif result['dtcs'] is not None:
                parts.append('<p>No trouble codes</p>')
        return ''.join(parts) + '</html>'


class CarTestPage(Page):
    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.get_job = None         # set by the main window, as for ScanPage
        self.open_recording = None  # set by the main window: (path) -> None
        self.path = ''
        self.steps: list[list[str]] = []
        self.table = make_table(['Step', 'Result'], 1, empty='Results appear here')
        self.table.setColumnWidth(0, 300)
        self.table.setWordWrap(True)
        self.seconds = QDoubleSpinBox()
        self.seconds.setRange(5, 300)
        self.seconds.setValue(20)
        self.seconds.setDecimals(0)
        self.seconds.setSuffix(' s')
        self.other_pins = _other_pins_box()
        self.start_button = button('Start car test…', self.start, 'primary')
        self.open_button = button('Open a recording…', self.open)
        self.state = label('', 'secondary')
        self.body.addLayout(row(self.start_button, label('Engine live data for'), self.seconds, self.other_pins,
                                None, self.open_button))
        self.body.addWidget(label(
            'Reads everything that can be read from the selected vehicle and records it to a file, failures included. Nothing is '
            'changed. Ignition on, the engine may run. The serial number in the VIN is blanked out, so the file can be passed on '
            'to find out why something does not work. Opening a recording plays it back as if the car were connected.', 'secondary'))
        self.body.addWidget(self.table, 1)
        self.body.addWidget(self.state)

    def start(self) -> None:
        vehicle, port, systems = self.get_job()
        path = self.save_path('car_test_{:%Y%m%d_%H%M}.jsonl'.format(datetime.now()), 'Recording (*.jsonl)')
        if not path:
            return
        self.path, self.steps = path, []
        self.table.setRowCount(0)
        jobs, skipped = split_systems(systems, self.other_pins.isChecked())
        self._running(True)
        self.engine.car_test(jobs, port, path, vehicle, self.seconds.value(), self.add, self._done, self._car_test_failed)
        for system, reason in skipped:
            self.add((system.title, reason))

    def add(self, step: tuple[str, str]) -> None:
        self.steps.append(list(step))
        fill_plain(self.table, self.steps)
        self.table.resizeRowsToContents()
        self.table.scrollToBottom()

    def _running(self, running: bool) -> None:
        self.start_button.setEnabled(not running)
        for widget in (self.open_button, self.seconds, self.other_pins):
            widget.setEnabled(not running)
        if running:
            self.state.setText('Recording to {}'.format(self.path))

    def _done(self, complete: bool) -> None:
        self._running(False)
        self.state.setText('{}. Saved to {}'.format('Finished' if complete else 'Aborted', self.path))

    def _car_test_failed(self, message: str) -> None:
        self._running(False)
        self.state.setText('Failed. What there is was saved to {}'.format(self.path))
        self.failed(message)

    def open(self) -> None:
        path = QFileDialog.getOpenFileName(self, 'Open a recording', QSettings('OpenGK', 'gds4all').value('folder') or '', 'Recording (*.jsonl)')[0]
        if path:
            self.open_recording(path)


class TrafficPage(Page):
    def __init__(self, engine) -> None:
        super().__init__(engine)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setObjectName('log')
        self.log.setPlaceholderText('Everything sent to and received from the car is listed here')
        self.log.setMaximumBlockCount(5000)
        self.paused = QCheckBox('Pause')
        self.entry = QLineEdit(placeholderText='Request without header and checksum, e.g. 1A 8E')
        self.entry.returnPressed.connect(self.send)
        send = button('Send', self.send)
        self.controls = [self.entry, send]
        self.body.addLayout(row(self.paused, button('Clear', self.log.clear), None, button('Save log…', self.save)))
        self.body.addWidget(self.log, 1)
        entry = row(self.entry, send)
        self.body.addLayout(entry)
        engine.traffic.connect(self.add)

    def add(self, when: float, module: str, direction: str, data: str) -> None:
        if not self.paused.isChecked():
            self.log.appendPlainText('{}.{:03d}  {:<8} {}  {}'.format(
                time.strftime('%H:%M:%S', time.localtime(when)), int(when * 1000) % 1000, module, direction, data))

    def send(self) -> None:
        try:
            pdu = bytes.fromhex(self.entry.text())
        except ValueError:
            pdu = b''
        if not pdu or len(pdu) > 255:
            self.failed('Enter the request as hex bytes, e.g. 1A 8E.')
            return
        if pdu[0] not in READ_SERVICES and not self.confirm(
                'Send raw request', 'Service 0x{:02X} is not a plain read. It can change the module or switch outputs, '
                'and nothing checks whether it is safe.\n\nSend {}?'.format(pdu[0], pdu.hex(' ').upper()), 'Send'):
            return
        self.engine.with_connection('Sending', lambda c: c.execute(pdu), None, self.failed)

    def save(self) -> None:
        path = self.save_path('traffic_{:%Y%m%d_%H%M%S}.txt'.format(datetime.now()), 'Text (*.txt)')
        if path:
            try:
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(self.log.toPlainText())
            except OSError as e:
                self.failed('Saving failed: {}'.format(e))
