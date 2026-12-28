import ctypes
import logging
import os
import sys
import traceback

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from ui import theme
from ui.main_window import MainWindow
from utils import load_texts
from version import __version__


def self_test() -> None:
    """Check that an installed build is complete: definitions, simulated module and the OpenPort driver"""
    from gkbus.device.j2534 import J2534Library, find_library

    from connection import EcuConnection
    from definitions import load_definition
    from simulator import SimulatedDevice

    assert not QApplication.windowIcon().isNull()
    assert all(not QImage(os.path.join(theme.ASSETS, x)).isNull() for x in ('down.svg', 'up.svg', 'check.svg', 'icon.png'))
    for code in ('EHSC', 'ES1G'):
        definition = load_definition(code)
        connection = EcuConnection(definition.module, device=SimulatedDevice())
        connection.connect()
        assert connection.read_dtcs()
        assert all(connection.read_current_data(definition.module.current_data).values())
        connection.disconnect()
    if sys.platform == 'win32':
        J2534Library(find_library('openport').path)


def show_crash(kind, error, trace) -> None:
    """The installed program has no console, without this a bug would just look like a dead button"""
    sys.__excepthook__(kind, error, trace) if sys.stderr else None
    if QApplication.instance() is None or '--self-test' in sys.argv:
        return
    box = QMessageBox(QMessageBox.Icon.Critical, 'gds4all', 'Something went wrong in the program.')
    box.setInformativeText('You can go on, but if it happens again please report it with the details below.')
    box.setDetailedText('gds4all {}\n{}'.format(__version__, ''.join(traceback.format_exception(kind, error, trace))))
    box.exec()


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    sys.excepthook = show_crash
    if sys.platform == 'win32':
        # its own icon and group in the taskbar, also when started with python.exe
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('OpenGK.gds4all')
    app = QApplication(sys.argv)
    app.setApplicationName('gds4all')
    theme.apply(app)
    load_texts()
    window = MainWindow()
    if '--self-test' in sys.argv:
        self_test()
        window.engine.shutdown()
        return 0
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
