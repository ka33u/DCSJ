"""Per-speed equivalent circuit, rated operating point and starting performance.

Names follow the YD calculation sheet. Lowercase r and X are per unit, while
R is in ohms. Component leakage factors are multiplied by Cx exactly once.
"""
from bisect import bisect_left
from copy import copy
from functools import lru_cache
from math import cos, exp, hypot, sin, sqrt

from . import yd_cage, yd_geometry, yd_magnetics, yd_slots, yd_wires
from .yd_bridge import closed_permeance
from .yd_math import State, YDCalculationError, f32, lookup, loss
from .yd_parameters import AA, BB, CC, DD
from .yd_slots import lower_permeance, permeance, upper_permeance


@lru_cache(maxsize=256)
def _rotor_harmonic(slots_per_pole):
    total = 0.
    for order in range(1, 201):
        pair = 2 * slots_per_pole * order
        total = f32(total + 1 / (pair + 1)**2 + 1 / (pair - 1)**2)
    return total


def _stator_slot(s):
    s.Spu1 = s.hs0 / s.b01 + (2 * s.hs1 / (s.b01 + s.bs1) if s.Zs1 else f32(.785))
    if s.bs1 == s.bs2:
        s.Spu1 += (s.HW + s.Si - s.hs1) / s.bs1
    # In a shared slot the two windings occupy different parts of the taper.
    if s.ez < 0:
        if s.bundle_area <= s.cap_area:
            s.Spu1 += 2 * s.hs2 / (s.bs1 + s.bs2)
            s.SpL1 = (s.hs - s.hs0 - s.HW - s.Si) / s.bs1 / 3
        else:
            s.Spu1 += 2 * s.upper_height / (s.bs1 + s.split_width)
            if s.split_width == s.bs2:
                s.SpL1 = (s.bs2 + s.lower_height - s.HW - s.Si) / s.bs2 / 3
            else:
                s.SpL1 = permeance(2, s.split_width, s.bs2, s.lower_height)
    elif s.ez > 0:
        if s.bundle_area <= s.cap_area:
            if s.bs1 == s.bs2:
                s.SpL1 = (s.hs12 - s.HW - s.Si) / s.bs1 / 3
            else:
                s.SpL1 = permeance(1, s.bs1, s.bs2, s.hs2)
        elif s.bs1 == s.split_width:
            s.SpL1 = (s.upper_height + s.hs1 - s.HW - s.Si) / s.bs1 / 3
        else:
            s.SpL1 = permeance(1, s.bs1, s.split_width, s.upper_height)
    elif s.bs1 == s.bs2:
        s.SpL1 = (s.hs - s.hs0 - s.HW - s.Si) / s.bs1 / 3
    else:
        s.SpL1 = permeance(2 if s.Rs else 1, s.bs1, s.bs2, s.hs2)


def _stator(s):
    _stator_slot(s)
    k2 = f32(s.kdp**2)
    length = f32(s.Leff * k2)
    s.Sp1 = s.Ku1 * s.Spu1 + s.KL1 * s.SpL1
    s.Xs1 = s.Sp1 * s.Ls_eff / s.q / length
    s.Xd1 = s.Tp / s.Lg / f32(3.29) * s.H1 / s.Ft / k2
    if s.Czn == 2:
        s.Xe1 = (s.d + .5 * s.fd) * f32(1.2) / s.Leff
    elif s.q == 3 or s.P == 2:
        end = f32((s.Lz - s.Ty * f32(.64) - s.L) / length)
        s.Xe1 = end * f32(.67 if s.q == 3 else .47)
    else:
        s.Xe1 = (s.Lz - s.L) * f32(.2) / length
    s.X1 = (s.Xe1 + s.Xd1 + s.Xs1) * s.Cx
    s.R1 = (s.Q1 - s.qly) * s.Lo1 * s.Lz * s.ZZ / s.a**2 / s.S / 3 / 1000
    s.r1 = s.R1 / s.base


