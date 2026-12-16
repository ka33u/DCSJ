"""Analytic checks using synthetic slots and winding tables only."""
from math import pi, sin

import pytest

from dcsj.yd_geometry import geometry, winding
from dcsj.yd_math import State, YDCalculationError
from dcsj.yd_slots import lower_permeance, permeance, rotor_area, upper_permeance


def _sample():
    s = State(())
    s.pi = 3.1415925
    s.Q1, s.Q2, s.P = 48, 42, 4
    s.D1, s.Di1, s.g = 224, 147, .5
    s.L, s.Kfe, s.nk, s.Sk = 180, .96, 0, .75
    s.Zs1, s.Zs2, s.shoulder_degrees = pi / 6, pi / 4, 45
    s.b01, s.bs1, s.bs2, s.hs0, s.hs12 = 3, 6, 8, 1, 19
    s.Zc, s.b02_signed, s.b02 = 4, 2, 2
    s.br1, s.br2, s.br3, s.br4 = 4, 3, 7, 5
    s.hr0, s.hr12, s.hr3, s.Sr = 1, 9, 16, 0
    return s


def test_stepped_slot_preserves_signed_shoulder_and_closed_bridge():
    normal, closed = _sample(), _sample()
    closed.b02_signed, closed.shoulder_degrees = -2, -45
    for s in (normal, closed):
        geometry(s)
        rotor_area(s)
        assert s.D2 == 146 and s.hr == 26
        assert s.SB_lower == 96
        assert s.Sr == pytest.approx(s.SB * s.Q2 / (.7 * pi * s.P))
    assert normal.Kc2 > 1 and closed.Kc2 == 1
    assert normal.hr1 == pytest.approx(1)
    assert closed.hr1 == pytest.approx(2)
    assert normal.SB == pytest.approx(3 + 28 + 96)
    assert closed.SB == pytest.approx(6 + 24.5 + 96)


def test_ducts_reduce_effective_lengths_and_flat_bottom_has_no_radius():
    s = _sample()
    s.nk, s.bs2 = 2, -8
    geometry(s)
    assert s.bs2 == 8 and s.Rs == 0
    assert s.L1 == s.L2 == pytest.approx(160 * .96)
    assert s.Leff == pytest.approx(180 - 200 / (10 + 2.5 * .5))
    assert s.Ls_eff == pytest.approx(180 - 200 / (10 + 2.5 * 7))
    assert s.Lr_eff == pytest.approx(180 - 200 / (10 + 2.5 * 4.75))
    s.nk = 18
    with pytest.raises(YDCalculationError, match='通风道'):
        geometry(s)


@pytest.mark.parametrize('height', [1, 6, 17])
def test_splitting_a_rectangular_bar_does_not_change_permeance(height):
    width, total = 4, 19
    lower = total - height
    upper_part = upper_permeance(width, width, height, lower * width, total * width)
    lower_part = lower_permeance(width, width, lower, total * width)
    assert upper_part + lower_part == pytest.approx(total / (3 * width))
    assert permeance(1, width, width, total) == pytest.approx(total / (3 * width))


def test_whole_pitch_single_layer_and_explicit_winding_overrides():
    s = _sample()
    s.Czn, s.y1 = 1, 9
    s.W01 = s.W02 = s.W03 = s.W04 = 0
    winding(s)
    assert s.q == 4 and s.kp == 1
    assert s.kd == pytest.approx(.5 / 4 / sin(pi / 24))
    s.W01, s.W02, s.W03, s.W04 = .89, .79, .87, .018
    winding(s)
    assert (s.kd, s.Ku1, s.KL1, s.H1) == (s.W01, s.W02, s.W03, s.W04)
    assert s.kdp == s.kd
    s.W01 = 2
    with pytest.raises(YDCalculationError, match='W01'):
        winding(s)


def test_fractional_slots_use_pitch_samples_grouped_by_slot_count():
    s = _sample()
    s.Q1, s.P, s.Czn, s.y1 = 54, 12, 2, 3.375
    s.W01 = s.W02 = s.W03 = s.W04 = 0
    s.table = [0] * 13 + [2.25, 2, 1.75, 1.5, 1.25, 1, .75]
    s.table += [(10 * i + j) / 1000 for i in range(7) for j in range(5)]
    winding(s)
    assert s.q == 1.5
    assert s.kp == pytest.approx(sin(.75 * pi / 2))
    assert s.H1 == pytest.approx(.032)
