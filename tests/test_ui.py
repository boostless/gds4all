"""The whole program against the simulator"""
import time

import pytest
from gkbus.exceptions import GkbusException
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from data_types import _duration
from definitions import load_definition
from frames import Framing
from ui import theme
from ui.engine import SIMULATOR
from ui.main_window import MainWindow
from ui.widgets import Spinner


def wait(condition, timeout=8):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, 'timed out'
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def window(tmp_path):
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    window = MainWindow()
    window.settings = QSettings(str(tmp_path / 'settings.ini'), QSettings.Format.IniFormat)
    window.adapter.setCurrentIndex(window.adapter.findData(SIMULATOR))
    yield window
    window.close()


def connect(window, code):
    flags = Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive
    window.tree.setCurrentItem(window.tree.findItems(code, flags)[0])
    window.toggle_connection()
    wait(lambda: window.online)


@pytest.mark.parametrize('code', ['EHSC', 'ES1G'])
def test_session(window, code):
    connect(window, code)
    codes, live = window.pages['Trouble codes'], window.pages['Live data']
    codes.read()
    wait(lambda: codes.table.rowCount() == 3)
    live.toggle()
    wait(lambda: live.table.item(0, live.VALUE).text() != '–')
    window.toggle_connection()
    wait(lambda: not window.online)
    assert not live.running


def test_actuation_is_stopped(window):
    connect(window, 'EHSC')
    ecu = window.engine._device.ecu
    page = window.pages['Actuation tests']
    injector = next(x for x in page.definition.module.actuation_tests if x.name == 'Injector-Cylinder 1')
    stop = injector.stop_requests[0].request.pdu

    window.engine.start_test(injector, 0.5, pytest.fail)
    wait(lambda: 'Time limit' in page.state.text())
    assert ecu.requests.count(stop) == 1

    window.engine.start_test(injector, 60, pytest.fail)
    wait(lambda: page.stop_button.isEnabled())
    window.toggle_connection()
    wait(lambda: not window.online)
    assert ecu.requests.count(stop) == 2


def test_scan_and_report(window):
    page = window.pages['Vehicle scan']
    page.scan()
    wait(lambda: page.report_button.isEnabled(), 30)
    results = {x['system'].group: page.describe(x) for x in page.results}
    assert len([x for x in page.results if x['system'].group == 'ENGINE']) == 1
    assert results['ENGINE'][3] == '3'
    assert 'pin 8' in results['ESP'][2]
    assert results['BCM'][2] == 'OK'
    assert 'P0' in page.build_report()


def test_detect_car(window, monkeypatch):
    window.brand.setCurrentText('Kia')
    asked = []
    monkeypatch.setattr('ui.main_window.QInputDialog.getItem',
                        lambda parent, title, text, items, *rest: (asked.append(items), (items[0], True))[1])
    window.detect()
    wait(lambda: asked and not window.connecting)
    assert window._vehicle_name() == 'Hyundai HD COUPE(GK) 2007 G 2.0 DOHC'
    assert window.tree.currentItem().text(0) == 'ES1G'  # the simulated ECU answers over CAN


    flags = Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive
    window.tree.setCurrentItem(window.tree.findItems('BCF1', flags)[0])
    window._offer('KMHHN61DP7U000000', Framing.KWP)  # the same vehicle again, now over K-line
    assert window.tree.currentItem().text(0) == 'EHSC'


def test_guided_test(window):
    connect(window, 'EHSC')
    live, page = window.pages['Live data'], window.pages['Guided tests']
    live.toggle()
    wait(lambda: live.table.item(0, live.VALUE).text() != '–')
    page.toggle()
    wait(lambda: page.run is not None and len(page.run.history.get(0, [])) > 5)
    assert not live.running  # one page polls at a time
    page.toggle()
    assert 'Cylinder 4:' in page.text.toPlainText() and page.save_button.isEnabled()
    live.toggle()
    wait(lambda: window.engine._live == live.nodes)


