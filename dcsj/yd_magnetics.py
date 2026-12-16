"""YD 单一极数下的齿部饱和迭代、轭部磁路与励磁电流。

长度以 mm 计，磁密以 G 计，查 B-H 曲线得到的磁场强度为 A/cm。
State 在每次赋值时保留单精度，局部量只在原程序的中间存储点舍入。
"""

from .yd_math import State, YDCalculationError, f32, field, lookup, lookup2


_SATURATION = tuple(f32(1 + i * f32(.05)) for i in range(13))
_YOKE_FLUX = tuple(f32(f32(12.4) + i * f32(1.55)) for i in range(4))
_YOKE_HEIGHT = (0., *(f32(f32(.05) + i * f32(.1)) for i in range(3)))


def _tooth_width(top: float, bottom: float) -> float:
    """变截面齿的等效宽度，窄端占 2/3。"""
    if min(top, bottom) <= 0:
        raise YDCalculationError("齿宽不足，请检查槽宽、槽深、槽数和铁心直径")
    return f32((2 * min(top, bottom) + max(top, bottom)) / 3)


def _rotor_geometry(s: State) -> tuple[float, float]:
    """设置上下齿段的等效宽度及磁路长，另返回两段校核磁密采用的宽度。"""
    s.bt3 = s.Lrl = 0.
    if s.Zc <= 4:
        pitch = f32((s.D2 - (s.hr0 + s.hr1) * 2) * s.pi_Q2)
        top = f32(pitch - s.br1)
        bottom = f32(pitch - s.hr2 * s.pi_Q2 * 2 - (s.br3 if s.Zc == 4 else s.br2))
        s.bt2 = _tooth_width(top, bottom)
        s.Lrt = s.rr / 3 + s.hr1 + s.hr2
        if s.Zc != 4:
            return bottom, 0.
        deep = f32((s.D2 - s.hr * 2) * s.pi_Q2 - s.br4)
        s.bt3 = _tooth_width(deep, bottom)
        s.Lrl = s.hr3
        return bottom, deep

    # 双笼槽的上、下部按各自的截面计算，hr12 为两笼之间的连接槽高。
    if s.Zc == 8:
        top = f32((s.D2 - s.hr0 * 2) * s.pi_Q2 - s.br1)
        bottom = f32((s.D2 - (s.hr0 + s.hr2) * 2) * s.pi_Q2 - s.br1)
        s.bt2 = _tooth_width(top, bottom)
    else:
        s.bt2 = (s.D2 - s.hr0 * 2 - s.br1) * s.pi_Q2 - s.br1
        bottom = s.bt2
    s.Lrt = s.hr2
    s.Lrl = s.hr3
    if s.Zc == 5:
        s.bt3 = (s.D2 - (s.hr3 / 2 + s.hr0 + s.hr2 + s.hr12) * 2) * s.pi_Q2 - s.br3
        deep = s.bt3
    else:
        if s.Zc == 6:
            upper_depth = s.br3 / 2 + s.hr0 + s.hr2 + s.hr12
            lower_depth = s.hr - s.br4 / 2
            s.Lrl = (s.br3 + s.br4) / 3 + s.hr3
        else:
            upper_depth = s.hr0 + s.hr2 + s.hr12
            lower_depth = s.hr
        upper = f32((s.D2 - upper_depth * 2) * s.pi_Q2 - s.br3)
        deep = f32((s.D2 - lower_depth * 2) * s.pi_Q2 - s.br4)
        s.bt3 = _tooth_width(upper, deep)
    if min(s.bt2, s.bt3) <= 0:
        raise YDCalculationError("双笼转子齿宽不足，请检查转子槽尺寸")
    return bottom, deep


def _rotor_field(s: State, bottom: float, deep: float) -> None:
    flux = s.Fa * s.Fs
    s.Btru = flux / s.Art * 100
    s.Hrt = field(s, s.Btru)
    s.Btrmu = s.Btru if s.Zc in (5, 6, 7) else flux / bottom / s.L2 / s.Q2_P * 100
    if s.Arl:
        s.Btrl = flux / s.Arl * 100
        s.Hrl = field(s, s.Btrl)
        s.Btrml = s.Btrl if s.Zc == 5 else flux / deep / s.L2 / s.Q2_P * 100
    else:
        s.Btrl = s.Hrl = s.Btrml = 0.

    upper, lower = s.Hrt * s.Lrt, s.Hrl * s.Lrl
    if s.Zc == 5:
        s.ATrt = (upper + lower) * f32(.4) / 10
    elif s.Zc in (6, 7):
        s.ATrt = (upper * f32(.4) + lower) / 10
    else:
        s.ATrt = (upper + lower) / 10


