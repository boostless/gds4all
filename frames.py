"""Turning the hex strings of GDS definitions into requests and byte offsets.

GDS writes whole frames, 1-based and including the header:
  K-line  82 11 F1 21 01 A6        format+length, target, source, PDU, checksum
          80 40 F1 02 21 01 D5     the same with a separate length byte
  CAN     07E0 02 2101             CAN id, length, PDU
Response patterns use X as a wildcard nibble. Everything past this file works on
bare PDUs (service id first).
"""
import re
from dataclasses import dataclass

_HEX = re.compile(r'[0-9A-Fa-f]+')


@dataclass(frozen=True)
class Request:
    pdu: bytes
    target: int                 # K-line module address or CAN id
    source: int | None = None   # K-line tester address
    length_byte: bool = False   # K-line header style, some modules only take one of them

    @property
    def service(self) -> int:
        return self.pdu[0]


def parse_request(text: str | None, is_can: bool) -> Request | None:
    """None for empty, templated ($$, CS) or malformed requests."""
    text = (text or '').strip()
    if len(text) % 2 or not _HEX.fullmatch(text):
        return None
    raw = bytes.fromhex(text)

    if is_can:
        if len(raw) < 4 or raw[0] > 0x07:
            return None
        size = raw[2]
        pdu = raw[3:3 + size]
        if not size or len(pdu) != size:
            return None
        return Request(pdu, int.from_bytes(raw[:2], 'big'))

    if len(raw) < 5 or not raw[0] & 0x80:
        return None
    size = raw[0] & 0x3F
    if size:
        pdu = raw[3:3 + size]
        if len(pdu) != size or len(raw) < 3 + size:
            return None
        return Request(pdu, raw[1], raw[2])
    size = raw[3]
    pdu = raw[4:4 + size]
    if not size or len(pdu) != size:
        # some definitions leave the length byte out of StartCommunication
        if len(raw) == 5 and raw[3] == 0x81:
            pdu = b'\x81'
        else:
            return None
    return Request(pdu, raw[1], raw[2], True)


def response_header_size(pattern: str | None, request: Request | None, is_can: bool) -> int:
    """How many bytes come before the PDU in the frame GDS counts its positions in."""
    if is_can:
        return 2
    pattern = (pattern or '').upper()
    if request is not None:
        expected = '{:02X}'.format((request.service + 0x40) & 0xFF)
        if pattern[6:8] == expected:
            return 3
        if pattern[8:10] == expected:
            return 4
    return 4 if pattern.startswith('80') or pattern[6:8] == 'XX' else 3
