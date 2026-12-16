"""Numeric conventions and material interpolation for the dual-speed design."""
from bisect import bisect_right
from math import copysign, floor, isfinite
from struct import Struct


class YDCalculationError(ValueError):
    """Input is well formed but the design cannot be solved."""


_REAL = Struct('<f')


def f32(value):
    """Store a Fortran REAL value between successive engineering equations."""
    result = _REAL.unpack(_REAL.pack(value))[0]
    if not isfinite(result):
        raise YDCalculationError('双速计算出现非有限值，请检查尺寸和材料曲线')
    return result


def printed(value, digits):
    """The YD sheet rounds exact decimal ties away from zero (e.g. 11.25 W to 11.3 W)."""
    scale = 10 ** digits
    return copysign(floor(abs(value) * scale + .5) / scale, value)


class State:
    """Scratch quantities for one speed and one candidate. No global mutable state."""
    def __init__(self, table):
        self.table = table

    def __setattr__(self, name, value):
        if type(value) in (float, int):
            value = f32(value)
        object.__setattr__(self, name, value)


def _indices(axis, point):
    n = len(axis)
    if n < 3:
        return range(n)
    if axis[0] < axis[-1]:
        i = bisect_right(axis, point) - 1
    else:
        i = bisect_right([-t for t in axis], -point) - 1
    i = max(0, min(n - 2, i))
    if abs(axis[i] - point) < abs(axis[i + 1] - point):
        i -= 1
    start = max(0, min(n - 3, i))
    return range(start, start + 3)


def _polynomial(axis, values, point, indices):
    result = 0
    for i in indices:
        term = 1.
        for j in indices:
            if i != j:
                term = f32(term * (point - axis[j]) / (axis[i] - axis[j]))
        result = f32(result + term * values[i])
    return result


def lookup(xs, ys, x):
    """Local three-point interpolation. Extend the first/last segment linearly."""
    x = f32(x)
    if x < xs[0] or x > xs[-1]:
        i = 0 if x < xs[0] else len(xs) - 2
        return f32(ys[i] + (ys[i + 1] - ys[i]) * (x - xs[i]) / (xs[i + 1] - xs[i]))
    return _polynomial(xs, ys, x, _indices(xs, x))


def lookup2(xs, ys, rows, x, y):
    """Biquadratic interpolation, with rows indexed by the second variable."""
    x, y = f32(x), f32(y)
    xx, yy = _indices(xs, x), _indices(ys, y)
    vals = {i: _polynomial(ys, [row[i] for row in rows], y, yy) for i in xx}
    return _polynomial(xs, vals, x, xx)


# In kG. Both material curves use a finer interval above 12 kG.
_HIGH_B = tuple(f32(12 + i / 5) for i in range(35))
_FIELD_B = tuple(5 + i / 2 for i in range(14)) + _HIGH_B
_LOSS_B = tuple(range(5, 12)) + _HIGH_B


def field(s, flux_gauss):
    start = 238 + (int(s.HP) - 1) * 49
    return lookup(_FIELD_B, s.table[start:start + 49], flux_gauss * .001)


def loss(s, flux_gauss):
    start = 483 + (int(s.HP) - 1) * 42
    return lookup(_LOSS_B, s.table[start:start + 42], flux_gauss * .001)
