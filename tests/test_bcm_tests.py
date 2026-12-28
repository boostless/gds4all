import pytest

import bcm_tests
import connection as connection_module
from bcm_tests import CONFIRMED_VARIANTS, allowed_writes, output_bit
from connection import EcuConnection, NoResponseError
from definitions import bcm_variants, load_definition
from simulator import SimulatedDevice

LAMP = 'Turn Signal Lamp-Left'


def named(module, name):
    return next(x for x in module.actuation_tests if x.name == name)


def writes(ecu):
    return [x.hex() for x in ecu.requests if x[0] == 0x51]


@pytest.fixture
def bcm():
    """bcm(simulated) -> (connection, simulated BCM). Not simulated: treated like a real one"""
    opened = []

    def factory(simulated=True, read_only=False):
        device = SimulatedDevice()
        device.simulated = simulated
        connection = EcuConnection(load_definition('BCF1N0').module, device=device, read_only=read_only)
        connection.connect()
        opened.append(connection)
        return connection, device.ecu
    yield factory
    for connection in opened:
        connection.disconnect()


def unlock(connection, code='BCF1N0'):
    definition = load_definition(code)
    return connection.unlock_bcm(definition.module, definition.variant)


def test_nothing_is_confirmed_yet():
    """Change this together with CONFIRMED_VARIANTS, and only with a recording from a car"""
    assert CONFIRMED_VARIANTS == frozenset()


def test_variants():
    assert {x.code: x.variant.expected for x in bcm_variants(load_definition('BCF1'))} == {'BCF1G0': 0xAA, 'BCF1N0': 0x55}
    assert bcm_variants(load_definition('BCM0')) == []


def test_only_tests_of_the_known_shape():
    module = load_definition('BCF1G0').module
    names = {x.name for x in bcm_tests.bcm_tests(module)}
    assert len(names) == 29 and LAMP in names
    assert not names & {'Crash Sensor Signal', 'Room Lamp', 'Starter Inhibit Relay'}
    assert output_bit(named(module, 'Crash Sensor Signal')) is None
    assert {x[0] for x in allowed_writes(module)} == {0x51}
    assert all(x[1] == 0xFF and x[3].bit_count() <= 1 for x in allowed_writes(module))
    assert bcm_tests.bcm_tests(load_definition('EHSC').module) == []


def test_locked_on_a_real_bcm(bcm):
    connection, ecu = bcm(simulated=False)
    assert 'not been confirmed' in unlock(connection)
    with pytest.raises(NoResponseError, match='not sent'):
        connection.start_actuation(named(connection.module, LAMP))
    assert writes(ecu) == []


def test_confirmed_variant_is_unlocked(bcm, monkeypatch):
    monkeypatch.setattr(connection_module, 'CONFIRMED_VARIANTS', frozenset({'BCF1N0'}))
    connection, _ = bcm(simulated=False)
    assert unlock(connection) is None


@pytest.mark.parametrize('simulated', [True, False])
def test_wrong_variant_stays_locked(bcm, monkeypatch, simulated):
    monkeypatch.setattr(connection_module, 'CONFIRMED_VARIANTS', frozenset({'BCF1N0', 'BCF1G0'}))
    connection, ecu = bcm(simulated)
    assert 'reports variant 55, the tests are for AA' in unlock(connection, 'BCF1G0')
    unlock(connection)
    ecu.memory[0x0843] = 0xFF
    assert 'reports variant FF' in unlock(connection)  # and what was allowed before is not any more
    with pytest.raises(NoResponseError, match='not sent'):
        connection.start_actuation(named(connection.module, LAMP))
    assert writes(ecu) == []


def test_read_only_and_unknown_stay_locked(bcm):
    assert 'only reads' in unlock(bcm(read_only=True)[0])
    assert 'does not say' in bcm()[0].unlock_bcm(load_definition('BCM0').module, None)


def test_switching_an_output(bcm):
    connection, ecu = bcm()
    assert unlock(connection) is None
    test = named(connection.module, LAMP)
    assert connection.start_actuation(test) == 'the BCM reports it as on'
    connection.stop_actuation(test)
    assert writes(ecu) == ['51ff0210', '51ff0110', '51ff0200']
    assert ecu.memory[0xFF02] == 0


def test_only_the_exact_writes_get_through(bcm):
    connection, ecu = bcm()
    assert unlock(connection) is None
    for pdu in ('51ff0211', '5108430f', '51ff3704', '51ff0802', '530000'):  # wrong bit, EEPROM, crash, starter, unknown
        with pytest.raises(NoResponseError, match='not sent'):
            connection.execute(bytes.fromhex(pdu))
    assert writes(ecu) == []
