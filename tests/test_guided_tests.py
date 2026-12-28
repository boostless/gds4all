import pytest

from connection import DiagnosticError
from data_types import Reading
from definitions import load_definition
from guided_tests import TestRun, count_switches, fill_template, guided_tests


def by_name(code, start):
    return next(x for x in guided_tests(load_definition(code)) if x.name.startswith(start))


def play(run, samples, step=0.5):
    """samples: a function (time) -> {node name: value}"""
    when = 0.0
    while not run.done and when < 200:
        values = samples(when)
        run.add(when, {id(x): Reading('', values[x.name], b'') for x in run.nodes})
        when += step
    return '\n'.join(run.findings())


OK = {'Engine Speed': 850, 'Target Idle Speed': 850, 'Battery Positive Voltage': 14, 'Vehicle Speed': 0,
      'Engine Coolant Temperature Sensor': 90, 'Idle Speed Control Actuator': 30}


def test_templates():
    setup = load_definition('EHSC').module.communication_setup
    assert fill_template('82$$F12101CS', setup) == '8211F12101A6'
    assert fill_template('84$$F1307007XXCS', setup) == ''  # the value to send is not known


@pytest.mark.parametrize('code', ['EHSC', 'ES1G'])
def test_ignition_addresses(connect, code):
    connection, ecu = connect(code)
    data = load_definition(code).ignition
    # the same software version, listed in both definitions with different positions in the list
    assert [x.request.pdu.hex() for x in data.nodes[b'05104']] == ['2300f7a202', '2300f7a402', '2300f7a602', '2300f7a802']
    prepared = by_name(code, 'Ignition').prepare(connection)
    readings = connection.read_current_data(prepared.nodes)
    assert all(1.2 < x.value < 1.4 for x in readings.values()) and len(readings) == 4


def test_ignition_with_unknown_or_ambiguous_software(connect):
    connection, ecu = connect('EHSC')
    original = ecu.answer
    for version, message in ((b'99999', 'does not know'), (b'05109', 'two different places')):
        ecu.answer = lambda pdu, v=version: b'\x5A\x8DSIM-0' + v if pdu == b'\x1A\x8D' else original(pdu)
        with pytest.raises(DiagnosticError, match=message):
            by_name('EHSC', 'Ignition').prepare(connection)


def test_ignition_evaluation(connect):
    connection, _ = connect('EHSC')
    test = by_name('EHSC', 'Ignition')

    def burn(third):
        return lambda t: OK | {'Burn time cylinder {}'.format(i): third if i == 3 else 1.3 for i in range(1, 5)}
    assert 'within 20 %' in play(TestRun(test, test.prepare(connection)), burn(1.35))
    assert 'Cylinder 3 burns 38 % longer' in play(TestRun(test, test.prepare(connection)), burn(1.8))
    assert 'no burn time at all' in play(TestRun(test, test.prepare(connection)), lambda t: OK | {
        'Burn time cylinder {}'.format(i): 0 for i in range(1, 5)})


@pytest.mark.parametrize('code, scale', [('EHSC', 1000), ('ES1G', 1)])
def test_oxygen_evaluation(code, scale):
    test = by_name(code, 'Oxygen')

    def result(front, rear):
        return play(TestRun(test, test.prepare(None)), lambda t: OK | {
            'Oxygen Sensor-Bank1/Sensor1': front(t) * scale, 'Oxygen Sensor-Bank1/Sensor2': rear(t) * scale}, 0.2)

    def switching(t):
        return 0.8 if int(t) % 2 else 0.1

    def calm(t):
        return 0.65
    good = result(switching, calm)
    assert 'switches as it should' in good and 'converter' not in good
    assert 'hardly moves' in result(calm, calm)
    assert 'converter may be worn' in result(switching, switching)
    assert 'switches slowly' in result(lambda t: 0.8 if t > 20 else 0.1, calm)


def test_idle_evaluation():
    test = by_name('EHSC', 'Idle')
    assert 'steady' in play(TestRun(test, test.prepare(None)), lambda t: OK)
    assert '150 rpm too fast' in play(TestRun(test, test.prepare(None)), lambda t: OK | {'Engine Speed': 1000})
    assert 'uneven' in play(TestRun(test, test.prepare(None)), lambda t: OK | {'Engine Speed': 750 + 200 * (int(t * 2) % 2)})


def test_only_time_with_the_conditions_met_counts():
    test = by_name('EHSC', 'Idle')
    run = TestRun(test, test.prepare(None))
    assert 'Not enough readings' in play(run, lambda t: OK | {'Engine Coolant Temperature Sensor': 40})
    assert run.measured == 0 and run.met == [True, False, True]


def test_count_switches():
    assert count_switches([0.1, 0.8, 0.44, 0.46, 0.8, 0.1]) == 2
    assert count_switches([]) == 0


def test_no_tests_without_an_engine():
    assert guided_tests(load_definition('BCF1')) == []
