"""The vehicle list and the module definitions, without any user interaction."""
import os
import re
from dataclasses import dataclass, field

from bcm_tests import VariantCheck, variant_check
from data_types import Module
from dtc_details import DetailLayout, detail_layout
from guided_tests import IgnitionData, load_ignition_data
from selection import load_ecu, load_vehicles
from special_functions import SpecialFunction, load_special_functions
from utils import definition_path


GROUP_TITLES = {
    'ENGINE': 'Engine', 'AT': 'Automatic transmission', 'ESP': 'ABS / ESP', 'ABS': 'ABS', 'ABSESP': 'ABS / ESP',
    'TCS': 'Traction control', 'AIRBAG': 'Airbag', 'BCM': 'Body control', 'AHLS': 'Headlight levelling', 'IMMO': 'Immobilizer',
    'CODE': 'Remote key', 'EPS': 'Power steering', 'ECS': 'Suspension', 'CRUISE': 'Cruise control', 'AIRCON': 'Air conditioning',
    'TPMS': 'Tyre pressure', '4WD': 'Four-wheel drive', 'ETACS': 'Body electronics', 'PIC': 'Smart key', 'PTG': 'Power tailgate',
}


@dataclass
class System:
    group: str              # ENGINE, ESP, ...
    name: str               # Unleaded EOBD, ABS/ESP, ...
    ecu_codes: list[str]    # one of these is fitted

    @property
    def group_title(self) -> str:
        return GROUP_TITLES.get(self.group, self.group)

    @property
    def title(self) -> str:
        """Both names, unless they say the same"""
        if self.name.lower().replace(' ', '') in (self.group_title.lower().replace(' ', ''), self.group.lower()):
            return self.group_title
        return '{} / {}'.format(self.group_title, self.name)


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
    variant: VariantCheck | None = None     # Bosch BCM only
    dtc_layout: DetailLayout | None = None  # None if it can't tell more about its codes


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
                    load_ignition_data(element, module), variant_check(element, module.communication_setup.framing),
                    detail_layout(element, module.communication_setup.framing))
        _cache[code] = definition
    return _cache[code]


def bcm_variants(definition: Definition) -> list[Definition]:
    """The definitions a BCM code stands for, which its variant byte tells apart. load_definition()
    just takes the largest"""
    base = re.sub(r'[DGN]0$', '', definition.code)
    found = [load_definition(base + x) for x in ('D0', 'G0', 'N0') if os.path.isfile(definition_path(base + x + '.xml'))]
    return [x for x in found if x is not None and x.variant is not None]
