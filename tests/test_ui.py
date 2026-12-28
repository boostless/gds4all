"""The whole program against the simulator"""
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from frames import Framing
from ui import theme
from ui.engine import SIMULATOR
from ui.main_window import MainWindow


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
