"""A module that isn't there: answers like the definition says a real one would.

It sits below the framing, so everything above the adapter is the code used on a car.
The values are made up.
"""
import math
import time

from gkbus.channel import CanChannel, IsoTpLink, KLineChannel
from gkbus.exceptions import ChannelException, TimeoutException

from data_types import ConversionBitfieldEnum, ConversionLinear, Module
from frames import BCM_MODULE, ISO9141_HEADER, ISO9141_RESPONSE, Framing, checksum

#: name: (base, swing, period in seconds) in physical units
SIGNALS = {
    'Engine Speed': (850, 25, 7),
    'Target Idle Speed': (850, 0, 1),
    'Vehicle Speed': (0, 0, 1),
    'Engine Coolant Temperature Sensor': (88, 2, 60),
    'Intake Air Temperature Sensor': (31, 1, 45),
    'Oil Temperature Sensor': (92, 1, 50),
    'Battery Positive Voltage': (13.9, 0.1, 11),
    'Air Flow Rate from Mass Air Flow Sensor': (11, 0.8, 5),
    'Oxygen Sensor-Bank1/Sensor1': (450, 380, 1.6),
    'Oxygen Sensor-Bank1/Sensor2': (640, 40, 9),
    'Throttle Position': (2.8, 0.3, 6),
    'Calculated Load Value': (22, 2, 8),
}


#: fits a 2007 Coupe GK 2.0, the serial number is made up
SIMULATED_VIN = b'KMHHN61DP7U000000'