def test_car_test_and_replay(window, tmp_path, monkeypatch):
    path = str(tmp_path / 'car.jsonl')
    page = window.pages['Car test']
    page.seconds.setMinimum(0.1)
    page.seconds.setValue(0.1)
    monkeypatch.setattr(page, 'save_path', lambda *x: path)
    page.start()
    wait(lambda: page.start_button.isEnabled(), 40)
    assert 'Finished' in page.state.text()
    window.brand.setCurrentText('Kia')
    window.open_recording(path)
    assert window._vehicle_name() == 'Hyundai HD COUPE(GK) 2007 G 2.0 DOHC' and window.simulation.text() == 'RECORDED DATA'
    connect(window, 'EHSC')
    codes = window.pages['Trouble codes']
    codes.read()
    wait(lambda: codes.table.rowCount() == 3)


def test_bcm_output_test(window):
    page = window.pages['Actuation tests']
    connect(window, 'BCF1')
    assert page.definition.code == 'BCF1N0'  # by its variant byte
    ecu = window.engine._device.ecu
    lamp = next(x for x in page.definition.module.actuation_tests if x.name == 'Turn Signal Lamp-Left')
    window.engine.start_test(lamp, 0.5, pytest.fail)
    wait(lambda: 'reports it as on' in page.state.text())
    wait(lambda: 'Time limit' in page.state.text())
    assert ecu.memory[0xFF02] == 0
    window.toggle_connection()
    wait(lambda: not window.online)
    assert not page.start_button.isEnabled() and 'Locked' in page.lock.text()


def test_bcm_is_locked_on_a_car(window, monkeypatch):
    monkeypatch.setattr('simulator.SimulatedDevice.simulated', False)
    page = window.pages['Actuation tests']
    connect(window, 'BCF1')
    assert 'not been confirmed' in page.lock.text() and not page.start_button.isEnabled()
    lamp = next(x for x in page.definition.module.actuation_tests if x.name == 'Turn Signal Lamp-Left')
    refused = []
    window.engine.start_test(lamp, 5, refused.append)
    wait(lambda: refused)
    assert 'locked' in refused[0] and page.state.text() == 'No test running'  # no alarm about a failed stop either
    assert not [x for x in window.engine._device.ecu.requests if x[0] == 0x51]


def test_nothing_else_runs_beside_a_scan(window):
    page = window.pages['Vehicle scan']
    page.scan()
    assert not window.connect_button.isEnabled() and not window.sidebar.isEnabled() and not window.adapter.isEnabled()
    assert window.job.isVisibleTo(window) and window.job.title.text() == 'Vehicle scan'
    assert not window.pages['Car test'].isEnabled()
    window.job.abort_button.click()
    assert not window.job.abort_button.isEnabled()
    wait(lambda: page.scan_button.isEnabled(), 20)
    assert window.connect_button.isEnabled() and window.sidebar.isEnabled()
    assert not window.job.isVisibleTo(window) and 'Aborted' in page.state.text()
    assert all(x['definition'] or x['problem'] for x in page.results)  # the one it was at isn't reported as fine


def _silent_car(monkeypatch):
    monkeypatch.setattr('simulator.SimulatedModule.answers', lambda self, pdu: [])
    monkeypatch.setattr('simulator.SimulatedModule.wakes', lambda self, address: False)


def test_abort_does_not_wait_for_a_silent_module(window, monkeypatch):
    _silent_car(monkeypatch)
    flags = Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive
    window.tree.setCurrentItem(window.tree.findItems('EHSC', flags)[0])
    monkeypatch.setattr('ui.main_window.QMessageBox.exec', lambda self: pytest.fail('there is nothing to tell'))
    for start in (window.toggle_connection, window.detect):
        start()
        wait(lambda: window.job.running and 'Starting' not in window.job.step.text())
        window.job.abort_button.click()
        wait(lambda: not window.connecting, 2.5)
        assert not window.job.running and window.connect_button.isEnabled()


def test_progress_is_drawn(window, capfd):
    """An exception while painting only gets printed"""
    window.job.start('Vehicle scan')
    window.job.set_progress(3, 12)
    first = window.job.grab().toImage()
    window.job.findChild(Spinner)._turn()
    assert window.job.grab().toImage() != first and 'Step 4 of 12' in window.job.count.text()
    window.job.finish()
    assert 'Traceback' not in capfd.readouterr().err


