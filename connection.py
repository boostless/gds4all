"""Talking to a module: CAN and K-line KWP2000 through any gkbus adapter.

The Tactrix OpenPort 2.0 is port 'j2534:openport'. gkbus ships its driver, on Windows
nothing has to be installed.
"""
import logging
import threading
import time
from collections.abc import Callable, Iterable

from gkbus.device import ObdPin, find_device
from gkbus.device.j2534 import J2534Device, J2534Error
from gkbus.exceptions import ChannelException, GkbusException, TimeoutException
from gkbus.protocol.kwp2000.kwp2000_negative_status import Kwp2000NegativeStatus
from gkbus.transport import Kwp2000OverCanTransport, Kwp2000OverKLineTransport

from bcm_tests import CONFIRMED_VARIANTS, VariantCheck, allowed_writes, output_bit
from data_types import ActuationTestNode, CurrentDataNode, Dtc, Module, Reading, RequestNode
from dtc import decode_dtc_code, match_dtc
from dtc_details import (
    READ_STATUS, READINESS_REQUEST, DetailLayout, DtcReport, decode_detail, decode_readiness, has_readiness,
)
from frames import Framing, Request
from legacy_kline import BCM_READ_COMMANDS, BcmTransport, Iso9141Transport, KLineOnlyChannel

logger = logging.getLogger(__name__)

OPENPORT = 'j2534:openport'

RESPONSE_PENDING = 0x78
BUSY_REPEAT_REQUEST = 0x21
#: services without side effects, safe to send again when the answer got lost
READ_SERVICES = frozenset({0x01, 0x03, 0x12, 0x13, 0x17, 0x18, 0x1A, 0x21, 0x22, 0x3E})
CONNECT_ATTEMPTS = 3
#: what a read-only connection lets through. The meaning of a service depends on the protocol
READ_ONLY_SERVICES = {
    Framing.CAN: READ_SERVICES | {0x09, 0x10, 0x20, 0x23},
    Framing.KWP: READ_SERVICES | {0x09, 0x10, 0x20, 0x23, 0x82},
    Framing.ISO9141: READ_SERVICES | {0x09, 0x3F, 0xA0, 0xA1, 0xA3, 0xB1, 0xB3},
    Framing.BCM: BCM_READ_COMMANDS,
}
BCM_READ_BATTERY = b'\x50\xFF\x2B'
STOP_COMMUNICATION = 0x82
RELAY_SETTLE_TIME = 0.2


class DiagnosticError(RuntimeError):
    pass


class Aborted(Exception):
    """The user stopped it. Not a DiagnosticError, so that nothing takes it for a module that does not answer"""


class NoResponseError(DiagnosticError):
    pass


class NegativeResponseError(DiagnosticError):
    def __init__(self, service: int, code: int):
        self.service, self.code = service, code
        super().__init__('Module rejected service 0x{:02X}: {} (0x{:02X})'.format(
            service, _status_text(code), code))


def _status_text(code: int) -> str:
    try:
        return Kwp2000NegativeStatus(identifier=code).message or 'unknown reason'
    except (KeyError, ValueError, AttributeError):
        return 'unknown reason'


class KLineTransport(Kwp2000OverKLineTransport):
    """Some modules only accept frames with a separate length byte (80 28 F1 01 3E),
    gkbus only uses those for long requests."""

    length_byte = False

    def build_payload(self, data: bytes) -> bytes:
        if not self.length_byte or len(data) > 0xFF:
            return super().build_payload(data)
        frame = bytes([0x80, self.tx_id, self.rx_id, len(data)]) + data
        return frame + bytes([self.calculate_checksum(frame)])


