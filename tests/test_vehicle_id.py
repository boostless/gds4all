import pytest

from connection import DiagnosticError, EcuConnection
from frames import Framing
from simulator import SIMULATED_VIN, SimulatedDevice
from vehicle_id import VehicleMatch, clean_vin, decode_vin, identify

COUPE = VehicleMatch('Hyundai', 'HD COUPE(GK)', '2007', 'G 2.0 DOHC')


def test_coupe():
    assert decode_vin(SIMULATED_VIN.decode()) == ([COUPE], True)


@pytest.mark.parametrize('position, char, field, value', [(9, '5', 'year', '2005'), (7, 'F', 'engine', 'G 2.7 DOHC')])
def test_year_and_engine(position, char, field, value):
    vin = SIMULATED_VIN.decode()
    matches, exact = decode_vin(vin[:position] + char + vin[position + 1:])
    assert exact and [getattr(x, field) for x in matches] == [value]


def test_loose_and_unknown():
    matches, exact = decode_vin('KMHHZ91DP7U000000')
    assert COUPE in matches and not exact
    assert decode_vin('WVWZZZ1JZ3W000000') == ([], False)


@pytest.mark.parametrize('text, vin', [
    (' kmhhn61d-p7u000000 ', 'KMHHN61DP7U000000'), ('KMHHN61DP7U00000', None), ('KMHHN61DP7U00000O', None), ('ü' * 17, None)])
def test_clean_vin(text, vin):
    assert clean_vin(text) == vin


@pytest.fixture
def car():
    """identify() against a simulated car, whose ECU only works over the given framing"""
    def run(framing, vin):
        sent = []

        def connect(module):
            device = SimulatedDevice()
            device.attach_module(module)
            device.ecu.vin = vin
            if framing is None or module.communication_setup.framing != framing:
                device.ecu.answer = lambda pdu: b'\x00'
            return EcuConnection(module, device=device, on_traffic=lambda way, pdu: sent.append((way, pdu)))
        result = identify(connect)
        assert {pdu[0] for way, pdu in sent if way == 'TX'} <= {0x81, 0x3E, 0x1A, 0x21, 0x09, 0x82}  # nothing but reads
        return result
    return run


@pytest.mark.parametrize('framing', [Framing.CAN, Framing.KWP])
def test_vin_is_read(car, framing):
    result = car(framing, SIMULATED_VIN)
    assert (result.framing, result.vin) == (framing, SIMULATED_VIN.decode())


def test_blank_vin(car):
    result = car(Framing.KWP, b'\xFF' * 17)
    assert (result.framing, result.vin) == (Framing.KWP, None)


def test_no_ecu(car):
    with pytest.raises(DiagnosticError):
        car(None, None)