def test_car_test_can_be_aborted(window, tmp_path, monkeypatch):
    _silent_car(monkeypatch)
    page, path = window.pages['Car test'], tmp_path / 'car.jsonl'
    monkeypatch.setattr(page, 'save_path', lambda *x: str(path))
    page.start()
    wait(lambda: 'Step 2 of' in window.job.count.text())
    window.job.abort_button.click()
    wait(lambda: page.start_button.isEnabled(), 2.5)
    assert page.state.text().startswith('Aborted') and '"Aborted"' in path.read_text(encoding='utf8')


def test_abort_between_modules_is_recorded(window, tmp_path, monkeypatch):
    page, path = window.pages['Car test'], tmp_path / 'car.jsonl'
    monkeypatch.setattr(page, 'save_path', lambda *x: str(path))
    monkeypatch.setattr('ui.engine.run_car_test', lambda *x: False)
    page.start()
    wait(lambda: page.start_button.isEnabled())
    assert page.state.text().startswith('Aborted') and path.read_text(encoding='utf8').count('"Aborted"') == 1


def test_filter_survives_new_rows(window):
    connect(window, 'EHSC')
    page = window.pages['Trouble codes']
    page.table.filter_text = 'p0262'
    page.read()
    wait(lambda: page.table.rowCount() == 3)
    assert [page.table.item(r, 0).text() for r in range(3) if not page.table.isRowHidden(r)] == ['P0262']
    page.read_at = '01:02:03'
    page.known.setChecked(True)
    page.known.setChecked(False)
    assert 'read at 01:02:03' in page.summary.text()


def test_typed_model_is_only_a_search(window):
    window.model.setEditText('nonsense')
    assert 'nonsense' not in window._vehicle_name()
    window._finish_model()
    assert window.model.currentText() == 'HD COUPE(GK)'
    window.model.setEditText('sonata(nf)')
    window._finish_model()
    assert window.model.currentText() == 'SONATA(NF)' and 'SONATA(NF)' in window._vehicle_name()


def test_adapter_problems_are_told_apart(window, monkeypatch):
    def missing(port):
        raise GkbusException('PassThruOpen failed: ERR_DEVICE_NOT_CONNECTED')
    monkeypatch.setattr('ui.engine.find_device', missing)
    shown = []
    monkeypatch.setattr('ui.main_window.QMessageBox.warning', lambda parent, title, text: shown.append((title, text)))
    window.adapter.addItem('Broken', 'broken')
    window.adapter.setCurrentIndex(window.adapter.findData('broken'))
    window.toggle_connection()
    wait(lambda: shown)
    assert shown[0][0] == 'Adapter' and 'Plug it into the computer' in shown[0][1]
    assert not window.connecting


def test_a_connected_openport_wins_over_the_simulator(window, monkeypatch):
    class Cable:
        port = 'j2534:OpenPort 2.0'

        def description(self):
            return 'J2534 OpenPort 2.0'
    monkeypatch.setattr('ui.main_window.discover', lambda: [Cable()])
    window.refresh_adapters()
    assert window.adapter.currentData() == 'j2534:openport'


def test_texts():
    assert [_duration(x) for x in ('0', '1', '2 Sec', '10초', '1S On 1S Off Once')] == ['', '1 s', '2 s', '10 s', '1S On 1S Off Once']
    names = [x.name for x in load_definition('EHSC').functions]
    assert 'Freeze Frame Siemens' in names and 'DEVICE NUMBER' not in names


def test_code_details(window):
    connect(window, 'EHSC')
    page = window.pages['Trouble codes']
    window.tabs.setCurrentWidget(page)
    page.read()
    wait(lambda: page.table.rowCount() == 3)
    assert page.lower.isVisibleTo(page) and page.freeze.rowCount() == 7 and page.readiness.rowCount() == 7
    shown = {page.detail.item(r, 0).text(): page.detail.item(r, 1).text() for r in range(page.detail.rowCount())}
    assert shown['Code'] == page.table.item(0, 0).text() and shown['Times counted'] == '3'
    page.table.selectRow(2)
    assert page.detail.item(0, 1).text() == page.table.item(2, 0).text()
    window.toggle_connection()
    wait(lambda: not window.online)
    connect(window, 'ABSK')
    assert not page.lower.isVisibleTo(page)
