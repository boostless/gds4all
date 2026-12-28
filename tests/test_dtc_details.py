import pytest

from definitions import load_definition
from dtc_details import SIEMENS_LAYOUT, DetailLayout, decode_detail, decode_readiness, has_readiness, hours
from guided_tests import find_node


def test_layouts_agree_between_the_sources():
    """EHSC has the one from the Hi-Scan firmware, ES1G the one from its own definition"""
    assert load_definition('EHSC').dtc_layout == SIEMENS_LAYOUT == load_definition('ES1G').dtc_layout
    assert load_definition('ABSK').dtc_layout is None and load_definition('BCF1').dtc_layout is None


def test_detail():
    pdu = bytes.fromhex('5701 0301 E0 0000000000 05 00 03E8 0384 03F2')
    detail = decode_detail(pdu, 0x0301, SIEMENS_LAYOUT)
    assert (detail.count, detail.minutes_since, detail.minutes_since_erased) == (5, 60, 660)
    assert decode_detail(pdu, 0x0302, SIEMENS_LAYOUT) is None       # about another code
    wrapped = bytes.fromhex('5701 0301 E0 0000000000 05 00 FFFE FFFF 0002')
    assert decode_detail(wrapped, 0x0301, SIEMENS_LAYOUT).minutes_since == 24
    short = decode_detail(pdu[:6], 0x0301, SIEMENS_LAYOUT)
    assert (short.count, short.minutes_since) == (None, None)
    assert decode_detail(pdu, 0x0301, DetailLayout()).count is None
    assert [hours(x) for x in (0, 54, 60, 150)] == ['0 min', '54 min', '1.0 h', '2.5 h']


def test_readiness():
    result = decode_readiness(bytes.fromhex('4101 82 07 65 04'))
    assert result.mil and result.count == 2 and not result.complete
    assert dict(result.monitors) == {
        'Misfire': True, 'Fuel system': True, 'Components': True, 'Catalytic converter': True, 'Evaporative system': False,
        'Oxygen sensors': True, 'Oxygen sensor heaters': True}
    assert dict(decode_readiness(bytes.fromhex('4101 00 77 00 00')).monitors) == {
        'Misfire': False, 'Fuel system': False, 'Components': False}
    assert decode_readiness(b'\x41\x00\x01\x02\x03\x04') is None and decode_readiness(b'') is None
    assert [has_readiness(load_definition(x).module) for x in ('EHSC', 'ES1G', 'ABSK', 'BCF1', 'IMMA')] == [True, True, False, False, False]


def test_frozen_values_are_not_live():
    module = load_definition('EHSC').module
    assert len(module.freeze_frame) == 7 and len(module.current_data) == 38
    assert not any(x.request and x.request.service == 0x12 for x in module.current_data)
    # the frozen engine speed has the finer scale and was taken for the live one before
    assert find_node(module, 'Engine Speed', ('RPM',)).request.pdu == b'\x21\x01'


@pytest.mark.parametrize('code, frozen', [('EHSC', 7), ('ES1G', 0)])
def test_report(connect, code, frozen):
    connection, ecu = connect(code)
    layout = load_definition(code).dtc_layout
    report = connection.read_dtc_report(layout)
    assert len(report.dtcs) == 3 and set(report.details) == {x.header for x in report.dtcs}
    assert all(x.count == 3 and x.minutes_since % 150 == 0 for x in report.details.values())
    assert len(report.freeze_frame) == frozen and report.readiness.mil and report.readiness.count == 3
    if frozen:
        assert 800 < next(r.value for n, r in report.freeze_frame if n.name == 'Engine Speed') < 900
    connection.clear_dtcs()
    report = connection.read_dtc_report(layout)
    assert not report.dtcs and not report.freeze_frame and not report.readiness.mil


def test_refusals_and_silence_keep_the_codes(connect):
    connection, ecu = connect('EHSC')
    layout, original = load_definition('EHSC').dtc_layout, ecu.answers
    extra = (0x17, 0x12, 0x01)
    ecu.answers = lambda pdu: [bytes([0x7F, pdu[0], 0x11])] if pdu[0] in extra else original(pdu)
    report = connection.read_dtc_report(layout)
    assert len(report.dtcs) == 3 and not report.details and not report.freeze_frame and report.readiness is None
    ecu.answers = lambda pdu: [] if pdu[0] in extra else original(pdu)
    assert len(connection.read_dtc_report(layout).dtcs) == 3


def test_modules_without_details(connect):
    connection, ecu = connect('ABSK')
    report = connection.read_dtc_report(None)
    assert len(report.dtcs) == 3 and report.readiness is None
    assert not [x for x in ecu.requests if x[0] in (0x17, 0x12, 0x01)]
