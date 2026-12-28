"""Finding out which car this is: ask the engine ECU for the VIN and look it up in GDS' vehicle list.

Many cars of this age don't store a VIN in the ECU. Then a VIN typed in from the registration
does the same.
"""
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from connection import DiagnosticError, EcuConnection
from data_types import CommunicationSetup, Module, Protocol
from definitions import load_vehicle_list
from frames import Framing
from selection import load_vehicles

VIN = re.compile(rb'(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])')
#: reads only. 1A 90 and 1A 88 are the current and original VIN, 09 02 is the OBD-II one
VIN_REQUESTS = (b'\x1A\x90', b'\x1A\x88', b'\x21\x91', b'\x1A\x80', b'\x09\x02')
#: what tells ECUs apart when there is no VIN: software and calibration ids
ID_REQUESTS = (b'\x1A\x8E', b'\x1A\x8D', b'\x1A\x8C', b'\x1A\x91')


@dataclass(frozen=True)
class VehicleMatch:
    brand: str
    model: str
    year: str
    engine: str

    def __str__(self) -> str:
        return ' '.join((self.brand, self.model, self.year, self.engine))


@dataclass
class Identification:
    framing: Framing            # how the engine ECU was reached
    vin: str | None = None
    ids: list[str] = field(default_factory=list)


def clean_vin(text: str) -> str | None:
    """The VIN without spaces and dashes, None if it can't be one"""
    text = re.sub(r'[\s-]', '', text).upper()
    return text if VIN.fullmatch(text.encode('ascii', 'replace')) else None


def _codes(element, name: str, size: int = 1) -> set[str]:
    text = re.sub(r'[^A-Z0-9]', '', (element.get(name) or '').upper())  # some lists lack their commas
    return {text[i:i + size] for i in range(0, len(text), size)}


def decode_vin(vin: str) -> tuple[list[VehicleMatch], bool]:
    """Vehicles of the GDS list this VIN fits.

    :return: the matches, and whether everything the list knows about the VIN agrees. If it
        doesn't, model, year and engine still do
    """
    exact, loose = [], []
    for brand, use_kia in (('Hyundai', False), ('Kia', True)):
        for zone in load_vehicles(use_kia):
            try:
                maker = zone[0]
                kind = maker[0][0]
                model = kind[0][0]
            except IndexError:
                continue
            if vin[1] not in _codes(maker, 'mfrvincode') or vin[3] not in _codes(model, 'modelvincode'):
                continue
            agrees = vin[0] in _codes(zone, 'geozonevincode') and vin[2] in _codes(kind, 'vehicletypevincode') \
                and vin[4:6] in _codes(model, 'modelsubvincode', 2)
            for year in model:
                if vin[9] not in _codes(year, 'modelyrvincode'):
                    continue
                for engine in year:
                    if vin[7] in _codes(engine, 'enginevincode'):
                        match = VehicleMatch(brand, zone.get('modeldesc'), year.get('modelyr'), engine.get('enginedesc'))
                        (exact if agrees else loose).append(match)
    return (exact, True) if exact else (loose, False)


def list_vehicles() -> list[VehicleMatch]:
    return [
        VehicleMatch(brand, vehicle.name, year, engine)
        for brand, use_kia in (('Hyundai', False), ('Kia', True))
        for vehicle in load_vehicle_list(use_kia) for year, engines in vehicle.years.items() for engine in engines]


def _engine_module(framing: Framing) -> Module:
    """Just enough of a definition to reach any engine ECU"""
    can = framing == Framing.CAN
    return Module('ENGINE', CommunicationSetup(
        tx_id=0x7E0 if can else 0x11, rx_id=0x7E8 if can else 0xF1, vss_channel='',
        protocol=Protocol.ISO_15765 if can else Protocol.ISO_14230, protocol_name=framing.value,
        supported_functions=[], framing=framing, kline_channel=None if can else 0x0010))


def identify(connect: Callable[[Module], EcuConnection]) -> Identification:
    """Read the VIN from the engine ECU, over CAN and then K-line.

    :param connect: creates the connection for a module, not opened
    :raises DiagnosticError: no engine ECU answered
    """
    found = None
    for framing in (Framing.CAN, Framing.KWP):
        connection = connect(_engine_module(framing))
        try:
            connection.connect()
        except DiagnosticError:
            continue
        try:
            result = Identification(framing)
            for request in VIN_REQUESTS:
                match = VIN.search(_try(connection, request))
                if match:
                    result.vin = match.group().decode()
                    return result
            texts = (_try(connection, x)[2:] for x in ID_REQUESTS)
            result.ids = [t for x in texts if (t := x.decode('latin-1').strip('\x00\xff ')) and t.isascii() and t.isprintable()]
            found = found or result
        finally:
            connection.disconnect()
    if found is None:
        raise DiagnosticError('No engine ECU answered, neither over CAN nor K-line')
    return found


def _try(connection: EcuConnection, request: bytes) -> bytes:
    try:
        return connection.execute(request)
    except DiagnosticError:
        return b''
