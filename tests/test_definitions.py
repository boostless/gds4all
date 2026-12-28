import glob
import os
import xml.etree.ElementTree as ET

import pytest

from data_types import ConversionBitfieldEnum, ConversionLinear, ConversionType, Module
from definitions import load_definition, load_vehicle_list
from dtc import decode_kwp_dtc_status
from frames import Framing, parse_request, response_header_size
from utils import DEFINITIONS_DIR


@pytest.mark.parametrize('text, framing, pdu, target, length_byte', [
    ('8211F12101A6', Framing.KWP, '2101', 0x11, False),
    ('8028F1022101BC', Framing.KWP, '2101', 0x28, True),
    ('8028F1811A', Framing.KWP, '81', 0x28, True),   # length byte left out
    ('07E0021090', Framing.CAN, '1090', 0x7E0, False),
    ('686AF1B10E82', Framing.ISO9141, 'b10e', 0x6A, False),
    ('04EA50FF2B68', Framing.BCM, '50ff2b', 0xEA, False),
])
def test_parse_request(text, framing, pdu, target, length_byte):
    request = parse_request(text, framing)
    assert (request.pdu.hex(), request.target, request.length_byte) == (pdu, target, length_byte)


@pytest.mark.parametrize('text', ['', None, '82$$F12101CS', '07E00317$$$$', '8611F12101A6', '686AF1B1269A'])
def test_unusable_requests(text):
    assert all(parse_request(text, x) is None for x in Framing if x != Framing.ISO9141)
    assert parse_request('686AF1B10E83', Framing.ISO9141) is None  # wrong checksum


def test_response_header():
    request = parse_request('8211F12101A6', Framing.KWP)
    assert response_header_size('80F111XX61', request, Framing.KWP) == 4
    assert response_header_size('XXF11161', request, Framing.KWP) == 3
    assert response_header_size('07E861', parse_request('07E0022101', Framing.CAN), Framing.CAN) == 2


def test_every_definition_loads():
    count = supported = 0
    for path in glob.glob(os.path.join(glob.escape(DEFINITIONS_DIR), '*.xml')):
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, ValueError):
            continue
        if root.find('commset') is not None:
            setup = Module.from_xml(root).communication_setup
            count += 1
            supported += setup.unsupported_reason is None
            if setup.framing in (Framing.CAN, Framing.KWP):
                # connecting must not switch outputs, start routines or ask for access
                assert all(x.service in (0x10, 0x1A, 0x21, 0x22, 0x3E, 0x81) for x in setup.start_requests)
                assert all(x.service in (0x20, 0x82) for x in setup.stop_requests)
    assert count > 2900 and supported > 2300


def test_simk43_layout_matches_gkflasher():
    """Positions and scalings GKFlasher uses on real SIMK43 ECUs (flasher/logging.py), 1-based after 61 01"""
    nodes = {(x.name, x.unit): x for x in load_definition('EHSC').module.current_data if x.request.pdu == b'\x21\x01'}
    for name, unit, position, size, factor, add in (
        ('Engine Coolant Temperature Sensor', '°C', 4, 1, 0.75, -48),
        ('Air Flow Rate from Mass Air Flow Sensor', 'kg/h', 15, 2, 0.03125, 0),
        ('Engine Speed', 'RPM', 31, 2, 1, 0),
        ('Battery Positive Voltage', 'V', 1, 1, 0.10159, 0),
        ('CVVT Valve Duty', '%', 156, 2, 0.001526, 0),
    ):
        node = nodes[name, unit]
        assert (node.offset, node.size) == (1 + position, size)
        raw = 100
        pdu = bytes(node.offset) + raw.to_bytes(size, 'little')
        assert node.decode(pdu).value == pytest.approx(raw * factor + add)


def test_byte_order():
    """Answer of a 2007 Coupe 2.0 (EHSC), ignition on, engine off, shortened to what is checked"""
    pdu = bytearray(163)
    for offset, data in ((2, '77'), (5, '48'), (34, '3505'), (39, '56005600'), (100, 'e33b')):
        pdu[offset:offset + len(data) // 2] = bytes.fromhex(data)
    values = {(x.name, x.unit): x.decode(bytes(pdu)).value for x in load_definition('EHSC').module.current_data}
    assert values['Battery Positive Voltage', 'V'] == pytest.approx(12.1, abs=0.05)  # the adapter measured 12.2
    assert values['Engine Coolant Temperature Sensor', '°C'] == 6
    assert values['Target Idle Speed', 'RPM'] == 1333
    assert values['Oxygen Sensor-Bank1/Sensor1', 'mV'] == pytest.approx(420, abs=1)
    assert values['Idle Speed Control Actuator', '%'] == pytest.approx(23.4, abs=0.1)
    # 1 is msb first, in the same definition as 2
    module = load_definition('EHSC').module
    assert {x.byte_order for x in module.current_data + module.freeze_frame if x.size == 2} == {'big', 'little'}


def test_nodes_sharing_a_byte_are_all_kept():
    names = [x.name for x in load_definition('EHSC').module.current_data]
    assert len(names) == 38
    assert {'Cranking Signal', 'Closed Throttle Position', 'Part Load Status'} <= set(names)


def test_conversions():
    assert ConversionLinear(ConversionType.SIGNED, factor=0.5, add=1, signed=True).apply(b'\xFE') == -2
    field = ConversionBitfieldEnum(bitmask=0x30, width=2, values=['a', 'b', 'c', 'd'])
    assert field.label(field.apply(b'\x20')) == 'c'
    fuel_system = ConversionBitfieldEnum(bitmask=0, width=9, values=['-', 'OPEN LOOP', 'CLSD LOOP'])
    assert fuel_system.label(fuel_system.apply(b'\x02')) == 'CLSD LOOP'


def test_kwp_status():
    assert decode_kwp_dtc_status(0xE0) == ['Present', 'MIL on']
    assert decode_kwp_dtc_status(0x20) == ['Stored'] and decode_kwp_dtc_status(0x40) == ['Pending']


def test_coupe_gk_fl2_is_available():
    vehicle = next(x for x in load_vehicle_list(False) if x.name == 'HD COUPE(GK)')
    systems = vehicle.years['2007']['G 2.0 DOHC']
    eobd = next(x for x in systems if x.name == 'Unleaded EOBD')
    assert eobd.ecu_codes == ['ES1G', 'EHSC']
    assert load_definition('ES1G').module.communication_setup.is_can
    pins = {x: load_definition(x).module.communication_setup.kline_pin for x in ('EHSC', 'ABSK', 'BAGI')}
    assert pins == {'EHSC': 7, 'ABSK': 8, 'BAGI': 12}  # as in the 2005-2008 wiring diagram
    assert load_definition('HLS0').module.communication_setup.kline_pin is None  # the sources disagree
