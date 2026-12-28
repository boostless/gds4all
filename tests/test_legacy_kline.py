"""ISO 9141-2 and the Bosch BCM"""
import ctypes

import pytest
from gkbus.channel import KLineTiming
from gkbus.device.j2534 import J2534Device, J2534Message
from gkbus.device.j2534.constants import START_OF_MESSAGE, TX_MSG_TYPE, Ioctl, Protocol, Status
from gkbus.device.j2534.library import SByteArray, error_for
from gkbus.exceptions import ChannelException, ChannelNotSupportedException, TimeoutException

from connection import EcuConnection, NoResponseError
from definitions import load_definition
from legacy_kline import BcmTransport, Iso9141Transport, KLineOnlyChannel, open_frame_channel
from simulator import SimulatedDevice


def test_more_codes_than_fit_in_a_frame(connect):
    connection, ecu = connect('ABS9')
    known = [x.raw_code for x in connection.module.dtcs if x.raw_code][:7]
    ecu.dtcs = [(x, 0) for x in known]
    assert [x.raw_code for x in connection.read_dtcs()] == known


def test_every_init_address_is_tried(connect):
    module = load_definition('ABS9').module
    original, module.communication_setup.init_addresses = module.communication_setup.init_addresses, [0x30, 0x32]
    try:
        assert connect('ABS9')[0].read_dtcs()  # the simulator only answers the last one
    finally:
        module.communication_setup.init_addresses = original


def test_bcm_grounds_pin_15_only_while_connected():
    device = SimulatedDevice()
    connection = EcuConnection(load_definition('BCF1').module, device=device)
    connection.connect()
    assert device.grounded == {15}
    connection.disconnect()
    assert device.grounded == set()


def test_bcm_without_the_grounded_pin():
    device = SimulatedDevice()
    connection = EcuConnection(load_definition('BCF1').module, device=device)
    create = device.frame_channel

    def channel():
        result = create()
        if device.grounded:
            result.write = len
        return result
    device.frame_channel = channel
    connection.connect()
    assert device.grounded == set()
    connection.disconnect()

    device.frame_channel = lambda: _silent(create())
    with pytest.raises(NoResponseError):
        connection.connect()
    assert device.grounded == set()


def _silent(channel):
    channel.write = len
    return channel


def test_bcm_is_never_written_to(connect):
    connection, ecu = connect('BCF1')
    before = len(ecu.requests)
    with pytest.raises(NoResponseError, match='not sent'):
        connection.execute(b'\x51\xFF\x20\x02')
    assert len(ecu.requests) == before


def test_frames():
    device = SimulatedDevice()
    device.attach_module(load_definition('ABS9').module)
    iso, bcm = Iso9141Transport(device), BcmTransport(device)
    assert iso.build_frame(b'\xB1\x0E').hex() == '686af1b10e82'
    assert bcm.build_frame(b'\x52\x23\x45\x00').hex() == '05ea52234500a9'
    assert iso.parse_frame(bytes.fromhex('486B32F10E01020304') + b'\xEE').hex() == 'f10e01020304'
    with pytest.raises(ChannelException, match='instead of the BCM'):
        bcm.parse_frame(bytes.fromhex('037fea117d'))  # what a 2007 Coupe sent
    for transport in (iso, bcm):
        with pytest.raises(ChannelException):
            transport.parse_frame(b'\x48\x6B\x32\xF1\x00')


def test_multi_step_actuation(connect):
    """The session has to be opened first, then the output is switched"""
    connection, ecu = connect('ABH1G0')
    test = next(x for x in connection.module.actuation_tests if x.runnable and len(x.start_requests) == 2)
    connection.start_actuation(test)
    connection.stop_actuation(test)
    assert [x[0] for x in ecu.requests[-4:]] == [0x10, 0x30, 0x30, 0x20]


class FakeLibrary:
    """Records what would go to the adapter's driver"""

    def __init__(self):
        self.connects, self.sent, self.incoming, self.answer = [], [], [], b'\x08\x08'

    def connect(self, device_id, protocol, flags, baudrate):
        self.connects.append((protocol, flags, baudrate))
        return 1

    def ioctl(self, channel_id, ioctl_id, data_in=None, data_out=None):
        assert ioctl_id == Ioctl.FIVE_BAUD_INIT and isinstance(data_in, SByteArray) and data_in.NumOfBytes == 1
        self.address = data_in.BytePtr[0]
        if self.answer is None:
            raise error_for('PassThruIoctl', Status.ERR_INIT_FAILED)
        ctypes.memmove(data_out.BytePtr, self.answer, len(self.answer))
        data_out.NumOfBytes = len(self.answer)

    def read_msgs(self, channel_id, count, timeout_ms):
        return [self.incoming.pop(0)] if self.incoming else []

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


@pytest.fixture
def j2534(monkeypatch):
    library = FakeLibrary()
    device = J2534Device.__new__(J2534Device)
    monkeypatch.setattr(device, 'handle', lambda: (library, 1), raising=False)
    channel = KLineOnlyChannel(device, Protocol.ISO9141, timing=KLineTiming(p4_min=5))
    channel.open()
    return channel, library


def test_j2534_leaves_the_l_line_alone(j2534):
    _, library = j2534
    assert library.connects == [(Protocol.ISO9141, 0x1200, 10400)]


def test_j2534_five_baud_init(j2534):
    channel, library = j2534
    assert channel.five_baud_init(0x30) == b'\x08\x08' and library.address == 0x30
    library.answer = None
    with pytest.raises(TimeoutException):
        channel.five_baud_init(0x30)


def test_j2534_reads_whole_frames(j2534):
    channel, library = j2534
    library.incoming = [
        J2534Message(3, b'\x68', rx_status=TX_MSG_TYPE), J2534Message(3, b'', rx_status=START_OF_MESSAGE),
        J2534Message(3, b'\x48\x6B\x32'), J2534Message(3, b'\x48\x6B\x33')]
    assert channel.read_frame(0.1) == b'\x48\x6B\x32'
    assert channel.read_frame(0.1) == b'\x48\x6B\x33'
    with pytest.raises(TimeoutException):
        channel.read_frame(0.01)


def test_other_adapters_are_refused():
    with pytest.raises(ChannelNotSupportedException):
        open_frame_channel(object(), Protocol.ISO9141, KLineTiming())
