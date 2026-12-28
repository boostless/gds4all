"""A module that isn't there: answers like the definition says a real one would.

It sits below the framing, so everything above the adapter is the code used on a car.
The values are made up.
"""
import math
import time

from gkbus.channel import CanChannel, IsoTpLink, KLineChannel
from gkbus.exceptions import ChannelException, TimeoutException

from data_types import ConversionBitfieldEnum, ConversionLinear, Module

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


class SimulatedModule:
    def __init__(self, module: Module):
        self.module = module
        self.started = time.monotonic()
        self.requests: list[bytes] = []  # everything received, for tests
        known = [x for x in module.dtcs if x.raw_code]
        self.dtcs = [(x.raw_code, status) for x, status in zip(known[4::max(len(known) // 3, 1)], (0xE0, 0x20, 0x40))]

    def answer(self, pdu: bytes) -> bytes:
        self.requests.append(pdu)
        service = pdu[0]
        positive = bytes([(service + 0x40) & 0xFF])
        readout = self.module.dtc_readout
        if readout and any(x.request.pdu == pdu for x in readout.requests):
            return self._dtcs(positive, service)
        if any(x.request.pdu == pdu for x in self.module.clear_requests):
            self.dtcs = []
            return positive + pdu[1:3]
        nodes = [x for x in self.module.current_data if x.request and x.request.pdu == pdu]
        if nodes:
            return self._current_data(positive + pdu[1:2], nodes)
        information = [x for x in self.module.information if x.node.request.pdu == pdu]
        if information:
            size = max(x.offset + x.size for x in information)
            text = 'SIM{}{:02X}'.format(self.module.system_id or '', pdu[-1]).encode('ascii', 'replace')
            return (positive + pdu[1:2] + text).ljust(size, b' ')
        if service == 0x81:
            return b'\xC1\xEF\x8F'
        if service in (0x10, 0x30, 0x31, 0x32):
            return positive + pdu[1:2]
        if service in (0x20, 0x3E, 0x82):
            return positive
        return bytes([0x7F, service, 0x11])

    def _dtcs(self, positive: bytes, service: int) -> bytes:
        readout = self.module.dtc_readout
        records = b''.join(
            code.to_bytes(readout.code_size, 'big') + bytes([status]).ljust(readout.status_size, b'\0')[:readout.status_size]
            for code, status in self.dtcs)
        if service in (0x13, 0x18):
            return positive + bytes([len(self.dtcs)]) + records
        offset = max(readout.start_position - 1 - readout.requests[0].header_size, 1)
        return positive.ljust(offset, b'\0') + records

    def _current_data(self, header: bytes, nodes) -> bytes:
        data = bytearray(max(x.offset + x.size for x in nodes))
        now = time.monotonic() - self.started
        for node in sorted(nodes, key=lambda x: x.name in SIGNALS):  # known ones win where values overlap
            conversion, limit = node.conversion, 256 ** node.size - 1
            if isinstance(conversion, ConversionBitfieldEnum):
                raw = int.from_bytes(data[node.offset:node.offset + node.size], 'big')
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
            data[node.offset:node.offset + node.size] = raw.to_bytes(node.size, 'big')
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
        pdu = self.ecu.answer(frame[start:-1])
        time.sleep(0.02 + len(pdu) / 1040)
        if separate_length or len(pdu) > 0x3F:
            response = bytes([0x80, frame[2], frame[1], len(pdu)]) + pdu
        else:
            response = bytes([0x80 | len(pdu), frame[2], frame[1]]) + pdu
        return response + bytes([sum(response) & 0xFF])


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
            self._answers.append(self.ecu.answer(bytes(data)))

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

    def __init__(self):
        self.ecu: SimulatedModule | None = None
        self._ecus: dict[str, SimulatedModule] = {}

    def attach_module(self, module: Module) -> None:
        self.ecu = self._ecus.setdefault(module.system_id, SimulatedModule(module))
        self.ecu.module = module

    def kline(self, baudrate: int = 10400) -> SimulatedKLineChannel:
        return SimulatedKLineChannel(self.ecu)

    def canbus(self) -> SimulatedCanChannel:
        return SimulatedCanChannel(self.ecu)

    def open(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def battery_voltage(self) -> float:
        return 13.8

    def description(self) -> str:
        return 'Simulator'
