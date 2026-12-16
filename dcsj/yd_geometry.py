"""YD winding factors, slot geometry and effective air gap (lengths in mm)."""
from math import gcd, hypot, pi, sin, tan

from .yd_math import State, YDCalculationError, f32, lookup2


def _integer_harmonic(q, pitch):
    """Harmonic leakage for an integral number of slots per pole and phase."""
    # The harmonic routine has its own, slightly more precise, single-precision π.
    angle = f32(pi)
    kdp = f32(0.5 / q / sin(angle / 6 / q) * sin(pitch * angle / 2))
    short = f32((1 - pitch) * q * 3)
    if pitch < f32(2 / 3):
        z = f32(short - q)
        correction = 2 * z / q / 3 - 2 * z**3 / q / 3 + 3 * q * z + z*z
        divisor = 4
    else:
        correction = short / q / 4 - short**3 / q / 4 + 1.5 * short**2
        divisor = 3
    q2 = f32(q*q)
    return f32((5 * q2 + 1 - correction) * (angle**2 / 18) / q2 / divisor - kdp**2)


def _harmonic(table, q, pitch):
    if q == int(q):
        return _integer_harmonic(q, pitch)
    if q > 2.5:
        lo = int(q)
        hi_value = _integer_harmonic(lo + 1, pitch)
        return hi_value + (_integer_harmonic(lo, pitch) - hi_value) * (lo + 1 - q)**2
    # CONST stores five pitch samples consecutively for each fractional q.
    slots = table[13:20]
    pitches = [f32(f32(0.1) * i + f32(0.45)) for i in range(1, 6)]
    rows = [table[20 + i:55:5] for i in range(5)]
    return lookup2(slots, pitches, rows, q, pitch)


def _alternate_winding(s: State, pitch: float) -> None:
    """Negative W01 selects the wide phase belt formula."""
    span = f32(1 - abs(s.Q1 / s.P - s.y1) * s.P / s.Q1)
    if span >= f32(2 / 3):
        s.Ku1, s.KL1 = 0.75, 0.81
    else:
        s.Ku1, s.KL1 = span * 1.125, span * f32(0.84) + 0.25
    s.kd = sin(s.pi / 3) / (s.Q1 * 2 / s.P / 3) / sin(s.pi / s.Q1 * s.P / 2)
    s.kdp = s.kd * s.kp
    slots = 2 * s.q
    shift = f32(abs((1 - pitch) * 1.5))
    if f32(2 / 3) <= pitch <= f32(4 / 3):
        factor = 1.25 - (shift**2 - 1 / slots**2)
    else:
        factor = (0.75 - (2.5 - shift) * shift) * shift + (1.5 - shift) / slots**2 + 1.125
    s.H1 = factor * (s.pi**2 / 18) - s.kdp**2


def winding(s: State) -> None:
    """Compute the winding factors for one speed, then apply explicit DD overrides."""
    if s.W01 == 2:
        raise YDCalculationError('W01=2 需要额外绕组数据，常规变极绕组不支持此选项')
    s.q = s.Q1 / s.P / 3
    full_pitch = s.Czn == 1 and s.q == int(s.q)
    pitch = 1.0 if full_pitch else f32(s.y1 * s.P / s.Q1)
    s.kp = abs(sin(s.pi * pitch / 2))
    if s.W01 < 0:
        _alternate_winding(s, pitch)
    else:
        if pitch <= f32(1 / 3):
            s.Ku1, s.KL1 = 0.75 * pitch, (9 * pitch + 4) / 16
        elif pitch <= f32(2 / 3):
            s.Ku1, s.KL1 = (6 * pitch - 1) / 4, (18 * pitch + 1) / 16
        else:
            s.Ku1, s.KL1 = 0.75 * pitch + 0.25, (9 * pitch + 7) / 16
        s.H1 = _harmonic(s.table, s.q, pitch)
        # The numerator of q in lowest terms is the repeating distribution group.
        group = s.Q1 / gcd(int(s.Q1), 3 * int(s.P))
        s.kd = s.W01 if s.W01 > 0 else 0.5 / group / sin(s.pi / 6 / group)
        s.kdp = s.kd * s.kp
    if s.W02 > 0:
        s.Ku1 = s.W02
    if s.W03 > 0:
        s.KL1 = s.W03
    if s.W04 > 0:
        s.H1 = s.W04


def _carter(pitch, opening, gap, open_slot=False):
    aperture = f32(5 * gap + opening if open_slot else f32(4.4) * gap + 0.75 * opening)
    product = pitch * aperture
    if product <= opening**2:
        raise YDCalculationError('槽口宽度与齿距、气隙不匹配，无法计算气隙系数')
    return product / (product - opening**2)


