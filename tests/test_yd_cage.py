"""Synthetic common-end-ring circuits, independent of the private material data."""
from math import pi

import pytest

from dcsj import yd_cage
from dcsj.yd_math import State, YDCalculationError
from dcsj.yd_slots import rotor_area


def double_cage(slot):
    s = State(())
    s.pi, s.F, s.P, s.Q2 = pi, 60, 4, 40
    s.Q2_P, s.pi_Q2 = 10, pi / 40
    s.Zc, s.D2 = slot, 148
    s.b02_signed = s.b02 = 1.25
    s.br1, s.br2, s.br3, s.br4 = 5, 2, 4, 0 if slot == 5 else 3
    s.hr0, s.hr1, s.hr2, s.hr12 = 1.2, .75, 5, 1.5
    s.hr3, s.hr = (4 if slot == 5 else 9), 18
    s.L, s.Lr_eff, s.Leff = 120, 120, 121
    s.Sr = 0
    s.zfk, s.base, s.Lo2 = 450, 115, .042
    s.Tp, s.Lg, s.H2, s.Ft = 115, .62, .012, 1.25
    s.Sk, s.t1, s.t2 = .95, 11, 10.5
    s.X1, s.Cx = .075, .05
    rotor_area(s)
    return s


@pytest.mark.parametrize('slot', [5, 6, 7, 8])
def test_cages_share_end_ring_and_conserve_bar_current(slot):
    s = double_cage(slot)
    yd_cage.impedance(s)
    assert s.Sr == pytest.approx((s.SB + s.SB2) * s.Q2 / (.7 * pi * s.P))
    assert s.R2 == pytest.approx(s.Re + 1 / (1/s.R_upper + 1/s.R_lower))
    s.II2 = 225
    yd_cage.currents(s)
    assert s.I2_upper + s.I2_lower == pytest.approx(s.II2)
    assert s.J2 == pytest.approx(s.J2_lower)
    assert s.Jr == pytest.approx(s.II2 * s.Q2 / (s.P * pi * s.Sr))


@pytest.mark.parametrize('slot', [5, 6, 7, 8])
def test_start_uses_parallel_bar_impedance_and_corrects_shared_leakage_only(slot):
    s = double_cage(slot)
    yd_cage.impedance(s)
    lower = complex(s.r_lower, s.x_lower)
    bars = 1 / (1/s.r_upper + 1/lower)
    assert s.r2s == pytest.approx(bars.real + s.re)
    assert s.Xs2s * s.Cx == pytest.approx(bars.imag)
    s.dspu2, s.Xd2s, s.Xsks = .25, .3, .12
    yd_cage.start(s)
    common = (s.Sp_common - s.dspu2) * 3 * s.Lr_eff / s.Leff / s.Q2_P
    assert s.X2s == pytest.approx(bars.imag + (common + s.Xd2s + s.Xsks + s.Xe2) * s.Cx)


def test_closed_double_cage_is_rejected_before_generating_results():
    s = double_cage(6)
    s.b02_signed = -1.25
    with pytest.raises(YDCalculationError, match='b02'):
        yd_cage.impedance(s)
