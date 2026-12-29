import os

from gkbus.device import discover
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QDockWidget, QFormLayout, QHeaderView, QInputDialog, QLabel, QMainWindow, QMessageBox, QSizePolicy, QTabWidget, QToolBar,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from connection import OPENPORT
from definitions import load_definition, load_vehicle_list
from frames import Framing
from recorder import read_recording
from ui import theme
from ui.engine import REPLAY, SIMULATOR, Engine
from ui.pages import (
    ActuationPage, CarTestPage, DtcPage, FunctionsPage, GuidedPage, LivePage, OverviewPage, ScanPage, TrafficPage, pin_warning,
)
from ui.widgets import ActivityBar, Spinner, button, label, row
from vehicle_id import Identification, VehicleMatch, clean_vin, decode_vin, list_vehicles
from version import __version__

DEFAULT_VEHICLE = ('Hyundai', 'HD COUPE(GK)', '2007', 'G 2.0 DOHC')
ROLE = Qt.ItemDataRole.UserRole


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle('gds4all {}'.format(__version__))
        self.resize(1360, 840)
        self.setMinimumSize(1000, 600)
        self.settings = QSettings('OpenGK', 'gds4all')
        geometry = self.settings.value('geometry')
        if geometry:
            self.restoreGeometry(geometry)
        self.engine = Engine()
        self.online = False         # a module is connected
        self.connecting = False
        self.exclusive = ''         # name of the page whose long job is running
        self.connected_text = ''
        self.recording = ''         # path of the opened one
        self.vehicles = []
        self.systems = []

        self._build_toolbar()
        self._build_sidebar()
        self.pages = {
            'Overview': OverviewPage(self.engine),
            'Trouble codes': DtcPage(self.engine),
            'Live data': LivePage(self.engine),
            'Guided tests': GuidedPage(self.engine),
            'Actuation tests': ActuationPage(self.engine),
            'Special functions': FunctionsPage(self.engine),
            'Vehicle scan': ScanPage(self.engine),
            'Car test': CarTestPage(self.engine),
            'Traffic': TrafficPage(self.engine),
        }
        self.pages['Vehicle scan'].get_job = self.pages['Car test'].get_job = self._scan_job
        self.pages['Car test'].open_recording = self.open_recording
        self.tabs = QTabWidget(documentMode=True)
        self.tabs.tabBar().setDrawBase(False)
        for name, page in self.pages.items():
            self.tabs.addTab(page, name)
            page.set_online(False)
        self.job = ActivityBar(self.engine.cancel.set)
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.job)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(center)

        self.activity = QLabel('Ready')
        self.voltage = QLabel('')
        self.spinner = Spinner(16)
        self.spinner.hide()
        self.statusBar().addWidget(self.spinner)
        self.statusBar().addWidget(self.activity, 1)
        self.statusBar().addPermanentWidget(self.voltage)

        self.engine.busy.connect(self._busy_changed)
        self.engine.progress.connect(self.job.set_progress)
        self.engine.connected.connect(self._connected)
        self.engine.exclusive.connect(self._exclusive_changed)
        self.engine.disconnected.connect(self._disconnected)
        self.engine.voltage.connect(lambda v: self.voltage.setText('Battery {:.1f} V'.format(v)))

        self.refresh_adapters()
        self._restore_vehicle()
        self.tree.setFocus()

    # building

    def _build_toolbar(self) -> None:
        bar = QToolBar('Connection', movable=False)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.adapter = QComboBox()
        self.adapter.setMinimumWidth(330)
        self.adapter.currentIndexChanged.connect(lambda: self._update_state())
        self.refresh_button = button('Refresh', self.refresh_adapters, tip='Look for adapters again')
        self.connect_button = button('Connect', self.toggle_connection, 'primary')
        self.state = QLabel('Not connected')
        self.simulation = label('SIMULATED DATA', 'simulation')
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        for widget in (QLabel('Adapter'), self.adapter, self.refresh_button, self.connect_button, spacer):
            bar.addWidget(widget)
        self.simulation_action = bar.addWidget(self.simulation)
        self.simulation_action.setVisible(False)
        bar.addWidget(self.state)
        about = button('About', self.about)
        about.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bar.addWidget(about)
        self.addToolBar(bar)

    def _build_sidebar(self) -> None:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 6, 10, 10)
        form = QFormLayout()
        self.brand, self.model, self.year, self.engine_type = (QComboBox() for _ in range(4))
        self.brand.addItems(['Hyundai', 'Kia'])
        self.model.setEditable(True)  # type to search
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model.lineEdit().editingFinished.connect(self._finish_model)
        self.model.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.model.completer().setCompletionMode(self.model.completer().CompletionMode.PopupCompletion)
        for text, box in (('Make', self.brand), ('Model', self.model), ('Year', self.year), ('Engine', self.engine_type)):
            box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            form.addRow(text, box)
        self.tree = QTreeWidget(headerHidden=True)
        self.tree.setColumnCount(2)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemExpanded.connect(self._show_hints)
        self.tree.currentItemChanged.connect(lambda item, _: self._module_selected(item))
        self.tree.itemDoubleClicked.connect(lambda item, _: self._candidates() and not self.online and self.toggle_connection())
        self.detect_button = button('Detect car', self.detect, tip='Read the VIN from the engine ECU. Switch the ignition on first')
        layout.addLayout(row(self.detect_button, button('Enter VIN…', self.enter_vin, tip='Find the vehicle by the VIN in its registration'), None))
        layout.addLayout(form)
        layout.addWidget(label('Pick a system to try every ECU it may have, or open it and pick one ECU.', 'secondary'))
        layout.addWidget(self.tree, 1)
        self.sidebar = panel
        dock = QDockWidget('Vehicle')
        dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        dock.setWidget(panel)
        dock.setMinimumWidth(280)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        self.brand.currentTextChanged.connect(self._load_models)
        self.model.currentIndexChanged.connect(self._load_years)
        self.year.currentIndexChanged.connect(self._load_engines)
        self.engine_type.currentIndexChanged.connect(self._load_systems)

    # vehicle

    def _restore_vehicle(self) -> None:
        saved = [self.settings.value('vehicle/{}'.format(i)) for i in range(4)]
        brand, *rest = saved if all(saved) else DEFAULT_VEHICLE
        self.brand.blockSignals(True)
        self.brand.setCurrentText(brand)
        self.brand.blockSignals(False)
        self._load_models(brand)
        for box, text in zip((self.model, self.year, self.engine_type), rest):
            index = box.findText(text)
            if index >= 0:
                box.setCurrentIndex(index)

    def _load_models(self, brand: str) -> None:
        self.vehicles = load_vehicle_list(brand == 'Kia')
        self._fill(self.model, [x.name for x in self.vehicles])
        self._load_years()

    def _fill(self, box: QComboBox, names: list[str]) -> None:
        box.blockSignals(True)
        box.clear()
        box.addItems(names)
        box.blockSignals(False)

    def _load_years(self) -> None:
        index = self.model.currentIndex()
        self._fill(self.year, list(self.vehicles[index].years) if index >= 0 else [])
        self._load_engines()

    def _engines(self) -> dict:
        index = self.model.currentIndex()
        return self.vehicles[index].years.get(self.year.currentText(), {}) if index >= 0 else {}

    def _load_engines(self) -> None:
        self._fill(self.engine_type, list(self._engines()))
        self._load_systems()

    def _load_systems(self) -> None:
        self.systems = self._engines().get(self.engine_type.currentText(), [])
        self.tree.blockSignals(True)
        self.tree.clear()
        groups = {}
        first = None
        for system in self.systems:
            group = groups.get(system.group)
            if group is None:
                group = groups[system.group] = QTreeWidgetItem(self.tree, [system.group_title])
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                group.setExpanded(True)
            item = QTreeWidgetItem(group, [system.name])
            item.setData(0, ROLE, system.ecu_codes)
            item.setToolTip(0, ', '.join(system.ecu_codes))
            if first is None or (system.group == 'ENGINE' and 'EOBD' in system.name):
                first = item
            for code in system.ecu_codes:
                child = QTreeWidgetItem(item, [code])
                child.setData(0, ROLE, [code])
        self.tree.blockSignals(False)
        if first is not None:
            self.tree.setCurrentItem(first)
        else:
            self._module_selected(None)
        self.voltage.setText('') if hasattr(self, 'voltage') else None

    def _show_hints(self, item) -> None:
        """How each ECU is reached. Done when it becomes visible, as it means loading the definitions"""
        for i in range(item.childCount()):
            child = item.child(i)
            codes = child.data(0, ROLE)
            if child.childCount() or not codes or child.text(1):
                continue
            definition = load_definition(codes[0])
            if definition is None:
                hint, tip = 'no data', 'GDS lists this ECU, but its definition is missing'
            else:
                setup = definition.module.communication_setup
                tip = setup.unsupported_reason or setup.description
                hint = 'unsupported' if setup.unsupported_reason else 'CAN' if setup.is_can else 'K-line' if setup.kline_pin in (7, None) \
                    else 'K-line, pin {}'.format(setup.kline_pin)
            child.setText(1, hint)
            child.setForeground(1, QColor(theme.INK_SECONDARY))
            child.setToolTip(0, tip)
            child.setToolTip(1, tip)

    def _finish_model(self) -> None:
        """Typing only searches, what isn't in the list doesn't stay"""
        index = self.model.findText(self.model.currentText().strip(), Qt.MatchFlag.MatchFixedString)
        if index >= 0:
            self.model.setCurrentIndex(index)
        self.model.setEditText(self.model.itemText(self.model.currentIndex()))

    def _vehicle_name(self) -> str:
        return ' '.join(x.itemText(x.currentIndex()) for x in (self.brand, self.model, self.year, self.engine_type))

    def _select_vehicle(self, match: VehicleMatch) -> None:
        self.brand.setCurrentText(match.brand)
        for box, text in ((self.model, match.model), (self.year, match.year), (self.engine_type, match.engine)):
            box.setCurrentIndex(box.findText(text))
        self._load_systems()  # back to the engine, also if this vehicle was selected already

    def _select_engine_ecu(self, framing: Framing) -> None:
        """The ECU was reached one way, which rules out the ones that work the other way"""
        item = self.tree.currentItem()
        for i in range(item.childCount() if item else 0):
            definition = load_definition(item.child(i).data(0, ROLE)[0])
            if definition is not None and definition.module.communication_setup.framing == framing:
                self.tree.setCurrentItem(item.child(i))
                return

    def detect(self) -> None:
        self.connecting = True
        self.job.start('Detecting the car')
        self._update_state()
        self.engine.identify(self.adapter.currentData(), self._detected, self._connect_failed)

    def _detected(self, found: Identification) -> None:
        self.connecting = False
        self._update_state()
        if found.vin:
            self._offer(found.vin, found.framing)
            return
        text = 'The engine ECU answers over {}, but does not report a VIN.'.format(
            'CAN' if found.framing == Framing.CAN else 'K-line')
        if found.ids:
            text += '\nIt identifies itself as {}.'.format(', '.join(found.ids))
        self.enter_vin(text + '\n\n', found.framing)

    def enter_vin(self, reason: str = '', framing: Framing | None = None) -> None:
        text, accepted = QInputDialog.getText(self, 'Enter VIN', reason + 'VIN, as in the registration (17 characters):')
        if not accepted:
            return
        vin = clean_vin(text)
        if vin is None:
            QMessageBox.warning(self, 'Enter VIN', 'That is not a VIN. It has 17 letters and digits, without I, O and Q.')
            return
        self._offer(vin, framing)

    def _offer(self, vin: str, framing: Framing | None) -> None:
        matches, exact = decode_vin(vin)
        if not matches:
            QMessageBox.information(self, 'Vehicle', 'VIN {}\n\nIt fits no vehicle in the list. Select it by hand.'.format(vin))
            return
        note = '' if exact else '\nPart of the VIN differs from what the list expects, so check this.'
        names = [str(x) for x in matches]
        name, accepted = QInputDialog.getItem(self, 'Vehicle', 'VIN {}{}\n\nUse this vehicle?'.format(vin, note), names, 0, False)
        if accepted:
            self._select_vehicle(matches[names.index(name)])
            if framing is not None:
                self._select_engine_ecu(framing)

    # modules

    def _candidates(self) -> list:
        item = self.tree.currentItem()
        codes = (item.data(0, ROLE) if item else None) or []
        return [x for x in map(load_definition, codes) if x is not None]

    def _module_selected(self, item) -> None:
        candidates = self._candidates()
        usable = [x for x in candidates if not x.module.communication_setup.unsupported_reason]
        self._show((usable or candidates or [None])[0])
        self._update_state()

    def _show(self, definition) -> None:
        for page in self.pages.values():
            if page.definition is not definition or definition is None:
                page.show_definition(definition)

    def _scan_job(self):
        # the engine entries are market variants of one ECU, scanning them all would report it repeatedly
        selected = self.tree.currentItem()
        chosen = selected.data(0, ROLE) if selected else []
        engines = [x for x in self.systems if x.group == 'ENGINE']
        engine = next((x for x in engines if set(chosen or []) <= set(x.ecu_codes)), None) \
            or next((x for x in engines if 'EOBD' in x.name), engines[0] if engines else None)
        jobs = []
        for system in self.systems:
            if system.group == 'ENGINE' and system is not engine:
                continue
            jobs.append((system, [x for x in map(load_definition, system.ecu_codes) if x is not None]))
        return self._vehicle_name(), self.adapter.currentData(), jobs

    # connection

    def refresh_adapters(self) -> None:
        chosen = self.adapter.currentData()
        current = chosen or self.settings.value('adapter')
        self.adapter.blockSignals(True)
        self.adapter.clear()
        openport = False
        for device in discover():
            port = OPENPORT if 'openport' in device.port.lower() else device.port
            openport |= port == OPENPORT
            self.adapter.addItem(device.description(), port)
        if not openport:
            self.adapter.insertItem(0, 'OpenPort 2.0 (not detected)', OPENPORT)
        self.adapter.addItem('Simulator (no car needed)', SIMULATOR)
        if self.recording:
            self.adapter.addItem('Recording {}'.format(os.path.basename(self.recording)), REPLAY + self.recording)
        if openport and (chosen is None or chosen == SIMULATOR):
            current = OPENPORT  # a real cable that is there wins over what was used last
        index = self.adapter.findData(current)
        self.adapter.setCurrentIndex(index if index >= 0 else 0)
        self.adapter.blockSignals(False)
        self._update_state()

    def open_recording(self, path: str) -> None:
        try:
            header, _, _ = read_recording(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, 'Open a recording', str(e))
            return
        self.recording = path
        self.refresh_adapters()
        self.adapter.setCurrentIndex(self.adapter.findData(REPLAY + path))
        for match in list_vehicles():
            if str(match) == header.get('vehicle'):
                self._select_vehicle(match)
                break

    def toggle_connection(self) -> None:
        if self.online:
            self.engine.disconnect_module()
            return
        candidates = [x for x in self._candidates() if not x.module.communication_setup.unsupported_reason]
        if not candidates or self.connecting:
            return
        port = self.adapter.currentData()
        if port != SIMULATOR and not port.startswith(REPLAY):
            warnings = {pin_warning(x.module.communication_setup) for x in candidates} - {''}
            if warnings and QMessageBox.question(
                    self, 'Wiring', '\n\n'.join(warnings) + '\n\nConnect anyway?') != QMessageBox.StandardButton.Yes:
                return
        self.connecting = True
        self.job.start('Connecting')
        self._update_state()
        self.engine.connect_module(candidates, port, lambda _: None, self._connect_failed)

    def _connect_failed(self, message: str) -> None:
        self.connecting = False
        self._update_state()
        if getattr(message, 'aborted', False):
            return
        if getattr(message, 'adapter', False):
            QMessageBox.warning(self, 'Adapter', message)
            return
        box = QMessageBox(QMessageBox.Icon.Warning, 'Connecting failed', 'The car did not answer.', parent=self)
        box.setInformativeText('Check that the ignition is on and the cable sits firmly in the car. The car may also have a different '
                               'ECU than the selected one.')
        box.setDetailedText(message)
        box.exec()

    def _connected(self, definition, adapter: str) -> None:
        self.connecting, self.online = False, True
        self._show(definition)
        self.connected_text = 'Connected to {}'.format(definition.code)
        self.state.setToolTip('Through {}'.format(adapter))
        self._update_state()
        for page in self.pages.values():
            page.set_online(True)

    def _disconnected(self, reason: str) -> None:
        self.online = False
        self.voltage.setText('')
        self.state.setToolTip('')
        for page in self.pages.values():
            page.set_online(False)
        self._update_state()
        if reason:
            QMessageBox.warning(self, 'Disconnected', reason)

    def _update_state(self) -> None:
        if not hasattr(self, 'pages'):
            return
        port = self.adapter.currentData() or ''
        replayed = port.startswith(REPLAY)
        self.simulation.setText('RECORDED DATA' if replayed else 'SIMULATED DATA')
        candidates = self._candidates()
        usable = any(not x.module.communication_setup.unsupported_reason for x in candidates)
        if self.job.running and not self.connecting and not self.exclusive:
            self.job.finish()
        self.connect_button.setText('Disconnect' if self.online else 'Connecting…' if self.connecting else 'Connect')
        self.connect_button.setEnabled(self.online or (usable and not self.connecting and not self.exclusive))
        idle = not self.online and not self.connecting and not self.exclusive
        for widget in (self.sidebar, self.adapter, self.refresh_button):
            widget.setEnabled(idle)
        for name in ('Vehicle scan', 'Car test'):
            self.pages[name].setEnabled(idle or self.exclusive == name)
        self.simulation_action.setVisible(replayed or port == SIMULATOR)
        self.state.setText(self.connected_text if self.online else 'Connecting…' if self.connecting else self.exclusive or 'Not connected')
        self.state.setStyleSheet('font-weight: 600; color: {}'.format(theme.GOOD if self.online else theme.INK_SECONDARY))

    def _exclusive_changed(self, name: str) -> None:
        self.exclusive = name
        if name:
            self.job.start(name)
        self._update_state()

    def _busy_changed(self, text: str) -> None:
        self.activity.setText(text or 'Ready')
        self.spinner.setVisible(bool(text))
        self.job.set_step(text)

    def about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle('About gds4all')
        box.setIconPixmap(self.windowIcon().pixmap(64, 64))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(
            '<b>gds4all {}</b><br>Diagnostics for Hyundai and Kia vehicles up to 2010<br><br>'
            '<a href="https://github.com/boostless/gds4all">Website and downloads</a><br>'
            '<a href="https://opengk.org">OpenGK.org</a>'.format(__version__))
        box.setInformativeText(
            'Talks to the car through gkbus by Dante383, with the openport-j2534 driver for the OpenPort 2.0 (both GPL-3.0). The user '
            'interface uses Qt (LGPL-3.0).\n\nNo warranty. What it switches or clears on a car is your responsibility.')
        box.exec()

    def closeEvent(self, event) -> None:
        for i, box in enumerate((self.brand, self.model, self.year, self.engine_type)):
            self.settings.setValue('vehicle/{}'.format(i), box.itemText(box.currentIndex()))
        self.settings.setValue('geometry', self.saveGeometry())
        if not (self.adapter.currentData() or '').startswith(REPLAY):
            self.settings.setValue('adapter', self.adapter.currentData())
        self.pages['Live data'].stop()
        self.pages['Guided tests'].stop()
        self.engine.shutdown()
        event.accept()
