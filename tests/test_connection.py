import pytest
from gkbus.exceptions import TimeoutException

from connection import Aborted, EcuConnection, NegativeResponseError, NoResponseError
from definitions import load_definition
from simulator import SimulatedDevice
from special_functions import EXIT_STEP, run_step

MODULES = ['EHSC', 'ES1G', 'ABSK', 'BAGI', 'ABS9', 'BAG5']  # K-line, CAN, K-line with a separate length byte, ISO 9141-2


@pytest.mark.parametrize('code', MODULES)
def test_read_and_clear_dtcs(connect, code):
    connection, ecu = connect(code)
    codes = [x.raw_code for x in connection.read_dtcs()]
    assert codes == [x[0] for x in ecu.dtcs] and codes
    assert all(x.header in {d.header for d in connection.module.dtcs} for x in connection.read_dtcs())
    connection.clear_dtcs()
    assert connection.read_dtcs() == []


def test_dtc_status_is_kept(connect):
    connection, _ = connect('EHSC')
    assert [x.status for x in connection.read_dtcs()] == [0xE0, 0x20, 0x40]


@pytest.mark.parametrize('code', [*MODULES, 'BCF1', 'BCM0'])
def test_current_data(connect, code):
    connection, _ = connect(code)
    nodes = connection.module.current_data
    readings = connection.read_current_data(nodes)
    assert readings and all(readings.values())


def test_kline_frames(connect):
    connection, _ = connect('ABSK')
    connection.transport.length_byte = True
    assert connection.transport.build_payload(b'\x3E').hex() == '8028f1013ed8'
    connection.transport.length_byte = False
    assert connection.transport.build_payload(b'\x3E').hex() == '8128f13ed8'


def test_actuation(connect):
    connection, ecu = connect('EHSC')
    test = next(x for x in connection.module.actuation_tests if x.name == 'Fuel Pump Relay')
    assert 'engine off' in connection.check_actuation_conditions(test)  # the simulated engine idles
    connection.start_actuation(test)
    connection.stop_actuation(test)
    assert [x.hex() for x in ecu.requests[-2:]] == ['301207ff', '30120700']


def test_special_function(connect):
    connection, ecu = connect('EHSC')
    function = next(x for x in load_definition('EHSC').functions if x.name == 'Resetting Adaptive Values')
    assert function.blocked_reason is None
    step = next(x for x in function.steps.values() if x.requests)
    assert 'completed' in function.steps[run_step(connection, step)].text
    assert ecu.requests[-1].hex() == '305004'
    ecu.answer = lambda pdu: bytes([0x7F, pdu[0], 0x22])
    assert 'Failure' in function.steps[run_step(connection, step)].text


def test_immobilizer_functions_are_blocked():
    functions = load_definition('CI02').functions
    assert functions and all(x.blocked_reason for x in functions)


def test_negative_pending_and_stray_responses(connect):
    connection, ecu = connect('ES1G')
    link = connection.transport._link
    ecu.answer = lambda pdu: b'\x7F\x21\x78'
    link._answers = [b'\x7E', b'\x7F\x21\x78']
    original = link.send
    link.send = lambda data, timeout: (original(data, timeout), link._answers.append(b'\x61\x01\x05'))
    assert connection.execute(b'\x21\x01') == b'\x61\x01\x05'
    link.send, ecu.answer = original, lambda pdu: b'\x7F\x21\x31'
    with pytest.raises(NegativeResponseError) as e:
        connection.execute(b'\x21\x01')
    assert e.value.code == 0x31


def test_only_reads_are_repeated(connect):
    connection, _ = connect('EHSC')
    sent = []
    channel = connection.transport.channel
    channel.write = sent.append

    def timeout(size, timeout):
        raise TimeoutException
    channel.read = timeout
    for pdu, times in ((b'\x21\x01', 2), (b'\x30\x12\x07\xFF', 1)):
        sent.clear()
        with pytest.raises(NoResponseError):
            connection.execute(pdu)
        assert len(sent) == times


def test_silent_module():
    device = SimulatedDevice()
    connection = EcuConnection(load_definition('EHSC').module, device=device)
    attach = device.attach_module

    def silent(module):
        attach(module)
        module_channel = device.kline
        device.kline = lambda baudrate: _mute(module_channel(baudrate))
    device.attach_module = silent
    with pytest.raises(NoResponseError):
        connection.connect()
    assert not connection.connected


def _mute(channel):
    channel._respond = lambda frame: b''
    return channel


def test_exit_step_is_not_a_real_step():
    assert all(EXIT_STEP not in x.steps for x in load_definition('EHSC').functions)


@pytest.mark.parametrize('code', ['EHSC', 'IMMA'])
def test_kline_session_is_ended(connect, code):
    """IMMA has no request for it. Left open, the ECU answered requests meant for the BCM"""
    connection, ecu = connect(code)
    connection.disconnect()
    assert ecu.requests[-1] == b'\x82' and ecu.requests.count(b'\x82') == 1


def test_abort_still_ends_the_session(connect):
    connection, ecu = connect('EHSC')
    connection.cancelled = lambda: True
    with pytest.raises(Aborted):
        connection.read_dtcs()
    connection.disconnect()
    assert ecu.requests[-1] == b'\x82'
