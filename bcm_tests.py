"""Output tests of the Bosch BCM, locked until the BCM has proven to be the one they were written for.

The BCM seems to keep three bytes per group of signals: the state (FF00), a value to force (FF01) and
which bits to force (FF02). GDS sets the same bit in the last two to switch something and clears the last
one to hand the output back. That is read off the definitions, nobody has confirmed it on a car.

Three things have to hold before anything is written:
  - the test has exactly that shape. Others, like the simulated crash signal, are left out
  - the BCM's variant byte is the one the definition asks for
  - the variant is in CONFIRMED_VARIANTS
"""
import re
from dataclasses import dataclass
from xml.etree.ElementTree import Element

from data_types import ActuationTestNode, Module
from frames import Framing, Request, parse_request

READ, WRITE = 0x50, 0x51

#: system ids of definitions whose tests may run. Add one only after a recording from a real car showed
#: that this BCM answers, reports the variant byte and gives plausible live data
CONFIRMED_VARIANTS: frozenset[str] = frozenset()

#: left out even if they have the right shape
EXCLUDED = re.compile(r'crash|airbag|starter|immobili', re.IGNORECASE)


@dataclass(frozen=True)
class VariantCheck:
    """A byte in the BCM's EEPROM. By https://opengk.org/index.php?title=Body_Control_Module it is 55 on
    2.0 cars with SMARTRA and AA on the V6"""
    request: Request
    expected: int


def variant_check(ecu: Element, framing: Framing | None) -> VariantCheck | None:
    """None if the definition doesn't say what to expect, as in the older BCM0 ones"""
    if framing != Framing.BCM:
        return None
    for node in ecu.findall('commset/startcomm/requestnode'):
        request = parse_request(node.get('request'), framing)
        expected = re.fullmatch(r'X{10}([0-9A-F]{2})', (node.get('response') or '').upper())
        if request is not None and request.service == READ and len(request.pdu) == 3 and expected:
            return VariantCheck(request, int(expected.group(1), 16))
    return None


def output_bit(test: ActuationTestNode) -> int | None:
    """The bit a test switches, None if it doesn't have the known shape"""
    nodes = [*test.start_requests, *test.stop_requests]
    if len(test.start_requests) != 3 or len(test.stop_requests) != 1 or any(x.request is None for x in nodes):
        return None
    state, mask, value, release = (x.request.pdu for x in nodes)
    if [len(state), len(mask), len(value), len(release)] != [3, 4, 4, 4] or state[0] != READ \
            or {mask[0], value[0], release[0]} != {WRITE}:
        return None
    address = int.from_bytes(state[1:3], 'big')
    bits = mask[3]
    shape = (
        int.from_bytes(value[1:3], 'big') == address + 1 and int.from_bytes(mask[1:3], 'big') == address + 2
        and release[1:3] == mask[1:3] and release[3] == 0 and value[3] == bits and bits.bit_count() == 1)
    return bits if shape else None


def bcm_tests(module: Module) -> list[ActuationTestNode]:
    """The tests that could run on a confirmed BCM"""
    if module.communication_setup.framing != Framing.BCM:
        return []
    return [x for x in module.actuation_tests if output_bit(x) is not None and not EXCLUDED.search(x.name)]


def allowed_writes(module: Module) -> frozenset[bytes]:
    """Exactly what these tests write, byte for byte"""
    return frozenset(
        node.request.pdu for test in bcm_tests(module) for node in [*test.start_requests, *test.stop_requests]
        if node.request.service == WRITE)
