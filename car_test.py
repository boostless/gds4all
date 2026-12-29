"""The car test: go through everything that can be read, note what works, record all of it"""
import time
from collections.abc import Callable

from gkbus.exceptions import GkbusException

from connection import READ_ONLY_SERVICES, DiagnosticError, EcuConnection
from data_types import Module
from definitions import bcm_variants
from dtc_details import DtcReport
from frames import Framing
from recorder import Recorder
from vehicle_id import decode_vin, identify


def run_car_test(
    device, connect: Callable[[Module], EcuConnection], systems: list, recorder: Recorder, seconds: float,
    progress: Callable[[str, str], None], cancelled: Callable[[], bool],
    starting: Callable[[str, int, int], None] = lambda name, done, total: None,
) -> bool:
    """:param connect: creates a connection that refuses anything but reads
    :param systems: [(System, [Definition])]
    :param seconds: how long to sample live data of the engine
    :param progress: called with the name of a step and its result
    :param starting: called with the name of a step before it, how many are done and how many there are
    :return: False if it was cancelled
    """
    def report(name: str, result: str) -> None:
        recorder.step(name, result)
        progress(name, result)

    report('Adapter', device.description())
    read_voltage = getattr(device, 'battery_voltage', None)
    if read_voltage is not None:
        try:
            volts = read_voltage()
            recorder.write('battery', volts=volts)
            report('Battery', '{:.1f} V'.format(volts))
        except GkbusException as e:
            report('Battery', 'Failed: {}'.format(e))

    if cancelled():
        return False
    done, total = 0, 1 + sum(len(definitions) for _, definitions in systems)
    starting('Find the car', done, total)
    try:
        found = identify(connect)
        text = 'Engine ECU answers over {}'.format(found.framing.name)
        if found.vin:
            matches, _ = decode_vin(found.vin)
            text += ', VIN fits {}'.format(', '.join(map(str, matches)) or 'no vehicle in the list')
        else:
            text += ', no VIN'
        report('Find the car', text + (', ids {}'.format(', '.join(found.ids)) if found.ids else ''))
    except DiagnosticError as e:
        report('Find the car', 'Failed: {}'.format(e))

    for system, definitions in systems:
        for definition in definitions:
            if cancelled():
                return False
            name = '{} ({})'.format(system.title, definition.code)
            done += 1
            starting(name, done, total)
            connection = connect(definition.module)
            try:
                connection.connect()
            except DiagnosticError as e:
                report(name, 'Not connected: {}'.format(e))
                continue
            try:
                sampling = seconds if system.group == 'ENGINE' else 0
                if sampling:
                    starting('{}, live data for {:.0f} s'.format(name, sampling), done, total)
                report(name, _read_module(connection, definition, sampling, cancelled))
            finally:
                connection.disconnect()
    return not cancelled()


def _describe(report: DtcReport) -> str:
    text = '{} trouble codes'.format(len(report.dtcs))
    extras = [name for name, there in (
        ('details', report.details), ('freeze frame', report.freeze_frame), ('readiness', report.readiness)) if there]
    return text + (' with {}'.format(' and '.join(extras)) if extras else '')


def _read_module(connection: EcuConnection, definition, seconds: float, cancelled: Callable[[], bool]) -> str:
    """Every kind of reading by itself: one that fails says nothing about the others"""
    results = ['Connected']
    module = definition.module

    def attempt(what: str, read: Callable[[], str]) -> None:
        try:
            results.append(read())
        except DiagnosticError as e:
            results.append('{} failed: {}'.format(what, e))

    def variant() -> str:
        variants = bcm_variants(definition)
        if not variants:
            return 'variant cannot be told'
        found = connection.read_bcm_variant(variants[0].variant)
        names = [x.module.system_id for x in variants if x.variant.expected == found]
        return 'variant byte {:02X} ({})'.format(found, ', '.join(names) or 'unknown')
    if module.communication_setup.framing == Framing.BCM:
        attempt('variant', variant)
    if module.information:
        attempt('identification', lambda: '{} identification values'.format(len(connection.read_identification())))
    if module.dtc_readout is not None:
        attempt('trouble codes', lambda: _describe(connection.read_dtc_report(definition.dtc_layout)))

    nodes = [x for x in module.current_data if x.request and x.request.service in READ_ONLY_SERVICES[module.communication_setup.framing]]
    left_out = len(module.current_data) - len(nodes)

    def sample() -> str:
        count, started = 0, time.monotonic()
        while True:
            readings = connection.read_current_data(nodes)
            count += 1
            elapsed = time.monotonic() - started
            if elapsed >= seconds or cancelled():
                break
        good = sum(x is not None for x in readings.values())
        text = '{} of {} live values'.format(good, len(readings))
        return text + (', {:.1f} reads per second'.format(count / elapsed) if seconds else '')
    if nodes:
        attempt('live data', sample)
    if left_out:
        results.append('{} values left out, asking for them is not a plain read'.format(left_out))
    return ', '.join(results)
