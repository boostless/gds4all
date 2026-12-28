"""Guided tests: check the conditions, measure for a while, say what stands out.

They only measure. GDS' oxygen sensor and idle tests also command the engine, but the values it sends
for that are not in the definitions, so those two are done on the idling engine as it is.

The limits in the evaluations are rules of thumb of this tool, not manufacturer data.
"""
import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from connection import DiagnosticError, EcuConnection
from data_types import CurrentDataNode, Module
from frames import Framing, Request, checksum, parse_request, response_header_size
from utils import _get, get_message

IGNITION_TEST = '53000'  # key of GDS' index
FIRST_MONITORING_STEP = 4
MIN_SAMPLES = 5
#: values while the conditions were met, by position in Prepared.nodes: [(time, value)]
History = dict[int, list[tuple[float, float]]]


@dataclass
class Condition:
    text: str
    node: CurrentDataNode
    met: Callable[[float], bool]


@dataclass
class Prepared:
    nodes: list[CurrentDataNode]        # what is measured
    conditions: list[Condition]


@dataclass
class GuidedTest:
    name: str
    text: str
    seconds: int
    conditions: list[Condition]
    prepare: Callable[[EcuConnection], Prepared]    # may ask the module, raises DiagnosticError if it can't be done
    evaluate: Callable[[Prepared, History], list[str]]


@dataclass
class IgnitionData:
    """Where each version of the ECU software keeps the burn times"""
    identify: Request
    offset: int
    size: int
    text: str
    #: None if the definition names two places for the same version
    nodes: dict[bytes, list[CurrentDataNode] | None] = field(default_factory=dict)


def fill_template(text: str, setup) -> str:
    """GDS leaves the address ($$) and checksum (CS) of some K-line requests to the program"""
    if setup.framing != Framing.KWP or not text.endswith('CS') or text[2:4] != '$$':
        return text
    text = text[:2] + '{:02X}'.format(setup.tx_id) + text[4:-2]
    if not re.fullmatch(r'(?:[0-9A-Fa-f]{2})+', text):
        return ''
    return text + '{:02X}'.format(checksum(bytes.fromhex(text)))


def load_ignition_data(ecu: Element, module: Module) -> IgnitionData | None:
    """The first step compares the software version with a list, the monitoring steps follow in the same
    order. GDS doesn't state that, but in all definitions both have the same length, and versions listed
    in several definitions lead to the same addresses."""
    setup = module.communication_setup
    function = next((x for x in ecu.findall('addfunction') if x.get('fuctionindex') == IGNITION_TEST), None)
    if function is None or setup.framing not in (Framing.CAN, Framing.KWP):
        return None
    steps = {_get(x, 'stepno', 0, int): x for x in function.findall('step')}
    monitoring = [x for number, x in sorted(steps.items()) if number >= FIRST_MONITORING_STEP]
    request = steps[1].find('message/request') if 1 in steps else None
    if request is None:
        return None
    versions = request.findall('response')
    identify = parse_request(fill_template(request.get('requestvalue', ''), setup), setup.framing)
    if identify is None or not versions or len(versions) != len(monitoring):
        return None
    header = response_header_size(versions[0].get('responsevalue'), identify, setup.framing)
    data = IgnitionData(
        identify, _get(versions[0], 'startposition', 0, int) - 1 - header, _get(versions[0], 'datasize', 0, int),
        _text(steps.get(3)))
    for version, step in zip(versions, monitoring):
        nodes = [_burn_time(i, x, setup) for i, x in enumerate(step.findall('message/request'), 1)]
        code = version.find('comcode')
        try:
            key = bytes.fromhex(code.get('code'))
        except (AttributeError, TypeError, ValueError):
            continue
        if None in nodes or not nodes:
            continue
        known = data.nodes.get(key, nodes)
        same = known is not None and [x.request for x in known] == [x.request for x in nodes]
        data.nodes[key] = nodes if same else None
    return data if data.nodes and data.offset > 0 and data.size else None


def _burn_time(cylinder: int, element: Element, setup) -> CurrentDataNode | None:
    request = parse_request(fill_template(element.get('requestvalue', ''), setup), setup.framing)
    response = element.find('response')
    if request is None or request.service != 0x23 or response is None:  # reading memory
        return None
    size = _get(response, 'datasize', 0, int)
    return CurrentDataNode(
        index='', name='Burn time cylinder {}'.format(cylinder), request_payload=element.get('requestvalue'),
        response_prefix=response.get('responsevalue'), response_start_position=0, position=0, size=size, data_type='',
        min_value=None, max_value=None, unit='ms', decimal_points=2,
        conversion=Module._build_conversion(response.find('convrule')), request=request,
        offset=_get(response, 'startposition', 0, int) - 1 - response_header_size(response.get('responsevalue'), request, setup.framing))


