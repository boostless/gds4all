"""Turning the hex strings of GDS definitions into requests and byte offsets.

GDS writes whole frames, 1-based and including the header:
  K-line KWP2000  82 11 F1 21 01 A6        format+length, target, source, PDU, checksum
                  80 40 F1 02 21 01 D5     the same with a separate length byte
  CAN             07E0 02 2101             CAN id, length, PDU
  ISO 9141-2      68 6A F1 B1 0E 82        fixed header, PDU, checksum. Answered with 48 6B <address>
  Bosch BCM       04 EA 50 FF 2B 68        length, tester, PDU, checksum. Answered with <length> EB
Response patterns use X as a wildcard nibble. Everything past this file works on
bare PDUs (service id first).
"""
import re
from dataclasses import dataclass
from enum import Enum

_HEX = re.compile(r'[0-9A-Fa-f]+')

ISO9141_HEADER = b'\x68\x6A\xF1'
ISO9141_RESPONSE = b'\x48\x6B'
BCM_TESTER, BCM_MODULE = 0xEA, 0xEB


class Framing(Enum):
    CAN = 'can'
    KWP = 'kwp'
    ISO9141 = 'iso9141'
    BCM = 'bcm'


@dataclass(frozen=True)
class Request:
    pdu: bytes
    target: int                 # K-line module address or CAN id
    source: int | None = None   # K-line tester address
    length_byte: bool = False   # K-line header style, some modules only take one of them

    @property
    def service(self) -> int:
        return self.pdu[0]


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def parse_request(text: str | None, framing: Framing | None) -> Request | None:
    """None for empty, templated ($$, CS) or malformed requests."""
    text = (text or '').strip()
    if framing is None or len(text) % 2 or not _HEX.fullmatch(text):
        return None
    raw = bytes.fromhex(text)
    return {
        Framing.CAN: _parse_can, Framing.KWP: _parse_kwp,
        Framing.ISO9141: _parse_iso9141, Framing.BCM: _parse_bcm,
    }[framing](raw)


def _parse_can(raw: bytes) -> Request | None:
    if len(raw) < 4 or raw[0] > 0x07:
        return None
    size = raw[2]
    pdu = raw[3:3 + size]
    if not size or len(pdu) != size:
        return None
    return Request(pdu, int.from_bytes(raw[:2], 'big'))


def _parse_kwp(raw: bytes) -> Request | None:
    if len(raw) < 5 or not raw[0] & 0x80:
        return None
    size = raw[0] & 0x3F
    if size:
        pdu = raw[3:3 + size]
        return Request(pdu, raw[1], raw[2]) if len(pdu) == size else None
    size = raw[3]
    pdu = raw[4:4 + size]
    if not size or len(pdu) != size:
        # some definitions leave the length byte out of StartCommunication
        if len(raw) == 5 and raw[3] == 0x81:
            pdu = b'\x81'
        else:
            return None
    return Request(pdu, raw[1], raw[2], True)


def _parse_iso9141(raw: bytes) -> Request | None:
    # nothing in the frame tells its length, the checksum is the only way to spot a truncated one
    if len(raw) < 5 or raw[:3] != ISO9141_HEADER or checksum(raw[:-1]) != raw[-1]:
        return None
    return Request(raw[3:-1], raw[1], raw[2])


def _parse_bcm(raw: bytes) -> Request | None:
    if len(raw) < 4 or raw[0] != len(raw) - 2 or raw[1] != BCM_TESTER or checksum(raw[:-1]) != raw[-1]:
        return None
    return Request(raw[2:-1], BCM_TESTER)


def response_header_size(pattern: str | None, request: Request | None, framing: Framing | None) -> int:
    """How many bytes come before the PDU in the frame GDS counts its positions in."""
    if framing in (Framing.CAN, Framing.BCM):
        return 2
    if framing == Framing.ISO9141:
        return 3
    pattern = (pattern or '').upper()
    if request is not None:
        expected = '{:02X}'.format((request.service + 0x40) & 0xFF)
        if pattern[6:8] == expected:
            return 3
        if pattern[8:10] == expected:
            return 4
    return 4 if pattern.startswith('80') or pattern[6:8] == 'XX' else 3
