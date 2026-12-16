"""Native numerical integration and legacy report readers using synthetic inputs."""
from copy import deepcopy
import hashlib
import subprocess

import pytest

from dcsj import yd_engine as engine


def design(scan=False):
    # Deliberately enter high speed first to check output labels independently.
    return {'aa':[50], 'windings':[{'cc':[2, 4, 90, 5, 95 if scan else 0, 60, 0, 0],
                                   'speeds':[{'dd':[2, 2, 220]}, {'dd':[1, 4, 380]}]}]}


def summary(poles, length=90, z=60, maximum='2.4'):
    power, voltage = (1, 380) if poles == 4 else (2, 220)
    return (f'* Power: {power}.00 (kw)  P: {poles}. U: {voltage}. F: 50. *\n'
            f'* Eff1=.8500 Pf1=.7800 Ist1=5.5 Tst1=1.3 Tm1={maximum} AJ=900. *\n'
            '* Eff0=.8300 Pf0=.8000 Ist0=6.5 Tst0=1.2 Tm0=1.9 *\n'
            f'* L = {length}. Z = {z}. Sf =.50 Im = 1.50 Sn = .02 *\n'
            '* Pcu=10.1 Pal=3.2 Pfe=2.3 Pfw=1.4 Ps=.5 *\n'
            '############\n')


def detail(poles):
    power, voltage = (1, 380) if poles == 4 else (2, 220)
    return (f'* Power: {power}.00 (kw)  P: {poles}. U: {voltage}. F: 50. *\n'
            '*    Eff       Pf        Tm       Tst       Ist       AJ       Sn     *\n'
            '*  .8500    .7800     2.40      1.30     5.50     900.0    .0200    *\n')


def test_report_returns_measured_speed_targets_and_losses_from_the_correct_poles():
    speeds = engine.parse_report(summary(2, maximum='3.7') + summary(4), design())
    low, high = speeds
    assert (low['label'], low['power_kw'], low['phase_voltage_v'], low['speed_index']) == ('低速', 1, 380, 2)
    assert low['metrics']['maximum_torque_ratio'] == 2.4
    assert low['targets']['maximum_torque_ratio'] == 1.9
    assert low['metrics']['speed_rpm'] == 1470
    assert low['details']['total_loss_w'] == 17.5
    assert (high['label'], high['metrics']['maximum_torque_ratio'], high['speed_index']) == ('高速', 3.7, 1)


def test_two_speed_sweeps_pair_by_geometry_even_when_solver_visits_high_speed_first():
    p = design(scan=True)
    text = summary(2, 90) + summary(2, 95, maximum='3.0') + summary(4, 90) + summary(4, 95, maximum='3.1')
    original, variants = engine._bind_reports(text, p, engine._scan_points(p))
    assert original == variants[0]['speeds']
    assert [(v['length_mm'], v['conductors_per_slot']) for v in variants] == [(90,60), (95,60)]
    assert [s['metrics']['maximum_torque_ratio'] for s in variants[1]['speeds']] == [3.1, 3.0]
    for invalid in (text.replace('L = 95.', 'L = 90.'), text.replace('L = 95.', 'L = 96.'), text + summary(2)):
        with pytest.raises(engine.YDCalculationError):
            engine._bind_reports(invalid, p, engine._scan_points(p))


def test_ambiguous_step_and_excessive_candidate_count_do_not_publish_an_arbitrary_design():
    p = design(scan=True)
    p['windings'][0]['cc'][2:5] = [90, .3, 90.3]
    with pytest.raises(engine.YDCalculationError, match='唯一对应'):
        engine._bind_reports((summary(2) + summary(4)) * 2, p, engine._scan_points(p))
    p['windings'][0]['cc'][2:5] = [1, 1, 17]
    with pytest.raises(engine.YDCalculationError, match='16'):
        engine._scan_points(p)


