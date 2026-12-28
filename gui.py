import logging
import sys

from PySide6.QtWidgets import QApplication

from ui import theme
from ui.main_window import MainWindow
from utils import load_texts


def self_test() -> None:
    """Check that an installed build is complete: definitions, simulated module and the OpenPort driver"""
    from gkbus.device.j2534 import J2534Library, find_library

    from connection import EcuConnection
    from definitions import load_definition
    from simulator import SimulatedDevice

    for code in ('EHSC', 'ES1G'):
        definition = load_definition(code)
        connection = EcuConnection(definition.module, device=SimulatedDevice())
        connection.connect()
        assert connection.read_dtcs()
        assert all(connection.read_current_data(definition.module.current_data).values())
        connection.disconnect()
    if sys.platform == 'win32':
        J2534Library(find_library('openport').path)


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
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