def _rotor(s):
    s.Xd2 = s.Tp / s.Lg / f32(3.29) * s.H2 / s.Ft
    s.Xsk = s.Xd2 * (s.Sk * s.t1 / s.t2)**2 / 2
    s.Xe2 = s.Dr / s.P * f32(.757) / s.Leff
    s.Spu2 = closed_permeance(s, s.II2) if s.b02_signed < 0 else s.hr0 / s.b02
    if s.Zc == 4:
        upper = upper_permeance(s.br1 if s.hr1 else s.b02, s.br2, s.hr2, s.SB_lower, s.SB)
        s.SpL2 = upper + lower_permeance(s.br3, s.br4, s.hr3, s.SB)
    else:
        s.SpL2 = permeance(s.Zc, s.br1, s.br2, s.hr2)
    if s.Zc != 3:
        s.SpL2 += 2 * s.hr1 / (s.b02 + s.br1)
    s.Sp2 = s.SpL2 + s.Spu2
    s.Xs2 = s.Sp2 * s.Lr_eff * 3 / s.Leff / s.Q2_P
    s.Re = s.Lo2 * s.Dr * s.zfk**2 * f32(.001911) / s.P**2 / s.Sr
    s.Rb = s.L * s.Lo2 * f32(1.04) * s.zfk**2 * f32(.003) / s.SB / s.Q2
    s.re = s.Re / s.base
    s.rb = s.Rb / s.base
    s.r2 = s.rb + s.re
    s.R2 = s.r2 * s.base
    s.X2 = (s.Xs2 + s.Xd2 + s.Xsk + s.Xe2) * s.Cx
    s.X = s.X1 + s.X2


def _currents(s):
    s.ip = 1 / s.Eff0
    s.Km = s.im * s.X1 + 1
    drop = f32(s.Km * s.X * s.ip)
    s.ix = (drop**2 + 1) * s.ip * drop
    s.ir = s.ix + s.im
    s.i1 = hypot(s.ir, s.ip)
    s.II1 = s.i1 * s.Ikw
    s.i2 = hypot(s.ix, s.ip)
    s.II2 = s.zfk * s.i2 * s.Ikw * 3 / s.Q2
    s.Ke0 = 1 - (s.ip * s.r1 + s.ir * s.X1)


def _losses(s):
    watts = f32(s.kW * 1000)
    s.J1 = s.II1 / s.a / s.S
    s.A1 = s.zf * s.II1 * 30 / s.pi / s.Di1
    s.AJ = s.A1 * s.J1
    if s.Zc >= 5:
        yd_cage.currents(s)
    else:
        s.J2 = s.II2 / s.SB
        s.Jr = s.II2 * s.Q2 / s.pi / s.P / s.Sr
    s.pcu1 = s.i1**2 * s.r1
    s.Pcu = s.pcu1 * watts
    s.pcu2 = s.i2**2 * s.r2
    s.Pal = s.pcu2 * watts
    s.no_load_emf = 2 - s.Km
    scale = f32((2 - s.Km) / s.Ke0)
    s.Bt0, s.Bc0 = s.Bts * scale, s.Bys * scale
    s.Wt = loss(s, s.Bt0) * f32(.001)
    s.Wc = loss(s, s.Bc0) * f32(.001)
    s.Vt = s.P * s.Ast * s.Lst * f32(.001)
    s.Vc = s.P * s.Asc * s.Lsc * f32(.002)
    s.Pt, s.Pc = s.Vt * s.Wt, s.Vc * s.Wc
    s.Pfe = (s.Kt * s.Pt + s.Ky * s.Pc) * (s.F / 50)**f32(1.33)
    s.pfe = s.Pfe / watts
    s.PsW, s.PfwW = s.Ps * watts, s.Pfw * watts
    s.pg = s.pcu1 + s.pcu2 + s.pfe + s.Pfw + s.Ps
    s.Pg = s.Pcu + s.Pal + s.Pfe + s.PfwW + s.PsW
    s.Eff1 = 1 - s.pg / f32(s.pg + 1)
    s.Pf1 = 1 / s.i1 / s.Eff1
    extra = f32(s.pfe - (s.Pt + s.Pc) / watts)
    s.Sn = s.pcu2 / (s.pcu2 + s.Ps + s.Pfw + extra + 1)
    s.Tm1 = (1 - s.Sn) / 2 / (hypot(s.r1, s.X) + s.r1)


