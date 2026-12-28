"""What an engine ECU knows about its trouble codes beyond the code: when, how often, under which conditions.

  17 <code>   status, counter and operating hours of one code
  12 00 00    freeze frame: the conditions when a code was stored
  01 01       emission monitors (readiness), as in OBD-II but carried over KWP2000

The first two are in GDS' definitions, with the same layout Dante383 found in the Hi-Scan Pro firmware
(https://github.com/Dante383/cascade-rs, protocol/tiburon-2003-engine-l4.md). Readiness is only from there.
"""
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from data_types import CurrentDataNode, Dtc, Module, Reading
from frames import Framing
from utils import _get

DTC_INFORMATION = '1150'    # key of GDS' index, "DTC Information"
SIEMENS_DTCS = '100'        # functiontype DTC_INFO_SIEMENS
READ_STATUS, READ_FREEZE_FRAME = 0x17, 0x12
READINESS_REQUEST = b'\x01\x01'
ENGINE_ADDRESSES = {Framing.CAN: 0x7E0, Framing.KWP: 0x11}
#: 57 01 <code> <status>
CODE_OFFSET, STATUS_OFFSET = 2, 4
MINUTES_PER_STEP = 6


@dataclass(frozen=True)
class DetailLayout:
    """Offsets in the answer to 17, None for what the ECU doesn't have"""
    counter: int | None = None
    counter_add: int = 0
    #: of the 16 bit operating time when the code appeared, when codes were erased, and now
    detected: int | None = None
    erased: int | None = None
    now: int | None = None


#: K-line Siemens ECUs. GDS has no layout for them, this is the one from the Hi-Scan firmware, which is
#: also what GDS lists for later ones on CAN
SIEMENS_LAYOUT = DetailLayout(counter=10, detected=12, erased=14, now=16)


def detail_layout(ecu: Element, framing: Framing | None) -> DetailLayout | None:
    """None if the definition doesn't show that the ECU answers 17"""
    section = ecu.find('dtc')
    if framing == Framing.KWP and section is not None and section.get('functiontype') == SIEMENS_DTCS:
        return SIEMENS_LAYOUT
    function = next((x for x in ecu.findall('addfunction') if x.get('fuctionindex') == DTC_INFORMATION), None)
    if function is None or framing != Framing.CAN:
        return None
    for request in function.iter('request'):
        if request.get('requestvalue', '').upper() != '07$$0317####':
            continue
        counter, add, stamps = None, 0, []
        for response in request.findall('response'):
            offset = _get(response, 'startposition', 0, int) - 3  # counted from 1, after the CAN id
            size = _get(response, 'datasize', 0, int)
            if offset <= STATUS_OFFSET:
                continue
            if size == 1 and counter is None:
                rule = response.find('convrule')
                counter, add = offset, int(_get(rule, 'B', 0.0, float)) if rule is not None else 0
            elif size == 2:
                stamps.append(offset)
        return DetailLayout(counter, add, *(stamps if len(stamps) == 3 else ()))
    return None


@dataclass
class DtcDetail:
    count: int | None = None                # how often it was counted
    minutes_since: int | None = None        # operating time since it appeared
    minutes_since_erased: int | None = None


def decode_detail(pdu: bytes, code: int, layout: DetailLayout) -> DtcDetail | None:
    """None if this isn't about the code"""
    if len(pdu) <= STATUS_OFFSET or int.from_bytes(pdu[CODE_OFFSET:CODE_OFFSET + 2], 'big') != code:
        return None

    def word(offset: int | None) -> int | None:
        return int.from_bytes(pdu[offset:offset + 2], 'big') if offset is not None and len(pdu) >= offset + 2 else None

    def minutes(stamp: int | None) -> int | None:
        # the counter wraps around, so does the difference
        return None if stamp is None or now is None else ((now - stamp) & 0xFFFF) * MINUTES_PER_STEP
    now = word(layout.now)
    count = pdu[layout.counter] + layout.counter_add if layout.counter is not None and len(pdu) > layout.counter else None
    return DtcDetail(count if count is None or count >= 0 else None, minutes(word(layout.detected)), minutes(word(layout.erased)))


def hours(minutes: int) -> str:
    return '{} min'.format(minutes) if minutes < 60 else '{:.1f} h'.format(minutes / 60)


#: (name, byte and bit of "supported", byte and bit of "not complete") in A B C D, SAE J1979
MONITORS = [
    ('Misfire', 1, 0, 1, 4), ('Fuel system', 1, 1, 1, 5), ('Components', 1, 2, 1, 6),
    *((name, 2, bit, 3, bit) for bit, name in enumerate((
        'Catalytic converter', 'Heated catalytic converter', 'Evaporative system', 'Secondary air', 'A/C refrigerant',
        'Oxygen sensors', 'Oxygen sensor heaters', 'Exhaust gas recirculation'))),
]


@dataclass
class Readiness:
    mil: bool
    count: int
    monitors: list[tuple[str, bool]]    # the ones the car has, and whether they are complete

    @property
    def complete(self) -> bool:
        return all(x for _, x in self.monitors)


def decode_readiness(pdu: bytes) -> Readiness | None:
    if len(pdu) < 6 or pdu[:2] != b'\x41\x01':
        return None
    data = pdu[2:6]
    monitors = [
        (name, not data[done_byte] >> done_bit & 1)
        for name, byte, bit, done_byte, done_bit in MONITORS if data[byte] >> bit & 1]
    return Readiness(bool(data[0] & 0x80), data[0] & 0x7F, monitors)


def has_readiness(module: Module) -> bool:
    """Engine ECUs only, it means nothing to others"""
    setup = module.communication_setup
    return ENGINE_ADDRESSES.get(setup.framing) == setup.tx_id and module.dtc_readout is not None \
        and any(x.request.service == 0x18 for x in module.dtc_readout.requests)


@dataclass
class DtcReport:
    dtcs: list[Dtc]
    details: dict[str, DtcDetail] = field(default_factory=dict)    # by header
    freeze_frame: list[tuple[CurrentDataNode, Reading]] = field(default_factory=list)
    readiness: Readiness | None = None
