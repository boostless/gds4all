"""The thread that owns the adapter. The UI never touches the bus itself."""
import logging
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

from gkbus.device import find_device
from gkbus.exceptions import GkbusException
from PySide6.QtCore import QObject, Signal

from car_test import run_car_test
from connection import Aborted, DiagnosticError, EcuConnection
from data_types import ActuationTestNode, CurrentDataNode, Module
from definitions import bcm_variants
from frames import Framing
from recorder import Recorder, ReplayDevice
from simulator import SimulatedDevice
from vehicle_id import identify

logger = logging.getLogger(__name__)

SIMULATOR = 'simulator'
REPLAY = 'replay:'       # followed by the path of a recording
KEEPALIVE_AFTER = 1.5   # seconds without traffic, modules drop the session after about 5
VOLTAGE_INTERVAL = 5.0
LOST_AFTER = 3          # failed exchanges in a row


class Failure(str):
    """What went wrong, in words"""
    adapter: bool   # it was the adapter, not the car
    aborted: bool   # the user wanted it

    def __new__(cls, text: str, adapter: bool, aborted: bool = False) -> 'Failure':
        failure = super().__new__(cls, text)
        failure.adapter, failure.aborted = adapter, aborted
        return failure


class AdapterError(DiagnosticError):
    """The cable, not the car"""


def _adapter_problem(error: GkbusException) -> str:
    text = str(error)
    if 'NOT_CONNECTED' in text:
        return 'The adapter was not found. Plug it into the computer and press Refresh.\n\n{}'.format(text)
    if 'IN_USE' in text:
        return 'Another program is using the adapter. Close it and try again.\n\n{}'.format(text)
    return 'The adapter could not be opened.\n\n{}'.format(text)