def _stepped_bar(s, depth, resistance_factor, leakage_factor):
    s.XXo = 0
    factor = lookup((1, 1.5, 2, 2.5), s.table[114:118], s.br3 / s.br2)
    resistive = f32(factor * depth / resistance_factor)
    inductive = f32(factor * leakage_factor * depth)
    h = f32(resistive - s.hr1 - s.hr2)
    if h > 0:
        width = f32((s.br3 - s.br4) * (depth - resistive) / s.hr3 + s.br4)
        area = (s.br3 + width) * h / 2 + s.SB_neck + s.SB_upper
    else:
        h = f32(resistive - s.hr1)
        width = f32((s.br2 - s.br1) * h / s.hr2 + s.br1)
        area = (s.br1 + width) * h / 2 + s.SB_neck
    s.rro = s.SB / area
    h = f32(inductive - s.hr1 - s.hr2)
    if h > 0:
        width = f32((s.br3 - s.br4) * (depth - inductive) / s.hr3 + s.br4)
        lower = f32((s.br3 + width) * h / 2)
        area = f32(s.SB_neck + s.SB_upper + lower)
        s.spl2s = (upper_permeance(s.br1, s.br2, s.hr2, lower, area)
                    + lower_permeance(s.br3, width, h, area))
    else:
        h = f32(inductive - s.hr1)
        width = f32((s.br2 - s.br1) * h / s.hr2 + s.br1)
        s.spl2s = permeance(1, s.br1, width, h)
    s.spl2s += s.hr1 * 2 / (s.b02 + s.br1)


def _skin_effect(s):
    depth = f32(s.hr - s.hr0)
    k = sqrt(s.F / s.Lo2) * depth * f32(.001987)
    s.Kcc = k
    twice = f32(k * 2)
    pos, neg = f32(exp(k * 2)), f32(exp(-twice))
    sh, ch = f32((pos - neg) / 2), f32((pos + neg) / 2)
    divisor = f32(ch - cos(twice))
    resistance = f32((sh + f32(sin(twice))) * s.Kcc / divisor)
    leakage = f32((sh - f32(sin(twice))) * 1.5 / divisor / s.Kcc)
    if s.Zc == 4:
        _stepped_bar(s, depth, resistance, leakage)
    else:
        width = f32(s.br1 - (s.br1 - s.br2) * leakage)
        reduced = permeance(1, s.br1, width, f32(s.hr2 * leakage))
        s.XXo = reduced / permeance(1, s.br1, s.br2, s.hr2)
        s.spl2s = s.XXo * s.SpL2
        ratio = f32(s.br1 / s.br2)
        s.rro = (ratio + 1) * resistance**2 / (2 * resistance * ratio - ratio + 1)
    s.r2s = (1 + (s.L - 10 * s.nk) * (s.rro - 1) / s.L) * s.rb + s.re


