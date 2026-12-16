"""闭口转子槽的槽口比漏磁导，额定和起动工况共用。"""
from math import asin, atan, cos, exp, log, sin, sqrt, tan

from .yd_math import State, YDCalculationError, f32, lookup2


_CURRENT_SCALE = f32(1 / 3)
_CURRENT_AXIS = tuple(
    f32(1 / i ** _CURRENT_SCALE)
    for i in (20, 40, 60, 80, 100, 300, 500, 700, 1000, 2000, 3000, 4000)
)
_MU = f32(1.256)
_H0 = f32(.024)
_SLOPE = f32(.000474)
_PEAK = f32(1.4142)
_PI = f32(3.1415925)
_KNEE = 22000.
_OFFSET = 21000.


def _straight(s: State, current: float) -> float:
    """平肩槽按桥厚/槽宽、电流线密度查表。"""
    ratio = f32(s.hr0 / s.br1)
    loading = f32(current / s.br1 * 10)
    rows = [s.table[i:i + 48:12] for i in range(59, 71)]
    return lookup2(s.table[55:59], _CURRENT_AXIS, rows, ratio, 1 / loading ** _CURRENT_SCALE)


def _bridge_section(width: float, height: float, slope: float, peak: float) -> tuple[float, float, float]:
    """以 100 G 步距求跨过电流峰值的首个磁密及其饱和区深度。"""
    a = f32(f32(_KNEE * f32(.06)) - 2 * _OFFSET + 20680)
    b = f32(f32(_KNEE * f32(.53)) - _OFFSET + 10340)
    c = f32(f32(_KNEE * f32(1.06)) - 2 * _OFFSET + 20680)
    # 超过可解区间时二次方程失去实根，不能无限递增。
    for step in range(1000):
        flux = _KNEE + step * 100
        factor = a / slope
        linear = f32((flux - _KNEE) * height / slope + (flux - _KNEE - _OFFSET) * width)
        constant = f32((flux - _KNEE) * width * height)
        half = linear / 2 / factor
        discriminant = f32(half * half - constant / factor)
        if discriminant < 0:
            break
        depth = f32(-half + sqrt(discriminant))
        excitation = f32(b / _MU * depth / slope)
        limit = f32((flux - _OFFSET) / _MU * width + c / _MU * depth / slope)
        if peak <= limit:
            return f32((flux - _OFFSET) / _MU * width), depth, excitation
        a, b, c = f32(a + 94), f32(b + 47), f32(c + 94)
    raise YDCalculationError("闭口槽磁桥计算未收敛，请检查槽口宽度、桥厚和导条电流")


def _integral(angle: float, half_tangent_squared: float) -> float:
    return (2 * (cos(angle) - 1) - 2 * log(f32(sin(angle))) * cos(angle)
            + 2 * log(2) + log(half_tangent_squared))


def _saturated(s: State, height: float, current: float) -> float:
    slope = tan(s.Zs2)
    upper, depth, lower = _bridge_section(s.b02, height, slope, f32(current * _PEAK))
    if depth <= 0 or lower <= 0:
        raise YDCalculationError("闭口槽磁桥的饱和区深度无效")

    knee_field = exp(_SLOPE * _KNEE)
    angle = f32(asin(s.b02 * _H0 * knee_field / upper))
    half_tan = tan(angle / 2)
    upper_integral = _integral(angle, f32(half_tan * f32(half_tan)))
    # 上段第二项沿用 YD 中的 mm 桥厚，其他长度按 cm 计。
    upper_permeance = f32(
        upper_integral * (height * 2 / _PI / _SLOPE / _MU / upper)
        + s.hr0 * (1 - cos(angle)) * 4 / _PI / _SLOPE / _MU / upper * log(f32(upper / _H0 / s.b02))
        + (_PI - angle * 2) * (height / _PI / s.b02)
        + height * _OFFSET * 4 / _PI / _MU / upper ** cos(angle)
    )

    ratio = _H0 * depth * knee_field / lower / slope
    theta = atan(ratio / sqrt(1 - f32(ratio) ** 2))
    angle = f32(theta)
    lower_integral = _integral(angle, f32(tan(theta / 2) ** 2))
    span = 2 * height + depth
    lower_permeance = f32(
        lower_integral * (span / 2 / _PI / _SLOPE / _MU / lower)
        + (sin(2 * angle) - 2 * angle + _PI) * (span / 4 / _PI / depth) * tan(angle)
        + (1 - cos(angle)) * span / _PI / _SLOPE / _MU / lower * log(f32(lower / _H0 / depth * slope))
    )
    return f32(lower_permeance * upper_permeance / (lower_permeance + upper_permeance) * f32(.95))


def closed_permeance(s: State, current: float) -> float:
    """导条电流以 A 计。斜肩闭口槽沿用原式将有效槽口宽 b02 转成 cm。"""
    if current <= 0 or s.b02_signed >= 0 or s.br1 <= 0:
        raise YDCalculationError("闭口槽需要正的导条电流、转子槽宽和负号标记的槽口宽度")
    if s.Zs2 == 0:
        return _straight(s, current)
    s.b02 = abs(s.b02_signed) / 10
    height = f32(s.hr0 / 10)
    log_loading = log(f32(current) * _PEAK / s.b02 / _H0)
    if log_loading * f32(1 / _SLOPE) < _KNEE:
        return f32(height / _SLOPE / _MU / _PEAK / f32(current) * log_loading)
    return _saturated(s, height, current)
