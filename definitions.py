"""The vehicle list and the module definitions, without any user interaction."""
from dataclasses import dataclass, field

from data_types import Module
from guided_tests import IgnitionData, load_ignition_data
from selection import load_ecu, load_vehicles
from special_functions import SpecialFunction, load_special_functions


@dataclass
class System:
    group: str              # ENGINE, ESP, ...
    name: str               # Unleaded EOBD, ABS/ESP, ...
    ecu_codes: list[str]    # one of these is fitted


@dataclass
class Vehicle:
    name: str
    #: year -> engine -> systems
    years: dict[str, dict[str, list[System]]] = field(default_factory=dict)


def load_vehicle_list(use_kia: bool) -> list[Vehicle]:
    vehicles = []
    for element in load_vehicles(use_kia):
        vehicle = Vehicle(element.get('modeldesc'))
        try:
            years = element[0][0][0][0][0]  # manufacturer, language, vehicle type, model vin
        except IndexError:
            continue
        for year in years:
            engines = vehicle.years.setdefault(year.get('modelyr'), {})
            for engine in year:
                engines[engine.get('enginedesc')] = [
                    System(group.get('sysitemdesc'), system.get('syssubitemdesc'),
                           list(dict.fromkeys(x.get('ecucode') for x in system)))
                    for group in engine for system in group]
        vehicles.append(vehicle)
    return vehicles


@dataclass
class Definition:
    code: str
    module: Module
    functions: list[SpecialFunction]
    ignition: IgnitionData | None = None


_cache: dict[str, Definition | None] = {}


def load_definition(code: str) -> Definition | None:
    """None if there is no usable definition for this ECU code"""
    if code not in _cache:
        element = load_ecu(code)
        definition = None
        if element is not None:
            module = Module.from_xml(element)
            if module.communication_setup is not None:
                definition = Definition(
                    code, module, load_special_functions(element, module.communication_setup.framing),
                    load_ignition_data(element, module))
        _cache[code] = definition
    return _cache[code]