class EcuConnection:
    """All methods block and may be called from any thread, one request is on the bus at a time."""

    def __init__(
        self,
        module: Module,
        interface: str = OPENPORT,
        device=None,
        on_traffic: Callable[[str, bytes], None] | None = None,
        read_only: bool = False,
        cancelled: Callable[[], bool] | None = None,
    ):
        """
        :param interface: gkbus port, e.g. j2534:openport, can0 or COM3. Not used if a device is given
        :param device: gkbus device to use, it is left open on disconnect
        :param on_traffic: called with 'TX' or 'RX' and the PDU
        :param read_only: refuse to send anything that could change something
        :param cancelled: asked before every request, raises Aborted if it says so. Disconnecting always works
        """
        self.module = module
        self.interface = interface
        self.read_only = read_only
        self.cancelled = cancelled
        self.transport = None
        self._device = device
        self._owns_device = device is None
        self._on_traffic = on_traffic or (lambda direction, pdu: None)
        self._lock = threading.RLock()
        self._pin_grounded = False
        self.last_activity = 0.0

    @property
    def connected(self) -> bool:
        return self.transport is not None

    def _check_cancelled(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise Aborted('Aborted')

    # connecting

    def connect(self) -> None:
        setup = self.module.communication_setup
        if setup is None:
            raise DiagnosticError('The definition has no communication setup')
        if setup.unsupported_reason:
            raise DiagnosticError(setup.unsupported_reason)
        with self._lock:
            try:
                if self._device is None:
                    self._device = find_device(self.interface)
                attach = getattr(self._device, 'attach_module', None)
                if attach is not None:  # the simulator has to know what to pretend to be
                    attach(self.module)
                {
                    Framing.CAN: self._connect_can, Framing.KWP: self._connect_kline,
                    Framing.ISO9141: self._connect_iso9141, Framing.BCM: self._connect_bcm,
                }[setup.framing]()
            except GkbusException as e:
                self._release()
                raise DiagnosticError('Adapter error: {}'.format(e)) from e
            except BaseException:
                self._release()
                raise

    def _connect_can(self) -> None:
        setup = self.module.communication_setup
        self.transport = Kwp2000OverCanTransport(
            self._device.canbus(), tx_id=setup.tx_id, rx_id=setup.rx_id, timeout=1)
        self.transport.open()
        self._start_session(setup.start_requests)

    def _connect_kline(self) -> None:
        setup = self.module.communication_setup
        wake_up = next((x for x in setup.start_requests if x.service == 0x81), None)
        if wake_up is None:
            wake_up = Request(b'\x81', setup.tx_id, setup.rx_id, self._default_length_byte)
        others = [x for x in setup.start_requests if x is not wake_up]
        for attempt in range(CONNECT_ATTEMPTS):
            self._check_cancelled()
            if attempt == 1 and isinstance(self._device, J2534Device):
                # the adapter may pulse the L-line too, which can switch the K-line to another module
                channel = KLineOnlyChannel(self._device)
            else:
                channel = self._device.kline(baudrate=10400)
            self.transport = KLineTransport(channel, tx_id=setup.tx_id, rx_id=setup.rx_id, timeout=1)
            self.transport.length_byte = wake_up.length_byte
            self._on_traffic('TX', wake_up.pdu)
            try:
                self.transport.init(wake_up.pdu)
                self._start_session(others)
                return
            except (NoResponseError, J2534Error):
                self.transport.close()
                if attempt == CONNECT_ATTEMPTS - 1:
                    raise
                time.sleep(0.5)  # the bus has to be idle for 300 ms before fast init

    def _connect_iso9141(self) -> None:
        setup = self.module.communication_setup
        self.transport = Iso9141Transport(self._device)
        self.transport.open()
        for address in [x for x in setup.init_addresses for _ in range(2)]:
            self._check_cancelled()
            time.sleep(0.3)  # idle time before the address byte
            try:
                key_bytes = self.transport.init(address)
            except TimeoutException:
                continue
            logger.info('5-baud init at 0x%02X, key bytes %s', address, key_bytes.hex(' '))
            self._start_session(setup.start_requests)
            return
        raise NoResponseError('No response to the 5-baud init at address {}'.format(
            ', '.join('0x{:02X}'.format(x) for x in setup.init_addresses)))

    def _connect_bcm(self) -> None:
        setup = self.module.communication_setup
        for grounded in ((True, False) if setup.ground_pin_15 else (False,)):
            if grounded:
                self._pin_grounded = self._device.ground_pin(ObdPin.L_LINE)
                time.sleep(RELAY_SETTLE_TIME)  # a relay in the BCM has to switch the line over
            elif self._pin_grounded:
                self._release_pin()
            self.transport = BcmTransport(self._device)
            self.transport.open()
            try:
                self._start_session(setup.start_requests)
                return
            except NoResponseError:
                self.transport.close()
                if not grounded:
                    raise

    def _release_pin(self) -> None:
        if self._pin_grounded:
            self._pin_grounded = False
            self._device.release_pin(ObdPin.L_LINE)

    def _start_session(self, requests: list[Request]) -> None:
        """Any answer, a refusal too, means that the module is there."""
        answered = False
        for request in [*requests, self._keepalive_request]:
            try:
                self.send(request)
            except NegativeResponseError as e:
                logger.info('%s', e)
            answered = True
        assert answered

    @property
    def _keepalive_request(self) -> Request:
        setup = self.module.communication_setup
        if setup.framing == Framing.BCM:  # it has no request for this, reading something does it
            known = (x.request for x in self.module.current_data if x.request)
            return next(known, Request(BCM_READ_BATTERY, setup.tx_id))
        return setup.keepalive or Request(b'\x3E', setup.tx_id, setup.rx_id, self._default_length_byte)

    @property
    def _default_length_byte(self) -> bool:
        setup = self.module.communication_setup
        known = [*setup.start_requests, *([setup.keepalive] if setup.keepalive else []),
                 *(x.request for x in self.module.current_data if x.request)]
        return known[0].length_byte if known else False

    def disconnect(self) -> None:
        self.cancelled = None  # ending the session must not be skipped
        with self._lock:
            if self.transport is not None:
                setup = self.module.communication_setup
                requests = list(setup.stop_requests)
                if setup.framing == Framing.KWP and all(x.service != STOP_COMMUNICATION for x in requests):
                    # an ECU left in its session ignores the next fast init, and answers requests
                    # meant for the BCM on the same line (seen on a 2007 Coupe)
                    requests.append(Request(bytes([STOP_COMMUNICATION]), setup.tx_id, setup.rx_id, self._default_length_byte))
                for request in requests:
                    try:
                        self.execute(request.pdu, request.length_byte, timeout=0.3, retries=0)
                    except DiagnosticError:
                        pass  # many modules just go quiet
            self._release()

    def _release(self) -> None:
        transport, self.transport = self.transport, None
        try:
            if transport is not None:
                transport.close()
        except GkbusException as e:
            logger.warning('Closing the channel failed: %s', e)
        finally:
            try:
                self._release_pin()
            except GkbusException as e:
                logger.warning('Releasing pin 15 failed: %s', e)
            if self._owns_device and self._device is not None:
                device, self._device = self._device, None
                device.close()

    # requests

    def send(self, request: Request | RequestNode | None) -> bytes:
        if isinstance(request, RequestNode):
            request = request.request
        if request is None:
            raise DiagnosticError('The definition of this request is not usable')
        if request.target != self.module.communication_setup.tx_id:
            raise DiagnosticError('This request is meant for another module (0x{:X})'.format(request.target))
        return self.execute(request.pdu, request.length_byte)

    def execute(
        self, pdu: bytes, length_byte: bool | None = None, timeout: float | None = None,
        retries: int | None = None,
    ) -> bytes:
        """Send a request and return the positive response, service id included."""
        with self._lock:
            transport = self.transport
            if transport is None:
                raise DiagnosticError('Not connected')
            if self.read_only and pdu[0] not in READ_ONLY_SERVICES[self.module.communication_setup.framing]:
                raise DiagnosticError('Service 0x{:02X} is not a plain read and was not sent'.format(pdu[0]))
            if isinstance(transport, KLineTransport):
                transport.length_byte = self._default_length_byte if length_byte is None else length_byte
            if retries is None:
                retries = 1 if pdu[0] in READ_SERVICES else 0
            try:
                for attempt in range(retries + 1):
                    try:
                        return self._exchange(transport, pdu, timeout or transport.timeout)
                    except ChannelException as e:
                        if attempt < retries:
                            self._flush(transport)
                            continue
                        if isinstance(e, TimeoutException):
                            raise NoResponseError(
                                'No response from the module (request {})'.format(pdu.hex(' ').upper())) from e
                        raise
            except GkbusException as e:
                raise NoResponseError('Communication failed: {}'.format(e)) from e
            finally:
                self.last_activity = time.monotonic()

    def _exchange(self, transport, pdu: bytes, timeout: float) -> bytes:
        busy_until = time.monotonic() + 3
        while True:
            self._check_cancelled()
            self._on_traffic('TX', pdu)
            transport.send_pdu(pdu)
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutException('No matching response')
                response = transport.read_pdu(timeout=remaining)
                if not response:
                    continue
                self._on_traffic('RX', response)
                if self._is_answer(transport, pdu, response):
                    return response
                if response[0] != 0x7F or len(response) < 3 or response[1] != pdu[0]:
                    continue  # a late answer to something else
                code = response[-1]
                if code == RESPONSE_PENDING:
                    deadline = time.monotonic() + 5
                    continue
                if code == BUSY_REPEAT_REQUEST and time.monotonic() < busy_until:
                    time.sleep(0.1)
                    break
                raise NegativeResponseError(pdu[0], code)

    @staticmethod
    def _is_answer(transport, pdu: bytes, response: bytes) -> bool:
        if isinstance(transport, BcmTransport):
            return True  # it only speaks when asked, and its answers don't follow the +0x40 rule
        if isinstance(transport, Iso9141Transport) and pdu[0] == 0x3F:
            return True  # J1979 tester present, answered with 7F 3F or 3F
        return response[0] == (pdu[0] + 0x40) & 0xFF

    @staticmethod
    def _flush(transport) -> None:
        reset = getattr(transport.channel, 'reset_buffers', None)
        time.sleep(0.06)
        if reset is not None:
            reset()

    def keep_alive(self) -> None:
        try:
            self.send(self._keepalive_request)
        except NegativeResponseError:
            pass

    # functions

    def read_identification(self) -> list[tuple[str, str]]:
        """Names and values of what the definition can read. Unsupported ones are left out"""
        results, responses = [], {}
        for info in self.module.information:
            pdu = info.node.request.pdu
            if pdu not in responses:
                try:
                    responses[pdu] = self.send(info.node)
                except NegativeResponseError:
                    responses[pdu] = None
            if responses[pdu] is not None:
                results.append((info.name, info.decode(responses[pdu])))
        return results

    def read_dtcs(self) -> list[Dtc]:
        """Read DTCs from the module and match them against its known DTC list."""
        readout = self.module.dtc_readout
        if readout is None:
            raise DiagnosticError('The definition does not say how to read DTCs')
        found = {}
        for node in self._own_requests(readout.requests):
            for response in [self.send(node), *self._further_responses(node.request.service)]:
                for dtc in self._parse_dtcs(response, node):
                    found.setdefault(dtc.header, dtc)
        return list(found.values())

    def read_dtc_report(self, layout: DetailLayout | None) -> DtcReport:
        """The codes and what else the module knows about them. What it refuses is left out"""
        report = DtcReport(self.read_dtcs())
        module = self.module

        def ask(request: Request | bytes) -> bytes:
            try:
                return self.send(request) if isinstance(request, Request) else self.execute(request)
            except NoResponseError:
                raise
            except DiagnosticError as e:
                logger.info('%s', e)
                return b''
        try:
            for dtc in report.dtcs if layout is not None else ():
                detail = decode_detail(ask(bytes([READ_STATUS]) + dtc.raw_code.to_bytes(2, 'big')), dtc.raw_code, layout)
                if detail is not None:
                    report.details[dtc.header] = detail
            if report.dtcs and module.freeze_frame:
                response = ask(module.freeze_frame[0].request)
                readings = ((x, x.decode(response)) for x in module.freeze_frame)
                report.freeze_frame = [(node, reading) for node, reading in readings if reading is not None]
            if has_readiness(module):
                report.readiness = decode_readiness(ask(READINESS_REQUEST))
        except NoResponseError as e:
            logger.warning('Reading more about the trouble codes failed: %s', e)  # the codes themselves are here
        return report

    def _further_responses(self, service: int) -> list[bytes]:
        """An ISO 9141-2 frame holds up to three codes, a module with more sends more frames"""
        responses = []
        with self._lock:
            while isinstance(self.transport, Iso9141Transport):
                try:
                    response = self.transport.read_pdu(timeout=0.15)
                except TimeoutException:
                    break
                except GkbusException as e:
                    raise NoResponseError('Communication failed: {}'.format(e)) from e
                self._on_traffic('RX', response)
                if response[0] == service + 0x40:
                    responses.append(response)
        return responses

    def _parse_dtcs(self, response: bytes, node: RequestNode) -> Iterable[Dtc]:
        readout = self.module.dtc_readout
        record = readout.code_size + readout.status_size
        start = max(readout.start_position - 1 - node.header_size, 1)
        count = None
        if node.request.service in (0x13, 0x18) and not isinstance(self.transport, Iso9141Transport):
            # these two always start with the number of DTCs
            start, count = max(start, 2), response[1] if len(response) > 1 else 0
        while start + record <= len(response) and (count is None or count > 0):
            code = response[start:start + readout.code_size]
            status = response[start + readout.code_size] if readout.status_size else None
            start += record
            count = None if count is None else count - 1
            if not any(code):
                continue  # padding
            dtc = match_dtc(code, self.module)
            if dtc is None:
                name = decode_dtc_code(code) if len(code) == 2 else code.hex().upper()
                dtc = Dtc(header=name, index=name, mask=None, freeze_index=None)
            dtc.status = status
            dtc.raw_code = int.from_bytes(code, 'big')
            yield dtc

    def clear_dtcs(self) -> None:
        if not self.module.clear_requests:
            raise DiagnosticError('The definition does not say how to clear DTCs')
        for node in self._own_requests(self.module.clear_requests):
            self.send(node)

    def _own_requests(self, nodes: list[RequestNode]) -> list[RequestNode]:
        """Some definitions contain leftover requests for other modules"""
        address = self.module.communication_setup.tx_id
        return [x for x in nodes if x.request.target == address] or nodes

    def read_current_data(self, nodes: Iterable[CurrentDataNode]) -> dict[int, Reading | None]:
        """Readings by id(node). Values sharing a request are read at once. None if the module
        doesn't support the request or its answer is too short"""
        groups: dict[Request, list[CurrentDataNode]] = {}
        for node in nodes:
            if node.request is not None:
                groups.setdefault(node.request, []).append(node)
        readings = {}
        for request, members in groups.items():
            try:
                response = self.send(request)
            except NoResponseError:
                raise
            except DiagnosticError as e:
                logger.info('%s', e)
                response = b''
            for node in members:
                readings[id(node)] = node.decode(response)
        return readings

    def read_bcm_variant(self, check: VariantCheck) -> int:
        """The byte that tells the BCM's variants apart"""
        response = self.send(check.request)
        if len(response) != 4:
            raise DiagnosticError('The BCM answered the variant check with {}'.format(response.hex(' ').upper()))
        return response[3]

    def unlock_bcm(self, module: Module, check: VariantCheck | None) -> str | None:
        """Allow the output tests of this definition if this is the BCM they are for.

        :return: why they stay locked, None if they are unlocked
        """
        with self._lock:
            if not isinstance(self.transport, BcmTransport):
                return 'Not connected to a Bosch BCM'
            self.transport.allowed_writes = frozenset()
            if self.read_only:
                return 'This connection only reads'
            if check is None:
                return 'The definition does not say how to recognize this BCM'
            found = self.read_bcm_variant(check)
            if found != check.expected:
                return 'This BCM reports variant {:02X}, the tests are for {:02X}'.format(found, check.expected)
            if module.system_id not in CONFIRMED_VARIANTS and not getattr(self._device, 'simulated', False):
                return 'Variant {} ({:02X}) matches, but has not been confirmed with a recording from a car yet'.format(
                    module.system_id, found)
            self.transport.allowed_writes = allowed_writes(module)
            return None

    def start_actuation(self, test: ActuationTestNode) -> str:
        """:return: a remark about how it went, or an empty string"""
        for node in test.start_requests:
            self.send(node)
        if not isinstance(self.transport, BcmTransport):
            return ''
        time.sleep(0.2)
        state = self.send(test.start_requests[0])
        switched = len(state) == 4 and state[3] & (output_bit(test) or 0)
        return 'the BCM reports it as on' if switched else 'but the BCM does not report it as on'

    def stop_actuation(self, test: ActuationTestNode) -> None:
        """Hand the output back to the module"""
        for node in test.stop_requests:
            self.send(node)

    def check_actuation_conditions(self, test: ActuationTestNode) -> str | None:
        """Compare what the module reports with the test's start condition.

        :return: why the test must not run, None if nothing speaks against it
        """
        speed = self._read_named('Vehicle Speed')
        if speed:
            return 'The vehicle is moving ({:g} km/h)'.format(speed)
        rpm = self._read_named('Engine Speed')
        condition = test.start_condition.upper().replace(' ', '')
        if rpm and 'ENG.OFF' in condition:
            return 'This test needs the engine off, it is running at {:g} rpm'.format(rpm)
        return None

    def _read_named(self, name: str) -> float | None:
        for node in self.module.current_data:
            if node.name == name and node.request is not None:
                try:
                    reading = node.decode(self.send(node.request))
                except NoResponseError:
                    raise
                except DiagnosticError:
                    continue
                if reading is not None and reading.value is not None:
                    return reading.value
        return None
