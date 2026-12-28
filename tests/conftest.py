import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from connection import EcuConnection
from definitions import load_definition
from simulator import SimulatedDevice
from utils import load_texts


@pytest.fixture(scope='session', autouse=True)
def texts():
    load_texts()


@pytest.fixture
def connect():
    """connect('EHSC') -> (connection, simulated module)"""
    opened = []

    def factory(code):
        device = SimulatedDevice()
        connection = EcuConnection(load_definition(code).module, device=device)
        connection.connect()
        opened.append(connection)
        return connection, device.ecu
    yield factory
    for connection in opened:
        connection.disconnect()