class Engine(QObject):
    connected = Signal(object, str)        # Definition, adapter description
    disconnected = Signal(str)             # reason, empty if asked for
    busy = Signal(str)                     # what it is doing, empty when done
    progress = Signal(int, int)            # steps done and in all, of what is running
    traffic = Signal(float, str, str, str) # time, module, direction, hex
    readings = Signal(float, object)       # time, {id(node): Reading | None}
    voltage = Signal(float)
    actuation = Signal(object, str)        # test or None, a remark or why it ended
    exclusive = Signal(str)                # name of a long job nothing else may run beside, empty when it is over
    _deliver = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self._jobs: queue.Queue = queue.Queue()
        self._deliver.connect(lambda callback, value: callback(value))
        self._connection: EcuConnection | None = None
        self._device = None
        self._port = ''
        self._live: list[CurrentDataNode] = []
        self._live_owner = None
        self._recorder: Recorder | None = None
        self._test: ActuationTestNode | None = None
        self._test_deadline = self._test_repeat = 0.0
        self._failures = 0
        self._last_voltage = 0.0
        self._quit = False
        self.bcm_lock = ''              # why the tests of the connected BCM are locked, empty if they aren't
        self.cancel = threading.Event()  # checked by long jobs
        self._thread = threading.Thread(target=self._run, name='diagnostics', daemon=True)
        self._thread.start()

    # called by the UI

    def submit(
        self, label: str, work: Callable[[], Any],
        done: Callable[[Any], None] | None = None, failed: Callable[[str], None] | None = None,
    ) -> None:
        """Run `work` on the bus thread, then `done(result)` or `failed(message)` on the UI thread"""
        self._jobs.put((label, work, done, failed))

    def _submit_exclusive(self, name: str, work: Callable[[], Any], done, failed) -> None:
        def finish(callback):
            def run(value) -> None:
                self.exclusive.emit('')
                callback(value)
            return run
        self.cancel.clear()
        self.exclusive.emit(name)
        self.submit(name, work, finish(done), finish(failed))

    def connect_module(self, candidates: list, port: str, done, failed) -> None:
        """Connect to the first of the definitions that answers"""
        self.cancel.clear()
        self.submit('Connecting', lambda: self._connect(candidates, port), done, failed)

    def disconnect_module(self) -> None:
        self.submit('Disconnecting', lambda: self._close(''))

    def with_connection(self, label: str, work: Callable[[EcuConnection], Any], done=None, failed=None) -> None:
        def job() -> Any:
            if self._connection is None:
                raise DiagnosticError('Not connected')
            return work(self._connection)
        self.submit(label, job, done, failed)

    def set_live(self, owner, nodes: list[CurrentDataNode]) -> None:
        """Poll these until told otherwise. One page at a time can: `stop()` is called on the previous one.
        An empty list is ignored if another page has taken over since."""
        previous = self._live_owner
        if nodes and previous not in (None, owner):
            self._live_owner = owner
            previous.stop()
        elif not nodes and previous is not owner:
            return
        self._live_owner = owner if nodes else None
        self._live = list(nodes)

    def start_test(self, test: ActuationTestNode, seconds: float, failed: Callable[[str], None]) -> None:
        self.with_connection('Starting {}'.format(test.name), lambda c: self._start_test(c, test, seconds), None, failed)

    def stop_test(self) -> None:
        self.submit('Stopping the test', lambda: self._stop_test('Stopped'))

    def scan(self, systems: list, port: str, progress: Callable[[Any], None], done, failed) -> None:
        self._submit_exclusive('Vehicle scan', lambda: self._scan(systems, port, progress), done, failed)

    def identify(self, port: str, done, failed) -> None:
        self.cancel.clear()
        self.submit('Looking for the car', lambda: self._identify(port), done, failed)

    def car_test(self, systems: list, port: str, path: str, vehicle: str, seconds: float, progress, done, failed) -> None:
        self._submit_exclusive('Car test', lambda: self._car_test(systems, port, path, vehicle, seconds, progress), done, failed)

    def shutdown(self) -> None:
        self.cancel.set()
        self._live = []
        self._jobs.put(None)
        self._thread.join(timeout=8)

    # on the bus thread

    def _run(self) -> None:
        while not self._quit:
            try:
                job = self._jobs.get(timeout=0.001 if self._live or self._test else 0.1)
            except queue.Empty:
                self._idle()
                continue
            if job is None:
                self._quit = True
            else:
                self._run_job(*job)
        self._close('')
        self._close_device()

    def _run_job(self, label, work, done, failed) -> None:
        self.busy.emit(label)
        try:
            result = work()
        except Exception as e:
            if not isinstance(e, (DiagnosticError, GkbusException, Aborted)):
                logger.exception('%s failed', label)
                e = RuntimeError('Unexpected error, please report it: {}: {}'.format(type(e).__name__, e))
            if failed is not None:
                self._deliver.emit(failed, Failure(str(e) or type(e).__name__, isinstance(e, AdapterError), isinstance(e, Aborted)))
        else:
            if done is not None:
                self._deliver.emit(done, result)
        finally:
            self.busy.emit('')

    def _idle(self) -> None:
        connection = self._connection
        if connection is None:
            return
        now = time.monotonic()
        try:
            if self._test is not None:
                if now >= self._test_deadline:
                    self._stop_test('Time limit reached')
                elif self._test.repeat and now >= self._test_repeat:
                    self._test_repeat = now + 1
                    connection.start_actuation(self._test)
            live = self._live
            if live:
                values = connection.read_current_data(live)
                self.readings.emit(time.time(), values)
            elif now - connection.last_activity > KEEPALIVE_AFTER:
                connection.keep_alive()
            self._failures = 0
        except (DiagnosticError, GkbusException) as e:
            logger.info('%s', e)
            self._failures += 1
            if self._failures >= LOST_AFTER:
                self._live = []
                self._close('Connection lost: {}'.format(e))
                return
        if now - self._last_voltage > VOLTAGE_INTERVAL:
            self._last_voltage = now
            self._read_voltage()

    def _read_voltage(self) -> None:
        read = getattr(self._device, 'battery_voltage', None)
        if read is not None:
            try:
                self.voltage.emit(read())
            except GkbusException as e:
                logger.debug('Reading the battery voltage failed: %s', e)

    def _open_device(self, port: str) -> None:
        if self._device is not None and self._port == port:
            return
        self._close_device()
        if port.startswith(REPLAY):
            try:
                device = ReplayDevice(port[len(REPLAY):])
            except (OSError, ValueError) as e:
                raise DiagnosticError('Opening the recording failed: {}'.format(e)) from e
        else:
            try:
                device = SimulatedDevice() if port == SIMULATOR else find_device(port)
            except GkbusException as e:
                raise AdapterError(_adapter_problem(e)) from e
        try:
            device.open()
        except GkbusException as e:
            raise AdapterError(_adapter_problem(e)) from e
        self._device, self._port = device, port

    def _close_device(self) -> None:
        device, self._device, self._port = self._device, None, ''
        if device is not None:
            try:
                device.close()
            except GkbusException as e:
                logger.warning('Closing the adapter failed: %s', e)

    def _new_connection(self, module: Module, read_only: bool = False) -> EcuConnection:
        def on_traffic(direction: str, pdu: bytes) -> None:
            self.traffic.emit(time.time(), module.system_id or '', direction, pdu.hex(' ').upper())
            if self._recorder is not None:
                self._recorder.traffic(module, direction, pdu)
        return EcuConnection(module, device=self._device, on_traffic=on_traffic, read_only=read_only,
                             cancelled=self.cancel.is_set)

    def _connect(self, candidates: list, port: str):
        self._close('')
        self._open_device(port)
        problems = []
        try:
            for i, definition in enumerate(candidates):
                self.busy.emit('Connecting to {}'.format(definition.code))
                self.progress.emit(i, len(candidates))
                connection = self._new_connection(definition.module)
                try:
                    connection.connect()
                except DiagnosticError as e:
                    problems.append('{}: {}'.format(definition.code, e))
                    continue
                try:
                    definition = self._check_bcm(connection, definition)
                    if self.cancel.is_set():
                        raise Aborted('Aborted')
                except DiagnosticError as e:
                    connection.disconnect()
                    problems.append('{}: {}'.format(definition.code, e))
                    continue
                except Aborted:
                    connection.disconnect()
                    raise
                connection.cancelled = None  # from here on nothing may be skipped, stopping a test least of all
                self._connection, self._failures, self._last_voltage = connection, 0, 0.0
                self.connected.emit(definition, self._device.description())
                return definition
            raise DiagnosticError('\n'.join(problems) or 'Nothing to connect to')
        finally:
            if self._connection is None:
                self._close_device()  # let the cable be re-plugged or used by something else

    def _check_bcm(self, connection: EcuConnection, definition):
        """Find out which variant of a Bosch BCM this is and whether its tests may run"""
        self.bcm_lock = ''
        if definition.module.communication_setup.framing != Framing.BCM:
            return definition
        variants = bcm_variants(definition)
        if variants:
            found = connection.read_bcm_variant(variants[0].variant)
            definition = next((x for x in variants if x.variant.expected == found), definition)
            connection.module = definition.module
        self.bcm_lock = connection.unlock_bcm(definition.module, definition.variant) or ''
        return definition

    def _close(self, reason: str) -> None:
        connection, self._connection = self._connection, None
        if connection is None:
            return
        if self._test is not None:
            self._stop_test('Disconnected', connection)
        try:
            connection.disconnect()
        except (DiagnosticError, GkbusException) as e:
            logger.info('Disconnecting: %s', e)
        self._close_device()
        self.disconnected.emit(reason)

    def _start_test(self, connection: EcuConnection, test: ActuationTestNode, seconds: float) -> None:
        if self._test is not None:
            self._stop_test('Another test was started')
        if self.bcm_lock:
            raise DiagnosticError('This test is locked. {}'.format(self.bcm_lock))
        problem = connection.check_actuation_conditions(test)
        if problem:
            raise DiagnosticError(problem)
        # before sending: if the answer gets lost, the output may still be on and has to be stopped
        self._test = test
        self._test_deadline = time.monotonic() + seconds
        self._test_repeat = time.monotonic() + 1
        try:
            remark = connection.start_actuation(test)
        except DiagnosticError:
            self._stop_test('Not started')
            raise
        self.actuation.emit(test, remark)

    def _stop_test(self, reason: str, connection: EcuConnection | None = None) -> None:
        test, connection = self._test, connection or self._connection
        if test is None or connection is None:
            return
        self._test = None
        for attempt in range(3):
            try:
                connection.stop_actuation(test)
                break
            except (DiagnosticError, GkbusException) as e:
                problem = str(e)
        else:
            reason = 'STOP WAS NOT CONFIRMED, switch the ignition off. {}'.format(problem)
        self.actuation.emit(None, reason)

    def _identify(self, port: str):
        self._close('')
        self._open_device(port)
        try:
            return identify(self._read_only_connection)
        finally:
            self._close_device()

    def _read_only_connection(self, module: Module) -> EcuConnection:
        return self._new_connection(module, read_only=True)

    def _car_test(self, systems: list, port: str, path: str, vehicle: str, seconds: float, progress) -> bool:
        self._close('')
        try:
            self._recorder = Recorder(path, vehicle)
        except OSError as e:
            raise DiagnosticError('Creating the file failed: {}'.format(e)) from e

        def report(name: str, result: str) -> None:
            self._deliver.emit(progress, (name, result))

        def starting(name: str, done: int, total: int) -> None:
            self.busy.emit(name)
            self.progress.emit(done, total)
        try:
            try:
                self._open_device(port)
            except AdapterError as e:
                self._recorder.step('Adapter', 'Failed: {}'.format(e))
                raise
            try:
                complete = run_car_test(self._device, self._read_only_connection, systems, self._recorder, seconds, report, self.cancel.is_set, starting)
            except Aborted:
                complete = False
            if not complete:  # noticed between two modules or in the middle of one
                self._recorder.step('Aborted', 'by the user')
            return complete
        finally:
            recorder, self._recorder = self._recorder, None
            recorder.finish()
            self._close_device()

    def _scan(self, systems: list, port: str, progress: Callable[[Any], None]) -> bool:
        """:param systems: [(System, [Definition])]. Reports a dict per system"""
        self._close('')
        self._open_device(port)
        try:
            done, total = 0, sum(len(definitions) for _, definitions in systems)
            for system, definitions in systems:
                self._deliver.emit(progress, self._scan_system(system, definitions, done, total))
                done += len(definitions)
            return True
        except Aborted:
            return False  # what it was at was not given its chance, so there is no result for it
        finally:
            self._close_device()

    def _scan_system(self, system, definitions: list, done: int, total: int) -> dict:
        result = {'system': system, 'definition': None, 'dtcs': None, 'information': [], 'problem': ''}
        for i, definition in enumerate(definitions):
            self.busy.emit('{} ({})'.format(system.title, definition.code))
            self.progress.emit(done + i, total)
            connection = self._read_only_connection(definition.module)
            try:
                connection.connect()
            except DiagnosticError as e:
                result['problem'] = str(e)
                continue
            result.update(definition=definition, problem='')
            try:
                result['information'] = connection.read_identification()
                if definition.module.dtc_readout is not None:
                    result['dtcs'] = connection.read_dtcs()
            except DiagnosticError as e:
                result['problem'] = str(e)
            finally:
                connection.disconnect()
            break
        return result
