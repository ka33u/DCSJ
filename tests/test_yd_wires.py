"""Synthetic winding examples independent of the private model and material tables."""
from math import pi

import pytest

from dcsj.yd_math import State, YDCalculationError, f32
from dcsj.yd_wires import wires


def design(**changes):
    s = State([0.] * 124 + [f32(x / 10) for x in range(4, 22)])
    inputs = dict(Czn=2, hs1=1, hs2=14, bs1=5, bs2=7, Rs=3.5, pi=3.1415926,
                  HW=1, Si=.25, Wi=.06, ZZ=40, Sf0=0, jj=1, djj=.8, mm=1, dmm=1,
                  ez=0, D1=165, Di1=100, hs0=.6, hs=19.1, y1=8, P=4, Q1_P=9, bt1=4.2, L=120)
    for name, value in {**inputs, **changes}.items():
        setattr(s, name, value)
    wires(s)
    return s


def test_manual_gauges_use_bare_area_and_insulated_fill():
    s = design()
    assert s.Se == pytest.approx(89.993362)
    assert s.S == pytest.approx(pi * (.8**2 + 1) / 4)
    assert s.Sf == pytest.approx(40 * (.84**2 + 1.06**2) / s.Se)
    assert s.Lz == pytest.approx(254.198792)
    single = design(Czn=1)
    assert single.Se == pytest.approx(s.Se + 3)
    assert single.Lz == pytest.approx(single.L + 30 + 1.16 * single.Ty)


def test_automatic_selection_maximizes_copper_under_target():
    s = design(Sf0=.92, jj=0, djj=0, mm=0, dmm=0)
    assert (s.jj, s.djj, s.mm, s.dmm) == pytest.approx((1, .9, 1, 1))
    assert s.Sf == pytest.approx(40 * (.94**2 + 1.06**2) / s.Se)
    assert s.Sf <= s.Sf0
    s = design(Sf0=.81)
    assert (s.jj, s.djj, s.mm) == pytest.approx((2, .9, 0))
    with pytest.raises(YDCalculationError, match='目标槽满率'):
        design(Sf0=.001)


def test_two_windings_share_slot_cross_section_but_differ_in_coil_length():
    lower = design(ez=-1, ZZ=12)
    upper = design(ez=1, ZZ=12)
    assert upper.upper_height + upper.lower_height == pytest.approx(upper.hs2)
    assert upper.split_width == lower.split_width
    body = (upper.split_width + upper.bs2) * upper.lower_height / 2
    assert body + upper.cap_area == pytest.approx(upper.bundle_area)
    assert lower.Lz == pytest.approx(264.691528)
    assert upper.Lz == pytest.approx(249.584015)


@pytest.mark.parametrize('change', [{'jj': 1.5}, {'mm': -1}, {'djj': 0}, {'jj': 0, 'mm': 0}, {'Si': 5}])
def test_invalid_wire_or_slot_data_fails_before_calculating_resistance(change):
    with pytest.raises(YDCalculationError):
        design(**change)
