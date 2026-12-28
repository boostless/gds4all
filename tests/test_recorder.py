import json

import pytest

from car_test import run_car_test
from connection import DiagnosticError, EcuConnection
from definitions import System, load_definition
from recorder import Recorder, ReplayDevice, hide_serial, read_recording
from simulator import SIMULATED_VIN, SimulatedDevice
from vehicle_id import identify

CODES = [('IMMO', 'IMMA'), ('ENGINE', 'EHSC'), ('ENGINE', 'ES1G'), ('ESP', 'ABS9'), ('AIRBAG', 'BAGI'), ('BCM', 'BCF1')]
REAL_VIN = SIMULATED_VIN[:-6] + b'123456'


@pytest.fixture(scope='module')
def recording(texts, tmp_path_factory):
    """A car test of a simulated car: (path, steps, requests sent)"""
    path, steps, sent = str(tmp_path_factory.mktemp('car') / 'car.jsonl'), [], []
    device = SimulatedDevice()
    recorder = Recorder(path, 'Hyundai HD COUPE(GK) 2007 G 2.0 DOHC')

    def connect(module):
        device.attach_module(module)
        device.ecu.vin = REAL_VIN

        def on_traffic(direction, pdu):
            recorder.traffic(module, direction, pdu)
            if direction == 'TX':
                sent.append((module.communication_setup.framing, pdu))
        return EcuConnection(module, device=device, on_traffic=on_traffic, read_only=True)
    systems = [(System(group, code, [code]), [load_definition(code)]) for group, code in CODES]
    assert run_car_test(device, connect, systems, recorder, 0.2, lambda *x: steps.append(x), lambda: False)
    recorder.finish()
    return path, steps, sent


def test_car_test(recording):
    path, steps, sent = recording
    results = dict(steps)
    assert 'VIN fits Hyundai HD COUPE(GK) 2007 G 2.0 DOHC' in results['Find the car']
    assert '3 trouble codes with details and freeze frame and readiness' in results['Engine / EHSC (EHSC)'] and '38 of 38 live values' in results['Engine / EHSC (EHSC)']
    assert 'not a plain read' in results['Immobilizer / IMMA (IMMA)']
    assert 'variant byte 55 (BCF1N0)' in results['Body control / BCF1 (BCF1)']
    assert len(steps) == 3 + len(CODES)
    assert not {pdu[0] for _, pdu in sent} & {0x14, 0x27, 0x2E, 0x30, 0x31, 0x34, 0x3B, 0x3D, 0x51}


def test_serial_number_is_not_recorded(recording):
    with open(recording[0], encoding='utf-8') as f:
        text = f.read()
    assert REAL_VIN.decode() not in text and REAL_VIN.hex() not in text and b'123456'.hex() not in text
    assert SIMULATED_VIN.hex() in text
    assert hide_serial(b'\x5A\x90' + REAL_VIN) == b'\x5A\x90' + SIMULATED_VIN
    assert hide_serial(b'39110-23700 ABC') == b'39110-23700 ABC'


@pytest.mark.parametrize('code', [x for _, x in CODES if x != 'IMMA'])
def test_replay_gives_the_same(recording, code):
    device = ReplayDevice(recording[0])
    live = EcuConnection(load_definition(code).module, device=SimulatedDevice())
    replay = EcuConnection(load_definition(code).module, device=device)
    live.connect()
    replay.connect()
    assert replay.read_identification() == live.read_identification()
    if replay.module.dtc_readout:
        assert [(x.header, x.status) for x in replay.read_dtcs()] == [(x.header, x.status) for x in live.read_dtcs()]
    assert all(replay.read_current_data(replay.module.current_data).values())
    assert device.battery_voltage() == 13.8


def test_replay_of_the_vin_and_of_missing_things(recording):
    device = ReplayDevice(recording[0])
    assert identify(lambda x: EcuConnection(x, device=device)).vin == SIMULATED_VIN.decode()
    with pytest.raises(DiagnosticError):  # not part of the recorded car
        EcuConnection(load_definition('ABSK').module, device=device).connect()
    connection = EcuConnection(load_definition('EHSC').module, device=device)
    connection.connect()
    with pytest.raises(DiagnosticError, match='rejected'):
        connection.execute(b'\x21\x55')
    connection.keep_alive()


def test_silence_and_refusals_are_replayed(tmp_path):
    path = str(tmp_path / 'silent.jsonl')
    module = load_definition('ES1G').module
    recorder = Recorder(path, '')
    recorder.traffic(module, 'TX', b'\x10\x90')
    recorder.finish()
    with pytest.raises(DiagnosticError, match='No response'):
        EcuConnection(module, device=ReplayDevice(path)).connect()


def test_cut_off_and_foreign_files(recording, tmp_path):
    with open(recording[0], encoding='utf-8') as f:
        text = f.read()
    cut = tmp_path / 'cut.jsonl'
    cut.write_text(text[:-9], encoding='utf-8')
    assert read_recording(str(cut))[0]['format'] == 1
    for content in ('', 'hello\n', '[]\n', '{"kind": "header", "format": 99}\n', json.dumps({'kind': 'x'}) + '\n'):
        cut.write_text(content, encoding='utf-8')
        with pytest.raises(ValueError):
            read_recording(str(cut))


def test_read_only_connection_refuses(connect):
    connection, ecu = connect('EHSC')
    connection.read_only = True
    before = len(ecu.requests)
    for pdu in (b'\x14\xFF\x00', b'\x30\x12\x07\xFF', b'\x31\x01', b'\x3B\x90'):
        with pytest.raises(DiagnosticError, match='not sent'):
            connection.execute(pdu)
    assert len(ecu.requests) == before