def _text(step: Element | None) -> str:
    message = step.find('message') if step is not None else None
    text = get_message(message.get('messageindex'), 'messageindex') if message is not None else ''
    lines = [x.strip() for x in text.replace('\\n', '\n').replace('#', '\n').split('\n')]
    return '\n'.join(x for x in lines if x)


def find_node(module: Module, name: str, units: tuple[str, ...]) -> CurrentDataNode | None:
    """The finest one, ECUs often report a value twice"""
    nodes = [x for x in module.current_data if x.name == name and x.unit in units and x.request is not None
             and x.request.target == module.communication_setup.tx_id]
    return min(nodes, key=lambda x: abs(x.conversion.factor), default=None)


def guided_tests(definition) -> list[GuidedTest]:
    module = definition.module
    rpm = find_node(module, 'Engine Speed', ('RPM',))
    if rpm is None:
        return []
    running = Condition('Engine running', rpm, lambda x: x > 400)
    battery = find_node(module, 'Battery Positive Voltage', ('V',))
    coolant = find_node(module, 'Engine Coolant Temperature Sensor', ('°C',))
    speed = find_node(module, 'Vehicle Speed', ('km/h',))
    warm = [running]
    if coolant is not None:
        warm.append(Condition('Coolant at 80 °C or more', coolant, lambda x: x >= 80))
    if speed is not None:
        warm.append(Condition('Vehicle standing still', speed, lambda x: x == 0))

    tests = []
    if definition.ignition is not None:
        conditions = [running]
        if battery is not None:
            conditions.append(Condition('Battery above 10 V', battery, lambda x: x > 10))
        tests.append(GuidedTest(
            'Ignition: burn time per cylinder', definition.ignition.text, 30, conditions,
            lambda connection: Prepared(_ignition_nodes(connection, definition.ignition), conditions), _evaluate_ignition))
    front = find_node(module, 'Oxygen Sensor-Bank1/Sensor1', ('V', 'mV'))
    rear = find_node(module, 'Oxygen Sensor-Bank1/Sensor2', ('V', 'mV'))
    if front is not None:
        sensors = [x for x in (front, rear) if x is not None]
        tests.append(GuidedTest(
            'Oxygen sensors at idle',
            'Watches the sensor voltages while the engine idles. The front sensor should keep switching between lean (below '
            '0.45 V) and rich (above). The rear one, behind the catalytic converter, should be much calmer.\n'
            'Let the engine idle, warm, with everything electrical off. Do not touch the throttle.',
            40, warm, lambda connection: Prepared(sensors, warm), _evaluate_oxygen))
    target = find_node(module, 'Target Idle Speed', ('RPM',))
    if target is not None:
        actuator = find_node(module, 'Idle Speed Control Actuator', ('%',))
        idle = [x for x in (rpm, target, actuator) if x is not None]
        tests.append(GuidedTest(
            'Idle speed', 'Compares the idle speed with what the ECU aims for, and shows how steady it is.\n'
            'Let the engine idle, warm, with everything electrical off. Do not touch the throttle.',
            30, warm, lambda connection: Prepared(idle, warm), _evaluate_idle))
    return tests


def _ignition_nodes(connection: EcuConnection, data: IgnitionData) -> list[CurrentDataNode]:
    response = connection.send(data.identify)
    version = response[data.offset:data.offset + data.size]
    name = version.decode('ascii', 'replace')
    if version not in data.nodes:
        raise DiagnosticError('GDS does not know where this ECU software ({}) keeps the burn times.'.format(name))
    if data.nodes[version] is None:
        raise DiagnosticError('GDS gives two different places for the burn times of this ECU software ({}), and nothing '
                              'tells which one is right.'.format(name))
    return data.nodes[version]


def _values(history: History, index: int) -> list[float]:
    return [x for _, x in history.get(index, [])]


def _evaluate_ignition(prepared: Prepared, history: History) -> list[str]:
    means = [statistics.fmean(_values(history, i)) for i in range(len(prepared.nodes))]
    findings = ['Cylinder {}: {:.2f} ms on average'.format(i, x) for i, x in enumerate(means, 1)]
    if not any(means):
        return findings + ['The ECU reports no burn time at all, so this says nothing about the ignition.']
    odd = False
    for i, mean in enumerate(means):
        others = statistics.fmean(means[:i] + means[i + 1:]) if len(means) > 1 else mean
        if others and abs(mean / others - 1) > 0.2:
            odd = True
            findings.append('Cylinder {} burns {:.0f} % {} than the others. See the tips for what causes that.'.format(
                i + 1, abs(mean / others - 1) * 100, 'longer' if mean > others else 'shorter'))
    return findings if odd else findings + ['All cylinders are within 20 % of each other.']


