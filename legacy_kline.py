"""K-line protocols older than KWP2000: ISO 9141-2 with its 5-baud init, and the frames of the
Bosch BCM. gkbus does neither, this adds them on top of its J2534 adapters.

What the modules expect comes from the GDS definitions and from Dante383's analysis of the Hi-Scan
Pro firmware (https://github.com/Dante383/cascade-rs, protocol/). Not confirmed on a car yet: on the 2007
Coupe that was tried nothing answered, see docs/status.md.
"""
import ctypes
import math
import time

from gkbus.channel import KLineTiming
from gkbus.device import ObdPin
from gkbus.device.j2534 import J2534Device, J2534Error, J2534KLineChannel, J2534Message
from gkbus.device.j2534.constants import (
    ISO9141_NO_CHECKSUM, START_OF_MESSAGE, TX_MSG_TYPE, Ioctl, Protocol, Status,
)
from gkbus.device.j2534.library import SByteArray
from gkbus.exceptions import ChannelException, ChannelNotSupportedException, TimeoutException

from frames import BCM_MODULE, BCM_TESTER, ISO9141_HEADER, ISO9141_RESPONSE, checksum

#: J2534-1 connect flag: don't use the L-line (OBD pin 15) for initialization. On the Coupe GK that
#: pin drives a relay in the BCM that switches the K-line between the BCM and the other modules
K_LINE_ONLY = 0x1000

#: the BCM's memory read, session start and session end. 0x51 writes its memory, see bcm_tests
BCM_READ_COMMANDS = frozenset({0x50, 0x52, 0x60})


class KLineOnlyChannel(J2534KLineChannel):
    """gkbus' K-line channel, but leaves the L-line alone. Also reads whole frames, which is the
    only way to find the end of an ISO 9141-2 one: the adapter splits them by the gaps between."""

    def __init__(self, device: J2534Device, protocol: int = Protocol.ISO14230,
                 baudrate: int = 10400, timing: KLineTiming | None = None):
        super().__init__(device, baudrate=baudrate, pin=ObdPin.K_LINE, timing=timing)
        self._wanted_protocol = protocol

    def _connect(self, library, device_id: int) -> None:
        self._channel_id = library.connect(
            device_id, self._wanted_protocol, ISO9141_NO_CHECKSUM | K_LINE_ONLY, self.baudrate)
        self._library, self._protocol = library, self._wanted_protocol
        try:
            self._configure(library, self._channel_id)
        except J2534Error:
            self._disconnect()
            raise

    def five_baud_init(self, address: int) -> bytes:
        """:return: the key bytes
        :raises TimeoutException: nothing answered"""
        library, channel_id = self._open_channel()
        library.clear_rx_buffer(channel_id)
        data = (ctypes.c_ubyte * 1)(address)
        key_bytes = (ctypes.c_ubyte * 8)()
        result = SByteArray(len(key_bytes), key_bytes)
        try:
            library.ioctl(channel_id, Ioctl.FIVE_BAUD_INIT, SByteArray(1, data), result)
        except J2534Error as e:
            if e.status in (Status.ERR_INIT_FAILED, Status.ERR_TIMEOUT, Status.ERR_FAILED, Status.ERR_BUFFER_EMPTY):
                raise TimeoutException('No answer to the 5-baud init at address 0x{:02X}'.format(address)) from e
            raise
        return bytes(key_bytes[:min(result.NumOfBytes, len(key_bytes))])

    def read_frame(self, timeout: float) -> bytes:
        library, channel_id = self._open_channel()
        deadline = time.monotonic() + timeout
        while True:
            remaining = max(math.ceil((deadline - time.monotonic()) * 1000), 0)
            for message in library.read_msgs(channel_id, 1, remaining):
                if message.data and not message.rx_status & (TX_MSG_TYPE | START_OF_MESSAGE):
                    return message.data
            if not remaining:
                raise TimeoutException('No frame arrived')


def open_frame_channel(device, protocol: int, timing: KLineTiming):
    """:raises ChannelNotSupportedException: the adapter can't do it"""
    simulated = getattr(device, 'frame_channel', None)
    if simulated is not None:
        return simulated()
    if not isinstance(device, J2534Device):
        raise ChannelNotSupportedException('This protocol needs a J2534 adapter such as the OpenPort 2.0')
    device.open()
    return KLineOnlyChannel(device, protocol, timing=timing)


class FrameTransport:
    """The part of gkbus' transports EcuConnection uses, for channels that read whole frames"""

    timeout = 1.0
    timing = KLineTiming(p4_min=5)

    def __init__(self, device):
        self.channel = open_frame_channel(device, Protocol.ISO9141, self.timing)

    def open(self) -> None:
        self.channel.open()

    def close(self) -> None:
        self.channel.close()

    def send_pdu(self, pdu: bytes) -> None:
        self.channel.reset_buffers()  # a late answer can't be told from the one to this request
        self.channel.write(self.build_frame(pdu))

    def read_pdu(self, timeout: float | None = None) -> bytes:
        return self.parse_frame(self.channel.read_frame(self.timeout if timeout is None else timeout))

    def build_frame(self, pdu: bytes) -> bytes:
        raise NotImplementedError

    def parse_frame(self, frame: bytes) -> bytes:
        raise NotImplementedError


class Iso9141Transport(FrameTransport):
    def init(self, address: int) -> bytes:
        self.open()
        return self.channel.five_baud_init(address)

    def build_frame(self, pdu: bytes) -> bytes:
        frame = ISO9141_HEADER + pdu
        return frame + bytes([checksum(frame)])

    def parse_frame(self, frame: bytes) -> bytes:
        if len(frame) < 5 or frame[:2] != ISO9141_RESPONSE or checksum(frame[:-1]) != frame[-1]:
            raise ChannelException('Invalid ISO 9141-2 frame: {}'.format(frame.hex(' ')))
        return frame[3:-1]


class BcmTransport(FrameTransport):
    """Reads the memory of the Bosch BCM. Writes are refused unless exactly this one was allowed
    before, so that a mistake elsewhere can't get through to the car."""

    timing = KLineTiming(p3_min=70, p4_min=5)

    def __init__(self, device):
        super().__init__(device)
        self.allowed_writes: frozenset[bytes] = frozenset()

    def build_frame(self, pdu: bytes) -> bytes:
        if pdu[0] not in BCM_READ_COMMANDS and pdu not in self.allowed_writes:
            raise ChannelException('Command 0x{:02X} could change the BCM and is not sent'.format(pdu[0]))
        frame = bytes([len(pdu) + 1, BCM_TESTER]) + pdu
        return frame + bytes([checksum(frame)])

    def parse_frame(self, frame: bytes) -> bytes:
        if len(frame) == 5 and frame[:3] == bytes([3, 0x7F, BCM_TESTER]) and checksum(frame[:-1]) == frame[-1]:
            # 05 EA .. is also a KWP2000 frame without addresses, service EA. This is its refusal
            raise ChannelException('Another module on the K-line answered instead of the BCM, probably the engine ECU')
        if len(frame) < 4 or frame[0] != len(frame) - 2 or frame[1] != BCM_MODULE or checksum(frame[:-1]) != frame[-1]:
            raise ChannelException('Invalid BCM frame: {}'.format(frame.hex(' ')))
        return frame[2:-1]