def _starting(s, estimate):
    s.ATst = ((s.kdp * s.kd * s.Q1 / s.Q2 + s.Ku1) * estimate * s.ZZ * s.II1
              / s.a * sqrt(s.no_load_emf) * f32(.707))
    aperture = f32(sqrt(s.g / (s.t1 + s.t2)) * 2.5 + f32(.64))
    s.BL = s.ATst / f32(.16) / s.g / aperture
    b = f32(s.BL * f32(1e-5))
    if b < f32(.15):
        s.kz = f32(.974) - (b - f32(.15)) * f32(.173)
    else:
        s.kz = lookup(_SATURATION_B, s.table[107:114], b)
    s.Cs1 = (s.t1 - s.b01) * (1 - s.kz)
    s.Cs2 = (s.t2 - s.b02) * (1 - s.kz)
    s.dspu1 = (s.hs1 * f32(.58) + s.hs0) / s.b01 * s.Cs1 / (1.5 * s.b01 + s.Cs1)
    s.sp1s = (s.Spu1 - s.dspu1) * s.Ku1 + s.KL1 * s.SpL1
    s.Xs1s = s.sp1s / s.Sp1 * s.Xs1
    s.Xd1s = s.kz * s.Xd1
    s.X1s = (s.Xd1s + s.Xs1s + s.Xe1) * s.Cx
    s.Xd2s, s.Xsks = s.kz * s.Xd2, s.kz * s.Xsk
    s.dspu2 = s.hr0 / s.b02 * s.Cs2 / (s.Cs2 + s.b02)
    if s.Zc >= 5:
        yd_cage.start(s)
    else:
        opening = (closed_permeance(s, f32(estimate * s.II2)) if s.b02_signed < 0
                   else f32(s.Spu2 - s.dspu2))
        s.sp2s = s.spl2s + opening
        s.Xs2s = s.sp2s / s.Sp2 * s.Xs2
        s.X2s = (s.Xs2s + s.Xd2s + s.Xsks + s.Xe2) * s.Cx
    s.Xst = s.X1s + s.X2s
    s.rst = s.r1 + s.r2s
    s.zst = hypot(s.rst, s.Xst)
    s.Ist1 = s.Ikw / s.zst / s.II1
    s.Tst1 = s.r2s / s.zst**2 * (1 - s.Sn)


_SATURATION_B = tuple(f32(i * f32(.2)) for i in range(1, 8))


def _converged(value, estimate, attempt, label, limit=.01):
    error = abs(value - estimate)
    if error < f32(.001):
        return True
    if attempt < 50:
        return False
    if error > f32(limit):
        raise YDCalculationError(f'{label}迭代未收敛，请核对电压、匝数和槽型尺寸')
    return True


def solve(table, aa, bb, cc, dd):
    s = State(table)
    for schema, values in ((AA, aa), (BB, bb), (CC, cc), (DD, dd)):
        for spec, value in zip(schema, values):
            setattr(s, spec['key'], value)
    if s.HP not in range(1, 6):
        raise YDCalculationError('硅钢片代号 HP 须为 1–5 的整数')
    if s.Zc not in range(1, 9):
        raise YDCalculationError('转子槽型 Zc 须为 1–8 的整数')
    if min(s.Lo1, s.Lo2, s.b01, abs(s.b02), s.bs1, abs(s.bs2), s.br1, s.br2) <= 0:
        raise YDCalculationError('请核对定转子电阻率、槽口和槽宽')
    s.pi = 3.1415925
    s.shoulder_degrees = s.Zs2
    s.Zs1 = s.Zs1 * s.pi / 180
    s.Zs2 = abs(s.Zs2 * s.pi / 180)
    s.b02_signed, s.b02 = s.b02, abs(s.b02)
    yd_geometry.winding(s)
    yd_geometry.geometry(s)
    if min(s.hs2, s.hr2) <= 0 or (s.Zc == 4 and min(s.br3, s.br4, s.hr3) <= 0):
        raise YDCalculationError('请核对定转子槽身高度和下槽尺寸')
    s.H2 = _rotor_harmonic(s.Q2_P)
    s.Ft0 = 1.25
    s.Ke1 = 1 - f32(.07) / s.ata / s.Pf
    s.Eff0 = s.ata
    _operating_point(s)
    if s.Zc <= 4:
        _skin_effect(s)
    estimate = s.Ist
    for attempt in range(51):
        _starting(s, estimate)
        if _converged(s.Ist1, estimate, attempt, '起动电流', .05):
            break
        estimate = s.Ist1
    _material_totals(s)
    return s


_GAUGE_LIMITS = tuple(map(f32, (.6, .7, .8, 1, 1.2, 1.4)))


