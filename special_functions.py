"""The 'addfunction' section of a definition: service procedures as a list of steps.

Only procedures made of plain requests with a yes/no outcome can be run. Those that need typed
in values, seed/key or live monitoring are shown, not run. Neither are immobilizer procedures:
a mistake there can lock the car.
"""
import re
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from connection import DiagnosticError, EcuConnection, NegativeResponseError
from data_types import RequestNode
from frames import Framing
from utils import _get, get_message

EXIT_STEP = 10000
SAFE_SERVICES = frozenset({0x12, 0x14, 0x1A, 0x21, 0x22, 0x30, 0x31, 0x32, 0x33})
BLOCKED = re.compile(r'immo|smartra|password|teach|neutral|limp|\bkey|code sav|\bvin\b|secur', re.IGNORECASE)
MARKUP = re.compile(r'\\n|\r')


@dataclass
class Branch:
    code: bytes
    equal: bool
    jump: int


@dataclass
class StepRequest:
    node: RequestNode
    start_position: int
    size: int
    branches: list[Branch]


@dataclass
class Step:
    number: int
    title: str
    text: str
    buttons: list[tuple[str, int]]
    requests: list[StepRequest]
    problem: str | None = None


@dataclass
class SpecialFunction:
    name: str
    description: str
    steps: dict[int, Step] = field(default_factory=dict)
    first: int = 1

    @property
    def blocked_reason(self) -> str | None:
        """Why this can't be run, None if it can"""
        if BLOCKED.search(self.name + ' ' + self.description):
            return 'Shown only: immobilizer, key and coding procedures are never run'
        if not any(x.requests for x in self.steps.values()):
            return 'Shown only: it sends nothing by itself'
        for step in self.steps.values():
            if step.problem:
                return 'Shown only: step {} {}'.format(step.number, step.problem)
        for step in self.steps.values():
            for jump in [x for _, x in step.buttons] + [b.jump for r in step.requests for b in r.branches]:
                if jump != EXIT_STEP and jump not in self.steps:
                    return 'Shown only: step {} leads to a step that does not exist'.format(step.number)
        return None


def load_special_functions(ecu: Element, framing: Framing | None) -> list[SpecialFunction]:
    functions = []
    for node in ecu.findall('addfunction'):
        name = get_message(node.get('fuctionindex'), 'index').strip()
        description = get_message(node.get('fuctiondesc'), 'fuctiondesc').replace('_', ' ').strip()
        if name.endswith(':') and description:
            name = description  # the index is a label for something else, e.g. "DEVICE NUMBER :"
        steps = {x.number: x for x in (_parse_step(s, framing) for s in node.findall('step'))}
        functions.append(SpecialFunction(
            name or description or 'Unnamed function', description, steps, min(steps, default=1)))
    return functions


def _parse_step(element: Element, framing: Framing | None) -> Step:
    problem, texts, requests = None, [], []
    for message in element.findall('message'):
        texts.append(get_message(message.get('messageindex'), 'messageindex'))
        for item in message.findall('datainput'):
            if item.get('inputno') not in ('0', '', None):
                problem = 'needs values typed in'
        for item in message.findall('loop'):
            if item.get('looptime') not in ('0', '', None) or _get(item, 'repeattime', 0, int) > 1:
                problem = 'repeats requests'
        for item in message.findall('request'):
            payload = item.get('requestvalue')
            if payload in ('0', '', None):
                continue
            node = RequestNode.from_xml(_request_element(payload, item), framing)
            if node.request is None or node.request.service not in SAFE_SERVICES:
                problem = 'needs a value that GDS works out itself'
                continue
            responses = item.findall('response')
            if len(responses) != 1:
                problem = 'needs live monitoring'
                continue
            branches = []
            for code in responses[0].findall('comcode'):
                jump = _get(code, 'jumpstep', 0, int)
                if code.get('compare') not in ('1', '2') or not jump:
                    problem = 'needs live monitoring'
                    continue
                try:
                    branches.append(Branch(bytes.fromhex(code.get('code')), code.get('compare') == '1', jump))
                except ValueError:
                    problem = 'has an unclear outcome'
            requests.append(StepRequest(
                node, _get(responses[0], 'startposition', 0, int), _get(responses[0], 'datasize', 0, int), branches))
    buttons = [
        (x.get('filename', '').rsplit('.', 1)[0].replace('_', ' ').capitalize(), _get(x, 'jumpstep', 0, int))
        for x in element.findall('keystring') if x.get('type') not in ('0', '', None)]
    if len(requests) > 1:
        problem = problem or 'sends several requests at once'
    if not requests and not buttons:
        problem = problem or 'has no way to continue'
    return Step(
        _get(element, 'stepno', 0, int), get_message(element.get('stepdesc'), 'stepdesc'),
        _clean('\n'.join(texts)), [x for x in buttons if x[1]], requests, problem)


def _request_element(payload: str, item: Element) -> Element:
    response = item.find('response')
    return Element('requestnode', request=payload, response=response.get('responsevalue', '') if response is not None else '')


def _clean(text: str) -> str:
    lines = [x.strip() for x in MARKUP.sub('\n', text).replace('#', '\n').split('\n')]
    return '\n'.join(x for x in lines if x and x != '0')


def run_step(connection: EcuConnection, step: Step) -> int:
    """Send the step's request. Returns the number of the step its outcome leads to."""
    request = step.requests[0]
    try:
        response = connection.send(request.node)
    except NegativeResponseError as e:
        response = bytes([0x7F, e.service, e.code])
    start = max(request.start_position - 1 - request.node.header_size, 0)
    value = response[start:start + request.size]
    for branch in request.branches:
        if (value == branch.code) == branch.equal:
            return branch.jump
    raise DiagnosticError('The module answered with something the procedure does not expect: {}'.format(
        response.hex(' ').upper()))
