"""The whole program against the simulator"""
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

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
    stop = injector.stop_request.request.pdu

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
    assert 'not implemented' in results['BCM'][2]
    assert 'P0' in page.build_report()
