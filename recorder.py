"""Recording what a car says to a file, and playing it back later as if the car were connected.

A recording is a text file with one JSON object per line. The serial number in a VIN is blanked
out, so that the file can be passed on.
"""
import json
import logging
import re
import threading
import time
from collections.abc import Iterable

from data_types import Module
from simulator import SimulatedDevice, SimulatedModule
from version import __version__

FORMAT = 1
_VIN = re.compile(rb'K[MN][A-HJ-NPR-Z0-9]{15}|(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])')
#: the byte dumps of these repeat the traffic, VIN included
_NOISY = ('K-Line sending', 'K-Line trying', 'K-Line success')


def hide_serial(data: bytes) -> bytes:
    """Zero the last six digits of a VIN, the part that names one car"""
    return _VIN.sub(lambda m: m.group()[:-6] + b'000000', data)


def module_key(module: Module) -> str:
    framing = module.communication_setup.framing
    return '{}/{}'.format(module.system_id, framing.value if framing else '-')


class Recorder(logging.Handler):
    """Also a log handler, to keep the adapter driver's own words about failures"""

    def __init__(self, path: str, vehicle: str):
        super().__init__(logging.DEBUG)
        self._write_lock = threading.Lock()
        self._start = time.monotonic()
        self._file = open(path, 'w', encoding='utf-8')
        self.write('header', format=FORMAT, version=__version__, vehicle=vehicle,
                   date=time.strftime('%Y-%m-%d %H:%M:%S'))
        self._loggers = [(x, x.level) for x in map(logging.getLogger, ('gkbus', 'connection', 'vehicle_id'))]
        for log, _ in self._loggers:
            log.addHandler(self)
            log.setLevel(logging.DEBUG)

    def write(self, kind: str, **values) -> None:
        line = json.dumps({'t': round(time.monotonic() - self._start, 3), 'kind': kind, **values}, ensure_ascii=False)
        with self._write_lock:
            if not self._file.closed:
                self._file.write(line + '\n')
                self._file.flush()  # keep what there is if the program or the computer goes down

    def traffic(self, module: Module, direction: str, pdu: bytes) -> None:
        self.write('traffic', module=module_key(module), dir=direction, data=hide_serial(pdu).hex())

    def step(self, name: str, result: str) -> None:
        self.write('step', name=name, result=hide_serial(result.encode()).decode())

    def emit(self, record: logging.LogRecord) -> None:
        text = record.getMessage()
        if not text.startswith(_NOISY):
            self.write('log', logger=record.name, level=record.levelname, text=text)

    def finish(self) -> None:
        for log, level in self._loggers:
            log.removeHandler(self)
            log.setLevel(level)
        with self._write_lock:
            self._file.close()


class ReplayModule(SimulatedModule):
    """Gives the recorded answers. Repeated requests get them in the order they were recorded"""

    def __init__(self, module: Module, answers: dict[bytes, list[list[bytes]]]):
        super().__init__(module)
        self.recorded = answers
        self._next: dict[bytes, int] = {}
        self.answered = any(x for entry in answers.values() for x in entry)

    def wakes(self, address: int) -> bool:
        return self.answered

    def answers(self, pdu: bytes) -> list[bytes]:
        self.requests.append(pdu)
        entry = self.recorded.get(pdu)
        if entry is None:
            # not recorded. A refusal keeps the connection up, silence would look like losing it
            return [bytes([0x7F, pdu[0], 0x11])] if self.answered else []
        index = self._next.get(pdu, 0)
        self._next[pdu] = (index + 1) % len(entry)
        return entry[index]


class ReplayDevice(SimulatedDevice):
    simulated = False   # its answers are those of a real car, so it is treated like one

    def __init__(self, path: str):
        """:raises ValueError: not a recording"""
        super().__init__()
        self.header, self._answers, voltage = read_recording(path)
        self.battery_voltage = (lambda: voltage) if voltage else None

    def attach_module(self, module: Module) -> None:
        key = module_key(module)
        if key not in self._ecus:
            self._ecus[key] = ReplayModule(module, self._answers.get(key, {}))
        self.ecu = self._ecus[key]

    def description(self) -> str:
        return 'recording of {}'.format(self.header.get('date', 'unknown date'))


def _lines(path: str) -> Iterable[dict]:
    with open(path, encoding='utf-8') as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError as e:
                if line.endswith('\n'):
                    raise ValueError('This is not a gds4all recording') from e
                # the last line was cut off, the rest is fine


def read_recording(path: str) -> tuple[dict, dict[str, dict[bytes, list[list[bytes]]]], float | None]:
    """:return: header, {module: {request: [responses each time it was sent]}}, battery voltage"""
    header, answers, voltage, pending = None, {}, None, {}
    try:
        for event in _lines(path):
            if header is None:
                if event.get('kind') != 'header' or event.get('format') != FORMAT:
                    raise ValueError('This is not a gds4all recording')
                header = event
            elif event['kind'] == 'battery':
                voltage = event['volts']
            elif event['kind'] == 'traffic':
                data = bytes.fromhex(event['data'])
                if event['dir'] == 'TX':
                    pending[event['module']] = []
                    answers.setdefault(event['module'], {}).setdefault(data, []).append(pending[event['module']])
                elif event['module'] in pending:
                    pending[event['module']].append(data)
    except (KeyError, TypeError, AttributeError, UnicodeDecodeError) as e:
        raise ValueError('This is not a gds4all recording') from e
    if header is None:
        raise ValueError('This is not a gds4all recording')
    return header, answers, voltage