def test_missing_or_divergent_compact_and_detailed_results_report_a_calculation_error():
    text = summary(2) + summary(4)
    for invalid in (summary(2), summary(2) * 2, text.replace('U: 380.', 'U: 220.'),
                    text.replace('Tm1=2.4', 'Tm1=****'), text.replace('Pf1=.7800', 'Pf1=1.2')):
        with pytest.raises(engine.YDCalculationError):
            engine.parse_report(invalid, design())
    speeds = engine.parse_report(text, design())
    combined = detail(4) + detail(2)
    engine.verify_detail(combined, speeds)
    for incomplete in (detail(4), combined.replace('2.40', '****'), combined.replace('2.40', '3.20')):
        with pytest.raises(engine.YDCalculationError):
            engine.verify_detail(incomplete, speeds)


def native_design():
    low = [2, 4, 240, .83, .85, 6.2, 1.8, 2, 1, .02, .015, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    high = [3, 2, 240, .82, .86, 6.5, 1.4, 2, 2, .03, .02, 0, 0, 0, 0, 4, 0, 0, 0, 0, 0]
    return {
        'name': '合成变极绕组',
        'aa': [60, .95, 1, 2, .25, .05, .022, .045, -2, 0, 0],
        'bb': [36, 28, 178, 113, 40, .4, 3, .75, 30, 5, 7, 14,
               1, 1, 1, .6, 25, 5, 2.5, 0, 0, 17, 0, 240],
        'windings': [{'cc': [2, 8, 120, 0, 0, 50, 0, 0, 0, 1, .95, 0, 0, 0],
                      'speeds': [{'dd': high}, {'dd': low}]}],
    }


@pytest.fixture
def native_tables(tmp_path, monkeypatch):
    # Synthetic material, constant yoke and saturation factors. No catalog or executable.
    table = [0.] * 693
    table[:13] = [1.45] * 13
    table[107:114] = [.9, .8, .7, .6, .5, .4, .3]
    table[114:118] = [1.] * 4
    table[124:142] = [d / 10 for d in range(4, 22)]
    table[142:238] = [.4] * 96
    table[238:483] = [7.] * 245
    table[483:] = [24.] * 210
    data = (',\r\n'.join(map(str, table)) + ',\x1a').encode('ascii')
    monkeypatch.setattr(engine.yd_resources, 'CONST_SHA256', hashlib.sha256(data).hexdigest())
    (tmp_path / 'CONST').write_bytes(data)
    return tmp_path


def test_native_solves_both_speeds_in_process_and_preserves_inputs(native_tables, monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail('the native solver should not need a subprocess')

    monkeypatch.setattr(subprocess, 'Popen', deny)
    params = native_design()
    original = deepcopy(params)
    result = engine.calculate(params, native_tables)
    assert params == original
    assert result['engine'] == 'yd-python' and len(result['kernel_sha256']) == 64
    assert [x.name for x in native_tables.iterdir()] == ['CONST']
    low, high = result['speeds']
    assert (low['speed_index'], high['speed_index']) == (2, 1)
    assert low['metrics']['synchronous_speed_rpm'] == 1800
    assert high['metrics']['synchronous_speed_rpm'] == 3600
    assert low['targets']['maximum_torque_ratio'] == 2
    assert low['metrics']['maximum_torque_ratio'] == 1.97
    assert high['metrics']['maximum_torque_ratio'] == 7.63
    assert low['metrics']['efficiency'] == .7917 and high['metrics']['efficiency'] == .8873
    assert low['details']['mechanical_loss_w'] == 40
    assert high['details']['stray_loss_w'] == 60
    assert 'ATstator=' in result['report_text']
    for speed, printed in zip(result['speeds'], engine.parse_report(result['report_text'], params)):
        assert printed['metrics'] == speed['metrics']
        assert printed['targets'] == speed['targets']
        assert printed['details']['total_loss_w'] == speed['details']['total_loss_w']
        assert abs(1 / (1 + speed['details']['total_loss_w'] / (1000 * speed['power_kw']))
                   - speed['metrics']['efficiency']) < .0002
    params['bb'][5] += .05
    assert engine.calculate(params, native_tables)['speeds'] != result['speeds']


def test_native_scan_preserves_fractional_points_and_keeps_states_independent(native_tables):
    params = native_design()
    params['aa'][8] = 0
    params['windings'][0]['cc'][3:8] = [.25, 120.25, 50, 2, 52]
    result = engine.calculate(params, native_tables)
    assert 'ATstator=' not in result['report_text']
    assert len(result['variants']) == 4
    assert result['variants'][0]['speeds'] == result['speeds']
    for candidate in result['variants']:
        fixed = deepcopy(params)
        fixed['windings'][0]['cc'][2:8] = [candidate['length_mm'], 0, 0, candidate['conductors_per_slot'], 0, 0]
        assert engine.calculate(fixed, native_tables)['speeds'] == candidate['speeds']


def test_untrusted_or_missing_table_rejected_even_after_cached_calculation(native_tables):
    engine.calculate(native_design(), native_tables)
    (native_tables / 'CONST').write_bytes(b'changed')
    with pytest.raises(engine.YDEngineUnavailable, match='校验'):
        engine.calculate(native_design(), native_tables)
    with pytest.raises(engine.YDEngineUnavailable, match='导入'):
        engine.calculate(native_design(), native_tables / 'missing')


def test_single_bad_speed_returns_no_partial_history(client, monkeypatch, native_tables):
    monkeypatch.setattr(engine.yd_resources, 'engine_dir', lambda: native_tables)
    params = native_design()
    params['windings'][0]['speeds'][1]['dd'][11] = 2
    response = client.post('/api/v1/yd/calculate', json={'parameters': params})
    assert response.status_code == 422 and '4 极' in response.text
    assert client.get('/api/v1/yd/calculations').json()['total'] == 0


@pytest.mark.parametrize('slot', range(1, 9))
def test_supported_slots_produce_complete_printable_results(native_tables, slot):
    params = native_design()
    params['bb'][12] = slot
    if slot == 5:
        params['bb'][19:23] = [5.5, 0, 2, 0]
    elif slot >= 4:
        params['bb'][19:23] = [4, 3, 6 if slot == 4 else 2, 7]
    result = engine.calculate(params, native_tables)
    for speed in result['speeds']:
        assert speed['metrics']['starting_torque_ratio'] > 0
        assert ('lower_bar_current_density_a_mm2' in speed['details']) == (slot >= 5)


def test_printing_half_ties_agrees_with_yd_and_the_returned_loss_breakdown(native_tables):
    params = native_design()
    params['windings'][0]['speeds'][1]['dd'][0] = 1.25
    params['windings'][0]['speeds'][1]['dd'][10] = .025
    result = engine.calculate(params, native_tables)
    assert result['speeds'][0]['details']['stray_loss_w'] == 31.3
    assert 'Ps=31.3 ' in result['report_text']


def test_auxiliary_load_points_use_kw_and_do_not_modify_rated_results(native_tables):
    p = native_design()
    result = engine.calculate(p, native_tables)
    assert 'warnings' not in result
    for speed in result['speeds']:
        curve = speed['load_curve']
        assert [r['load_ratio'] for r in curve] == [1, .9, .75, .6, .5, .4, .25]
        assert curve[0]['efficiency'] == speed['metrics']['efficiency']
        assert curve[0]['current_a'] == speed['details']['current_a']
        assert len({r['mechanical_loss_kw'] for r in curve}) == 1
        for point in curve:
            assert abs(point['input_kw'] - point['power_kw'] - point['total_loss_kw']) < .006
    p['aa'][8] = 2
    compact = engine.calculate(p, native_tables)
    assert compact['speeds'] == result['speeds']
    assert 'KKW ' in compact['report_text'] and 'ATstator=' not in compact['report_text']
    p['aa'][8] = -1
    no_load_table = engine.calculate(p, native_tables)
    for rated, baseline in zip(no_load_table['speeds'], result['speeds']):
        assert rated['metrics'] == baseline['metrics'] and 'load_curve' not in rated


def test_unconverged_load_is_omitted_and_reported_with_its_speed(native_tables, monkeypatch):
    original = engine.yd_circuit._operating_point

    def fail_low_load(s):
        if s.P == 4 and s.kW < .6:
            raise engine.YDCalculationError('模拟不收敛')
        original(s)

    monkeypatch.setattr(engine.yd_circuit, '_operating_point', fail_low_load)
    result = engine.calculate(native_design(), native_tables)
    low, high = result['speeds']
    assert len(low['load_curve']) == 6 and len(high['load_curve']) == 7
    assert '25%' in result['report_text'] and '4 极' in result['warnings'][0]
    assert low['load_warning'] in result['warnings'][0]
