"""Independent magnetic-circuit checks using artificial constant B-H curves."""
from math import log, pi

import pytest

from dcsj.yd_bridge import closed_permeance
from dcsj.yd_magnetics import solve
from dcsj.yd_math import State, YDCalculationError


def circuit(slot=1, poles=4):
    table = [0.] * 693
    table[:13] = [1.4] * 13
    table[142:238] = [factor for factor in (.1, .2, .3, .4, .5, .6) for _ in range(16)]
    table[238:287] = [8.] * 49
    s = State(table)
    s.pi, s.P, s.HP = pi, poles, 1
    s.F, s.U1, s.Ikw = 60, 240, 2.5
    s.D1, s.Di1, s.D2, s.Di2, s.dk = 230, 140, 139.2, 46, 0
    s.pi_Q1, s.pi_Q2 = pi / 48, pi / 40
    s.Q1_P, s.Q2_P = 48 / poles, 40 / poles
    s.Tp, s.Lg, s.Leff = pi * 140 / poles, .55, 114
    s.L1 = s.L2 = 110
    s.hs0, s.hs1, s.hs2, s.hs = 1, 1.2, 12, 16.7
    s.bs1, s.bs2, s.Rs = 4, 5, 2.5
    s.Zc = slot
    s.hr0, s.hr1, s.hr2, s.hr12, s.hr3, s.hr, s.rr = .7, .9, 6, 1.2, 5, 14.5, 0
    s.br1, s.br2, s.br3, s.br4 = 4, 2, 4.5, 3
    return s


@pytest.mark.parametrize('slot', range(1, 9))
def test_rotor_saturation_conserves_flux_and_combines_the_correct_sections(slot):
    s = circuit(slot)
    estimate = solve(s, 1.25, .9, 640)
    assert abs(estimate - s.Ft) <= .001
    for flux, area in [(s.Bg, s.Ag), (s.Bts, s.Ast), (s.Btru, s.Art)]:
        assert flux * area == pytest.approx(s.Fa * 140)
    if slot <= 3:
        assert s.Arl == s.Btrl == s.Hrl == s.Lrl == 0
    else:
        assert s.Btrl * s.Arl == pytest.approx(s.Fa * 140)
    upper = s.Lrt * (.4 if slot in (5, 6, 7) else 1)
    lower = s.Lrl * (.4 if slot == 5 else 1)
    assert s.ATrt == pytest.approx(.8 * (upper + lower))
    assert s.AT == pytest.approx(s.ATg * s.Ft + s.ATsc + s.ATrc)
    assert s.Im == pytest.approx(.74 * s.P * s.AT / 640)


@pytest.mark.parametrize('poles,c1,c2', [(2, .1, .4), (4, .2, .5), (6, .3, .6), (8, .3, .6)])
def test_yoke_tables_and_two_pole_bore_correction(poles, c1, c2):
    s = circuit(poles=poles)
    solve(s, 1.25, .9, 640)
    assert (s.c1, s.c2) == pytest.approx((c1, c2), abs=1e-5)
    bore = s.Di2 / 3 if poles == 2 else s.Di2
    assert s.hc2 == pytest.approx((s.D2 - bore) / 2 - s.hr)


def test_impossible_tooth_width_is_rejected():
    s = circuit()
    s.br1 = 15
    with pytest.raises(YDCalculationError, match='齿宽'):
        solve(s, 1.25, .9, 640)


def test_straight_bridge_looks_up_height_and_current_density_in_column_major_table():
    s = circuit()
    s.Zs2, s.b02_signed, s.hr0 = 0, -1.6, .8
    s.table[55:59] = [.1, .2, .3, .4]
    s.table[59 + 12 + 4] = 3.5
    assert closed_permeance(s, 40) == pytest.approx(3.5)


def test_inclined_bridge_preserves_original_width_across_rated_and_starting_currents():
    s = circuit()
    s.Zs2, s.b02_signed = pi / 6, -1.6
    expected = .07 * log(30 * 1.4142 / .16 / .024) / .000474 / 1.256 / 1.4142 / 30
    assert closed_permeance(s, 30) == pytest.approx(expected)
    assert 0 < closed_permeance(s, 500) < closed_permeance(s, 200)
    assert s.b02 == pytest.approx(.16)
    assert s.b02_signed == pytest.approx(-1.6)