def _effective_lengths(s: State) -> None:
    if not s.nk:
        s.Leff = s.L + 2 * s.g
        s.Ls_eff = s.Lr_eff = s.L
    else:
        sections = {1: 2, 2: 2, 3: 2, 5: 3}.get(s.Zc, 4)
        width = s.br1 + s.br2 + s.br3 + s.br4
        s.Lr_eff = s.L - 100 * s.nk / (10 + width * 2.5 / sections)
        s.Ls_eff = s.L - 100 * s.nk / (10 + (s.bs1 + s.bs2) * 2.5 / 2)
        s.Leff = s.L - 100 * s.nk / (10 + s.g * 2.5)
    s.L1 = s.L2 = (s.L - 10 * s.nk) * s.Kfe
    if s.L1 <= 0:
        raise YDCalculationError('径向通风道占用长度过大，请核对 nk 和铁心长度 L')


def _rotor_slot(s: State) -> None:
    # The signed input selects the shoulder width. The perimeter uses the
    # magnitude of the angle even for a one-sided shoulder.
    s.hr1 = (s.br1 - s.b02) * tan(s.Zs2) * (1 if s.shoulder_degrees < 0 else 0.5)
    if s.Zc == 3:
        s.hr1 = s.br1 / 2
    s.hr2 = s.hr12 - s.hr1 if s.Zc <= 4 else s.br1
    if s.Zc == 5:
        s.hr3 = s.br3
    s.rr = s.br2 / 2 if s.Zc in (2, 3) else 0
    if s.Zc == 6:
        s.rr = s.br4 / 2
    s.hr = s.hr0 + s.hr1 + s.hr2 + s.hr3 + s.rr
    if s.Zc >= 5:
        s.hr += s.hr12
    if s.Zc == 6:
        s.hr += s.br3 / 2

    upper = hypot(2 * s.hr2, s.br1 - s.br2)
    if s.Zc in (1, 2):
        if not s.Zs2:
            raise YDCalculationError('转子槽型 1、2 的槽肩角 Zs2 不能为零')
        bottom = s.br2 if s.Zc == 1 else s.pi * s.br2 / 2
        s.rotor_perimeter = 2 * s.hr1 / sin(s.Zs2) + upper + bottom
    elif s.Zc == 3:
        s.rotor_perimeter = (s.br1 + s.br2) * s.pi / 2 + upper - s.b02
    elif s.Zc == 4:
        if s.Zs2:
            lower = hypot(2 * s.hr3, s.br3 - s.br4)
            s.rotor_perimeter = 2 * s.hr1 / sin(s.Zs2) + upper + lower + s.br3 - s.br2 + s.br4
        else:
            upper = hypot(s.hr12, s.br1 - s.br2)
            lower = hypot(s.hr3, s.br3 - s.br4)
            s.rotor_perimeter = s.br3 - s.br2 + upper + lower + s.hr12 + s.hr3


def geometry(s: State) -> None:
    """Set dimensions and Carter factors with Zs1 and |Zs2| supplied in radians."""
    s.Rs = max(0, s.bs2 / 2)
    s.bs2 = abs(s.bs2)
    s.pi_Q1, s.pi_Q2 = s.pi / s.Q1, s.pi / s.Q2
    s.Q1_P, s.Q2_P = s.Q1 / s.P, s.Q2 / s.P
    s.D2 = s.Di1 - 2 * s.g
    s.t1, s.t2 = s.Di1 * s.pi_Q1, s.D2 * s.pi_Q2
    s.skew_mm = s.Sk * s.t1
    s.Kc1 = _carter(s.t1, s.b01, s.g, s.b01 == s.bs1)
    s.Kc2 = 1 if s.b02_signed < 0 else _carter(s.t2, s.b02, s.g)
    s.Kc = s.Kc1 * s.Kc2
    s.Lg = s.Kc * s.g
    s.Tp = s.pi * s.Di1 / s.P
    _effective_lengths(s)
    if s.Zs1:
        s.hs1 = (s.bs1 - s.b01) / 2 * tan(s.Zs1)
    else:
        s.hs1 = s.bs1 / 2
        if s.hs1 > s.HW:
            s.hs1 = s.HW + s.Si
    s.hs2 = s.hs12 - s.hs1
    s.hs = s.hs0 + s.hs1 + s.hs2 + s.Rs
    _rotor_slot(s)