class SimulatedModule:
    def __init__(self, module: Module):
        self.module = module
        self.started = time.monotonic()
        self.vin = SIMULATED_VIN
        self.memory = {0x0843: 0x55}  # Bosch BCM of a 2.0
        self.requests: list[bytes] = []  # everything received, for tests
        known = [x for x in module.dtcs if x.raw_code]
        self.dtcs = [(x.raw_code, status) for x, status in zip(known[4::max(len(known) // 3, 1)], (0xE0, 0x20, 0x40))]

    @property
    def framing(self) -> Framing:
        return self.module.communication_setup.framing

    def wakes(self, address: int) -> bool:
        """Whether it answers a 5-baud init at this address"""
        return address == self.module.communication_setup.init_addresses[-1]

    def answers(self, pdu: bytes) -> list[bytes]:
        """Everything sent back for a request"""
        return [self.answer(pdu)]

    def answer(self, pdu: bytes) -> bytes:
        self.requests.append(pdu)
        service = pdu[0]
        if self.framing == Framing.BCM:
            return self._bcm(pdu)
        positive = bytes([(service + 0x40) & 0xFF])
        if pdu == b'\x1A\x8D':
            return b'\x5A\x8DSIM-005104   '  # a software version the ignition test knows
        readout = self.module.dtc_readout
        if readout and any(x.request.pdu == pdu for x in readout.requests):
            return self._dtcs(positive, service)
        if any(x.request.pdu == pdu for x in self.module.clear_requests):
            self.dtcs = []
            return positive + pdu[1:3]
        nodes = [x for x in self.module.current_data if x.request and x.request.pdu == pdu]
        if nodes:
            return self._current_data(positive + pdu[1:2], nodes)
        if service in (0x12, 0x17) and not self.dtcs:
            return bytes([0x7F, service, 0x12])
        nodes = [x for x in self.module.freeze_frame if x.request.pdu == pdu]
        if nodes:
            return self._current_data(positive + pdu[1:2], nodes)
        if service == 0x17 and len(pdu) == 3:
            status = dict(self.dtcs).get(int.from_bytes(pdu[1:3], 'big'), 0)
            stamps = b''.join(x.to_bytes(2, 'big') for x in (1200 - 25 * (pdu[2] % 7 + 1), 700, 1200))
            return b'\x57\x01' + pdu[1:3] + bytes([status]) + bytes(5) + bytes([3, 0]) + stamps
        if pdu == b'\x01\x01':
            return b'\x41\x01' + bytes([0x80 | len(self.dtcs) if self.dtcs else 0, 0x07, 0x65, 0x04 if self.dtcs else 0x25])
        information = [x for x in self.module.information if x.node.request.pdu == pdu]
        if information:
            size = max(x.offset + x.size for x in information)
            text = 'SIM{}{:02X}'.format(self.module.system_id or '', pdu[-1]).encode('ascii', 'replace')
            return (positive + pdu[1:2] + text).ljust(size, b' ')
        if service == 0x23 and len(pdu) == 5:
            wobble = 12 * math.sin(time.monotonic() + pdu[3])
            return b'\x63' + round(330 + wobble).to_bytes(pdu[4], 'big')
        if service == 0x81:
            return b'\xC1\xEF\x8F'
        if pdu == b'\x1A\x90' and self.vin:
            return b'\x5A\x90' + self.vin
        if service in (0x10, 0x30, 0x31, 0x32):
            return positive + pdu[1:2]
        if service in (0x20, 0x3E, 0x82):
            return positive
        return bytes([0x7F, service, 0x11])

    def _bcm(self, pdu: bytes) -> bytes:
        if pdu[0] == 0x51:
            self.memory[int.from_bytes(pdu[1:3], 'big')] = pdu[3]
        if pdu[0] != 0x50:
            return bytes([pdu[0] + 1])
        address = int.from_bytes(pdu[1:3], 'big')
        nodes = [x for x in self.module.current_data if x.request and x.request.pdu == pdu]
        answer = self._current_data(b'\x56' + pdu[1:3], nodes) if nodes \
            else b'\x56' + pdu[1:3] + bytes([self.memory.get(address, 0)])
        value, mask = self.memory.get(address + 1, 0), self.memory.get(address + 2, 0)
        return answer[:3] + bytes([answer[3] & ~mask | value & mask]) + answer[4:]

    def _dtcs(self, positive: bytes, service: int) -> bytes:
        readout = self.module.dtc_readout
        records = b''.join(
            code.to_bytes(readout.code_size, 'big') + bytes([status]).ljust(readout.status_size, b'\0')[:readout.status_size]
            for code, status in self.dtcs)
        if service in (0x13, 0x18) and self.framing != Framing.ISO9141:
            return positive + bytes([len(self.dtcs)]) + records
        offset = max(readout.start_position - 1 - readout.requests[0].header_size, 1)
        return positive.ljust(offset, b'\0') + records

    def _current_data(self, header: bytes, nodes) -> bytes:
        data = bytearray(max(x.offset + x.size for x in nodes))
        now = time.monotonic() - self.started
        for node in sorted(nodes, key=lambda x: x.name in SIGNALS):  # known ones win where values overlap
            conversion, limit = node.conversion, 256 ** node.size - 1
            if isinstance(conversion, ConversionBitfieldEnum):
                raw = int.from_bytes(data[node.offset:node.offset + node.size], node.byte_order)
                if conversion.one_hot:
                    raw = 2
                elif node.name in ('Main Relay', 'Fuel Pump Run Status', 'Ignition Voltage', 'Fuel System Status'):
                    raw |= conversion.bitmask & limit
            elif node.name in SIGNALS and isinstance(conversion, ConversionLinear) and conversion.factor and node.unit != 'mV' \
                    or node.name.startswith('Oxygen Sensor-') and isinstance(conversion, ConversionLinear) and conversion.factor:
                base, swing, period = SIGNALS.get(node.name, (450, 100, 3))
                value = base + swing * math.sin(2 * math.pi * now / period)
                raw = min(max(round((value + conversion.add) / conversion.factor), 0), limit)
            else:
                raw = limit // 3
            data[node.offset:node.offset + node.size] = raw.to_bytes(node.size, node.byte_order)
        header = header[:min(x.offset for x in nodes)]
        data[:len(header)] = header
        return bytes(data)


class SimulatedKLineChannel(KLineChannel):
    """Raw K-line bytes, answered with the header style the module was asked with."""

    def __init__(self, ecu: SimulatedModule):
        super().__init__()
        self.ecu = ecu
        self._opened = False
        self._buffer = b''

    def open(self) -> None:
        self._opened = True

    def is_open(self) -> bool:
        return self._opened

    def close(self) -> None:
        self._opened = False

    def set_baudrate(self, baudrate: int) -> None:
        self.baudrate = baudrate

    def reset_buffers(self) -> None:
        self._buffer = b''

    def write(self, data: bytes) -> int:
        self._buffer += self._respond(data)
        return len(data)

    def read(self, size: int, timeout: float) -> bytes:
        if len(self._buffer) < size:
            raise TimeoutException('simulated timeout')
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def fast_init(self, payload: bytes) -> bytes:
        return self._respond(payload)

    def _respond(self, frame: bytes) -> bytes:
        setup = self.ecu.module.communication_setup
        separate_length = frame[0] == 0x80
        size = frame[3] if separate_length else frame[0] & 0x3F
        start = 4 if separate_length else 3
        if len(frame) != start + size + 1 or sum(frame[:-1]) & 0xFF != frame[-1] or frame[1] != setup.tx_id:
            return b''
        return b''.join(self._frame(frame, separate_length, x) for x in self.ecu.answers(frame[start:-1]))

    @staticmethod
    def _frame(frame: bytes, separate_length: bool, pdu: bytes) -> bytes:
        time.sleep(0.02 + len(pdu) / 1040)
        if separate_length or len(pdu) > 0x3F:
            response = bytes([0x80, frame[2], frame[1], len(pdu)]) + pdu
        else:
            response = bytes([0x80 | len(pdu), frame[2], frame[1]]) + pdu
        return response + bytes([sum(response) & 0xFF])


class SimulatedFrameChannel:
    """Whole ISO 9141-2 or BCM frames, see legacy_kline.KLineOnlyChannel"""

    def __init__(self, ecu: SimulatedModule):
        self.ecu, self._opened, self._awake, self._frames = ecu, False, False, []

    def open(self) -> None:
        self._opened = True

    def is_open(self) -> bool:
        return self._opened

    def close(self) -> None:
        self._opened = self._awake = False

    def reset_buffers(self) -> None:
        self._frames = []

    def five_baud_init(self, address: int) -> bytes:
        if not self.ecu.wakes(address):
            raise TimeoutException('simulated timeout')
        self._awake = True
        return b'\x08\x08'

    def write(self, frame: bytes) -> int:
        time.sleep(0.03)
        if checksum(frame[:-1]) != frame[-1]:
            return len(frame)
        if self.ecu.framing == Framing.BCM:
            for answer in self.ecu.answers(frame[2:-1]):
                self._add(bytes([len(answer) + 1, BCM_MODULE]) + answer)
        elif self._awake and frame[:3] == ISO9141_HEADER:
            header = ISO9141_RESPONSE + bytes([self.ecu.module.communication_setup.init_addresses[-1]])
            for answer in self.ecu.answers(frame[3:-1]):
                size = 7 if answer[0] == 0x43 else len(answer)  # three codes per frame
                for start in range(1, max(len(answer), 2), size - 1 or 1):
                    self._add(header + answer[:1] + answer[start:start + size - 1].ljust(size - 1, b'\0'))
        return len(frame)

    def _add(self, frame: bytes) -> None:
        self._frames.append(frame + bytes([checksum(frame)]))

    def read_frame(self, timeout: float) -> bytes:
        if not self._frames:
            raise TimeoutException('simulated timeout')
        return self._frames.pop(0)


class _Link(IsoTpLink):
    def __init__(self, ecu: SimulatedModule, tx_id: int, rx_id: int):
        super().__init__(tx_id, rx_id)
        self.ecu, self._opened, self._answers = ecu, False, []

    def open(self) -> None:
        self._opened = True

    def is_open(self) -> bool:
        return self._opened

    def close(self) -> None:
        self._opened = False

    def send(self, data: bytes, timeout: float) -> None:
        if self.tx_id == self.ecu.module.communication_setup.tx_id:
            self._answers.extend(self.ecu.answers(bytes(data)))

    def recv(self, timeout: float) -> bytes:
        time.sleep(0.01)
        if not self._answers:
            raise TimeoutException('simulated timeout')
        return self._answers.pop(0)


class SimulatedCanChannel(CanChannel):
    def __init__(self, ecu: SimulatedModule):
        super().__init__()
        self.ecu, self._opened = ecu, False

    def open(self) -> None:
        self._opened = True

    def is_open(self) -> bool:
        return self._opened

    def close(self) -> None:
        self._opened = False

    def send(self, frame) -> None:
        raise ChannelException('The simulator only does ISO-TP')

    def recv(self, timeout: float):
        raise ChannelException('The simulator only does ISO-TP')

    def isotp(self, tx_id: int, rx_id: int, params=None) -> IsoTpLink:
        return _Link(self.ecu, tx_id, rx_id)


class SimulatedDevice:
    """Stands in for a gkbus device"""

    simulated = True    # no car that could be harmed

    def __init__(self):
        self.ecu: SimulatedModule | None = None
        self._ecus: dict[str, SimulatedModule] = {}
        self.grounded: set[int] = set()

    def attach_module(self, module: Module) -> None:
        self.ecu = self._ecus.setdefault(module.system_id, SimulatedModule(module))
        self.ecu.module = module

    def kline(self, baudrate: int = 10400) -> SimulatedKLineChannel:
        return SimulatedKLineChannel(self.ecu)

    def canbus(self) -> SimulatedCanChannel:
        return SimulatedCanChannel(self.ecu)

    def frame_channel(self) -> SimulatedFrameChannel:
        return SimulatedFrameChannel(self.ecu)

    def ground_pin(self, pin: int) -> bool:
        self.grounded.add(int(pin))
        return True

    def release_pin(self, pin: int) -> None:
        self.grounded.discard(int(pin))

    def open(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def battery_voltage(self) -> float:
        return 13.8

    def description(self) -> str:
        return 'Simulator'