def _material_totals(s):
    """Mass in kg and the legacy material index Fx at the sheet's fixed rates."""
    copper = s.Lo1 <= f32(.03)
    rates = (10.8, 10., 9.7, 9.4, 9.2, 8.8, 8.4) if copper else (13.5, 12.9, 12.5, 12.2, 11.9, 11.6, 11.3)
    mass_factor = f32(s.ZZ * s.Q1 * s.Lz * f32(9.345e-6 if copper else 2.97e-6))
    s.Gcu = s.S * mass_factor
    s.Gal = (s.pi * s.Dr * s.Sr * 2 + s.L * (s.SB + s.SB2) * s.Q2) * f32(2.7e-6)
    s.Gfe = s.L1 * s.D1**2 * f32(7.8e-6)
    s.Gcukw, s.Gfekw = s.Gcu / s.kW, s.Gfe / s.kW
    wire = sum(d**2 * n * f32(rates[bisect_left(_GAUGE_LIMITS, d)])
               for n, d in ((s.jj, s.djj), (s.mm, s.dmm)))
    s.Fx = wire * s.pi * mass_factor / 4 + s.Gfe * f32(1.4) + s.Gal * 3


def _operating_point(s):
    """Converge the EMF and efficiency at the current output power."""
    s.Ikw = s.kW / f32(.003) / s.U1
    s.base = s.U1 / s.Ikw
    s.II2 = s.ZZ * s.Q1 / 3 / s.a * s.kW * 1000 / s.U1 / s.Q2 / s.ata
    s.zf = (s.Q1 - s.qly) * s.ZZ / s.a / 3
    s.zfk = s.zf * s.kdp
    s.Cx = s.F * s.kW * s.Leff * s.zfk**2 * f32(2.63e-6) / s.P / s.U1**2
    if not s.Kt:
        s.Kt, s.Ky = 2.5, 2
    # Re-evaluate the magnetic circuit only when the estimated EMF changes.
    # The efficiency pass re-enters here if a changed current moves the EMF.
    for efficiency_step in range(51):
        for voltage_step in range(51):
            if voltage_step or not efficiency_step:
                s.Ft0 = yd_magnetics.solve(s, s.Ft0, s.Ke1, s.zfk)
                yd_slots.rotor_area(s)
                if voltage_step == 0 and efficiency_step == 0:
                    yd_wires.wires(s)
                _stator(s)
                if s.Zc >= 5:
                    yd_cage.impedance(s)
                else:
                    _rotor(s)
            _currents(s)
            if _converged(s.Ke0, s.Ke1, voltage_step, '电势系数'):
                break
            s.Ke1 = (s.Ke0 + s.Ke1) / 2
        _losses(s)
        if _converged(s.Eff1, s.Eff0, efficiency_step, '效率'):
            break
        s.Eff0 = s.Eff1


def load_points(rated):
    """Continue from the previous load's EMF, saturation and efficiency estimates.

    The mechanical loss is held constant in watts. Only shaft power and its
    dependent quantities change, and the rated snapshot remains untouched.
    """
    working = copy(rated)
    ratio = 1.
    for index in range(7):
        if index:
            if index == 1:
                ratio = f32(.9)
            else:
                ratio = f32(ratio - f32(.1 if index in (4, 5) else .15))
            working.kW = ratio * rated.kW
            working.Pfw = rated.Pfw * rated.kW / working.kW
            try:
                _operating_point(working)
                if not (0 < working.Eff1 <= 1 and 0 < working.Pf1 <= 1
                        and 0 <= working.Sn < 1 and working.Tm1 > 0):
                    raise YDCalculationError('负载下的性能指标无效')
            except (ArithmeticError, ValueError) as exc:
                # The auxiliary continuation cannot invalidate a solved rated speed.
                # Later points depend on this one, so never extrapolate past a failure.
                raise YDCalculationError(f'{ratio:.0%} 负载未得到有效解，负载表仅列出已收敛点。') from exc
        yield ratio, copy(working)