def _yoke_factor(s: State, start: int, flux: float, height: float) -> float:
    # 两套 3×4×4 的轭部修正系数表，每套按 2 极、4 极、6 极及以上分组。
    offset = start + 16 * (min(int(s.P / 2), 3) - 1)
    rows = [s.table[i:i + 4] for i in range(offset, offset + 16, 4)]
    factor = lookup2(_YOKE_FLUX, _YOKE_HEIGHT, rows, f32(flux * f32(.001)), f32(height / s.Tp))
    return max(f32(.1), min(f32(.7), factor))


def _yokes(s: State) -> None:
    s.hc1 = (s.D1 - s.Di1) / 2 + s.Rs / 3 - s.hs
    s.Lsc = (s.D1 - s.hc1) * s.pi / 2 / s.P
    bore = f32(s.Di2 / 3) if s.P == 2 and s.Di2 < 150 else s.Di2
    s.hc2 = (s.D2 - bore) / 2 - s.dk * 2 / 3 + s.rr / 3 - s.hr
    s.Lrc = (s.hc2 + bore) * s.pi / 2 / s.P
    if min(s.hc1, s.hc2) <= 0:
        raise YDCalculationError("轭高不足，请检查定转子直径、槽深和通风孔尺寸")
    s.Asc = s.hc1 * s.L1
    s.Arc = s.hc2 * s.L2
    s.Bys = s.Fa / s.Asc / 2 * 100
    s.Byr = s.Fa / s.Arc / 2 * 100
    s.c1 = _yoke_factor(s, 142, s.Bys, s.hc1)
    s.c2 = _yoke_factor(s, 190, s.Byr, s.hc2)
    s.Hsc = field(s, s.Bys)
    s.Hrc = field(s, s.Byr)
    s.ATsc = s.Hsc * s.c1 * s.Lsc / 10
    s.ATrc = s.Hrc * s.c2 * s.Lrc / 10


def solve(s: State, initial_saturation: float, voltage_ratio: float, effective_turns: float) -> float:
    """固定电势系数下求解励磁支路，返回本次使用的 Ft0 用于下次外迭代。"""
    s.Fa = voltage_ratio * s.U1 / effective_turns / s.F / 222 * 1e10
    s.Ag = s.Leff * s.Tp
    top = f32(((s.hs0 + s.hs1) * 2 + s.Di1) * s.pi_Q1 - s.bs1)
    bottom = f32(s.hs2 * s.pi_Q1 * 2 + s.bs1 - s.bs2 + top)
    s.bt1 = _tooth_width(top, bottom)
    s.Ast = s.bt1 * s.L1 * s.Q1_P
    s.Lst = s.Rs / 3 + s.hs1 + s.hs2
    bottom, deep = _rotor_geometry(s)
    s.Art = s.bt2 * s.L2 * s.Q2_P
    s.Arl = s.bt3 * s.L2 * s.Q2_P

    estimate = f32(initial_saturation)
    for attempt in range(51):
        s.Fs = lookup(_SATURATION, s.table[:13], estimate)
        s.Bg = s.Fa * s.Fs / s.Ag * 100
        s.ATg = s.Bg * s.Lg * f32(.08)
        s.Bts = s.Fa * s.Fs / s.Ast * 100
        s.Hst = field(s, s.Bts)
        s.ATstator = s.Hst * s.Lst / 10
        _rotor_field(s, bottom, deep)
        teeth = f32(s.ATstator + s.ATrt)
        s.Ft = (s.ATg + teeth) / s.ATg
        error = abs(s.Ft - estimate)
        if error <= f32(.001) or (attempt == 50 and error <= f32(.01)):
            break
        estimate = f32((estimate + s.Ft) / 2)
    else:
        raise YDCalculationError("齿部饱和系数迭代未收敛，请检查磁路尺寸与绕组匝数")

    _yokes(s)
    s.AT = s.ATsc + s.ATrc + s.ATg + teeth
    s.AT_ratio = s.AT / s.ATg
    s.Im = s.AT * s.P * f32(.74) / effective_turns
    s.im = s.Im / s.Ikw
    return estimate