def _volts(node: CurrentDataNode, values: list[float]) -> list[float]:
    return [x / 1000 for x in values] if node.unit == 'mV' else values


def count_switches(volts: list[float]) -> int:
    """Changes between lean and rich, small wobbles around the middle don't count"""
    switches, state = 0, None
    for value in volts:
        new = True if value > 0.55 else False if value < 0.35 else state
        switches += state is not None and new != state
        state = new
    return switches


def _evaluate_oxygen(prepared: Prepared, history: History) -> list[str]:
    points = history[0]
    seconds = max(points[-1][0] - points[0][0], 0.1)
    front = _volts(prepared.nodes[0], _values(history, 0))
    switches = count_switches(front)
    findings = ['Front sensor: {:.2f} to {:.2f} V, {} changes between lean and rich in {:.0f} s'.format(
        min(front), max(front), switches, seconds)]
    if max(front) - min(front) < 0.3:
        findings.append('The front sensor hardly moves. It may be cold, worn or badly connected, or the mixture is off.')
    elif switches * 10 / seconds < 2:
        findings.append('The front sensor switches slowly. It may be worn, or the exhaust may leak.')
    else:
        findings.append('The front sensor switches as it should.')
    if len(prepared.nodes) > 1 and history.get(1):
        rear = _volts(prepared.nodes[1], _values(history, 1))
        rear_switches = count_switches(rear)
        findings.append('Rear sensor: {:.2f} to {:.2f} V, {} changes'.format(min(rear), max(rear), rear_switches))
        if switches >= 5 and rear_switches > switches * 0.7:
            findings.append('The rear sensor follows the front one. The catalytic converter may be worn.')
    if len(points) / seconds < 4:
        findings.append('Only {:.1f} readings per second, so quick changes may have been missed.'.format(len(points) / seconds))
    return findings


def _evaluate_idle(prepared: Prepared, history: History) -> list[str]:
    rpm, target = _values(history, 0), _values(history, 1)
    mean, wanted, spread = statistics.fmean(rpm), statistics.fmean(target), statistics.pstdev(rpm)
    findings = ['Idle speed {:.0f} rpm on average ({:.0f} to {:.0f}), the ECU aims for {:.0f} rpm'.format(
        mean, min(rpm), max(rpm), wanted)]
    if abs(mean - wanted) > 100:
        findings.append('It idles {:.0f} rpm too {}.'.format(abs(mean - wanted), 'fast' if mean > wanted else 'slow'))
    if spread > 40:
        findings.append('The idle is uneven, it varies by {:.0f} rpm around the average.'.format(spread))
    if len(findings) == 1:
        findings.append('The idle is steady and close to what the ECU aims for.')
    return findings


class TestRun:
    """Collects readings of a running test"""
    __test__ = False  # not for pytest

    def __init__(self, test: GuidedTest, prepared: Prepared):
        self.test, self.prepared = test, prepared
        self.history: History = {}
        self.met: list[bool | None] = [None] * len(prepared.conditions)
        self.measured = 0.0     # seconds with all conditions met
        self._last: float | None = None

    @property
    def nodes(self) -> list[CurrentDataNode]:
        """Everything that has to be read"""
        return list({id(x): x for x in [*self.prepared.nodes, *(c.node for c in self.prepared.conditions)]}.values())

    @property
    def done(self) -> bool:
        return self.measured >= self.test.seconds

    def add(self, when: float, readings: dict) -> None:
        def value(node):
            reading = readings.get(id(node))
            return reading.value if reading is not None else None
        values = [value(c.node) for c in self.prepared.conditions]
        self.met = [None if x is None else c.met(x) for c, x in zip(self.prepared.conditions, values)]
        measured = [value(x) for x in self.prepared.nodes]
        if not all(self.met) or None in measured:
            self._last = None
            return
        if self._last is not None:
            self.measured += when - self._last
        self._last = when
        for i, x in enumerate(measured):
            self.history.setdefault(i, []).append((when, x))

    def findings(self) -> list[str]:
        if len(self.history.get(0, [])) < MIN_SAMPLES:
            return ['Not enough readings with all conditions met.']
        return self.test.evaluate(self.prepared, self.history)
