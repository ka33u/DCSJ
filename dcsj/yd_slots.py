"""YD rotor bar areas and specific slot leakage permeances."""
from math import log, pi

from .yd_math import State, YDCalculationError, f32


def rotor_area(s: State) -> None:
    """Compute each cage bar area and the end-ring dimensions."""
    if s.Zc not in range(1, 9):
        raise YDCalculationError('请核对转子槽型编号 Zc')
    s.SB_neck = (s.b02 + s.br1) * s.hr1 / 2
    s.SB_upper = (s.br1 + s.br2) * s.hr2 / 2
    s.SB_lower = (s.br3 + s.br4) * s.hr3 / 2
    s.SB2 = 0
    if s.Zc <= 4:
        top = s.br1**2 * s.pi / 8 if s.Zc == 3 else s.SB_neck
        bottom = s.SB_lower if s.Zc == 4 else f32(s.rr**2 * s.pi / 2)
        s.SB = top + s.SB_upper + bottom
        s.Dr = s.D2 - s.hr * (f32(1.2) if s.D1 <= 250 else 1.5)
    else:
        s.SB = s.br1 * s.hr2 if s.Zc == 8 else s.pi * s.br2**2 / 4
        if s.Zc == 5:
            s.SB2 = s.pi * s.br3**2 / 4
        elif s.Zc == 6:
            s.SB2 = s.hr3 * (s.br3 + s.br4) / 2 + s.pi * (s.br3 + s.br4) / 8
        else:
            s.SB2 = s.SB_lower
        s.Dr = s.D2 - 5
    if not s.Sr:
        s.Sr = (s.SB + s.SB2) / f32(0.7) / s.P / s.pi_Q2
    if s.SB <= 0 or s.Sr <= 0 or s.Dr <= 0 or (s.Zc >= 5 and s.SB2 <= 0):
        raise YDCalculationError('转子导条面积、端环面积和端环直径须为正，请核对槽型尺寸')


_PI = f32(pi)
_THIRD = f32(1 / 3)
_PARALLEL = f32(0.001)


def _trapezoid(top, bottom):
    """Width ratio, taper and flux integral for a linearly tapered slot."""
    if min(top, bottom) <= 0:
        raise YDCalculationError('计算槽比漏磁导时槽宽须大于零')
    ratio = f32(top / bottom)
    taper = f32(1 - ratio)
    # The analytic expression is singular for parallel walls.
    if abs(taper) < _PARALLEL:
        return ratio, taper, _THIRD
    series = log(ratio) / taper**4 + 0.5 / taper**2 + 1 / taper**3 + _THIRD / taper + 0.25
    return ratio, taper, f32(_THIRD - series * taper / 4)


def permeance(shape: float, top: float, bottom: float, height: float) -> float:
    """Specific permeance of a trapezoid with flat, round or two rounded ends."""
    ratio, taper, integral = _trapezoid(top, bottom)
    h = f32(height / bottom)
    mean = (1 + ratio) / 2
    if shape == 1:
        return f32(integral * h / mean**2)
    if h <= 0:
        raise YDCalculationError('圆底槽的有效槽身高须为正')
    arc = _PI / 8 / h
    correction = (2 * _PI**3 - 9 * _PI) / 1536 / h**3
    if abs(taper) < _PARALLEL:
        correction += arc**2 + arc
    else:
        correction += arc / 2 - arc / taper - (arc**2 / taper + arc / taper**2) * log(ratio)
    integral += f32(correction)
    if shape == 2:
        return f32(integral * h / (mean + arc)**2)
    shoulder = (1 - ratio**2) * arc + mean
    top_arc = (shoulder**2 * 2 * arc
               + shoulder * ratio**2 / 32 / h**2 * (3 * _PI**2 + 4)
               + (14 * _PI**3 + 39 * _PI) / 1536 * ratio**4 / h**3)
    return f32((integral + f32(top_arc)) * h / (mean + (ratio**2 + 1) * arc)**2)


def upper_permeance(top: float, bottom: float, height: float, lower_area: float, total_area: float) -> float:
    """Upper part of a stepped slot, including flux from the lower part."""
    ratio, taper, integral = _trapezoid(top, bottom)
    h = f32(height / bottom)
    self_term = f32(integral * height**3 * bottom)
    if abs(taper) < _PARALLEL:
        mutual = h * lower_area**2 + lower_area * height**2
    else:
        mutual = ((0.5 - (taper + log(ratio)) / taper**2) * lower_area * height**2
                  - h * lower_area**2 * log(ratio) / taper)
    return f32((f32(mutual) + self_term) / total_area**2)


def lower_permeance(top: float, bottom: float, height: float, total_area: float) -> float:
    """Lower part of a stepped slot, normalized by total conducting area."""
    _, _, integral = _trapezoid(top, bottom)
    return f32(integral * height**3 * bottom / total_area**2)
