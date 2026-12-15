"""Synthetic reports exercise the DOS output contract without installing any private file."""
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


def test_mismatched_legacy_program_is_rejected_before_starting_emulator(tmp_path):
    bad = tmp_path / 'renamed.dat'
    bad.write_bytes(b'unknown DOS resource')
    with pytest.raises(engine.YDEngineUnavailable, match='校验'):
        engine._stage(tmp_path, bad, 'YD.EXE', engine._KERNEL_HASH)
    assert not (tmp_path/'YD.EXE').exists()
