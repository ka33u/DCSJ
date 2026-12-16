"""YD 双笼转子，适用于共用端环的 5–8 号槽。"""
from math import sqrt

from .yd_math import State, YDCalculationError, f32
from .yd_slots import permeance


def _leakage(s: State) -> None:
    # 共用槽口的磁导独立于上下笼并联支路。8 号为矩形上笼。
    s.Spu2 = 0
    if s.Zc == 8:
        s.Sp_common = s.hr0 / s.b02 + s.hr2 / s.br1 / 2
    else:
        s.Sp_common = s.hr0 / s.b02 + f32(.785)
    if s.Zc == 5:
        s.SpL2 = .623
    else:
        s.SpL2 = permeance(3 if s.Zc == 6 else 1, s.br3, s.br4, s.hr3)
    if s.Zc == 8:
        s.SpL2 += s.hr2 / s.br1 / 2 + s.hr12 / s.br2
    else:
        s.SpL2 += s.hr12 / s.br2 + f32(.783)
    scale = f32(s.Lr_eff * 3 / s.Leff / s.Q2_P)
    s.Xs_common = s.Sp_common * scale
    s.x_lower = s.SpL2 * s.Cx * scale


def _resistance(s: State) -> None:
    turns = s.zfk**2 * f32(.003)
    ring_scale = f32(turns * f32(.637) / s.P / s.P)
    s.Re = s.Lo2 * s.Dr / s.Sr * ring_scale
    s.re = s.Re / s.base
    conductor = s.L * s.Lo2 * f32(1.04)
    s.R_upper = conductor / s.SB / s.Q2 * f32(turns)
    s.R_lower = conductor / s.SB2 / s.Q2 * f32(turns)
    s.r_upper = s.R_upper / s.base
    s.r_lower = s.R_lower / s.base


def impedance(s: State) -> None:
    """求每相折算阻抗。共用端环串联在两个导条支路以外。"""
    if s.b02_signed <= 0:
        raise YDCalculationError('双笼转子只支持正槽口宽度，请核对 b02')
    if s.br3 <= 0 or (s.Zc != 5 and min(s.br4, s.hr3) <= 0) or s.hr12 < 0:
        raise YDCalculationError('请核对双笼转子的下槽尺寸和连接槽高')
    s.Xd2 = s.Tp / s.Lg / f32(3.29) * s.H2 / s.Ft
    s.Xsk = s.Xd2 * (s.Sk * s.t1 / s.t2)**2 / 2
    end = s.Dr / s.P * f32(.757) / s.Leff
    s.Xe2 = end
    _leakage(s)
    _resistance(s)

    # 上笼支路只有电阻，下笼支路另有槽漏抗。
    # 额定工况沿用原式的小转差近似，起动时使用复阻抗并联的实部和虚部。
    total = f32(s.r_upper + s.r_lower)
    product = f32(s.r_upper * s.r_lower)
    cross = f32(s.x_lower * s.r_upper)
    denominator = total**2 + s.x_lower**2
    s.rb = product / total
    s.Rb = s.rb * s.base
    s.r2 = s.rb + s.re
    s.R2 = s.r2 * s.base
    s.Xs2 = (cross * total - product * s.x_lower**2) / total / total / s.Cx
    s.Xs2s = (cross * total - product * s.x_lower) / denominator / s.Cx
    s.r2s = f32((product * total + cross * s.x_lower) / denominator) + s.re
    # 原程序在额定工况下对已折算的端部漏抗再乘一次 Cx。
    s.X2 = (s.Xs2 + s.Xd2 + s.Xsk + s.Xs_common + f32(end * s.Cx)) * s.Cx
    s.X = s.X1 + s.X2


def currents(s: State) -> None:
    """按额定导条电阻分配电流，端环承载上下笼的合成电流。"""
    total = s.r_upper + s.r_lower
    s.I2_upper = s.II2 * f32(s.r_lower / total)
    s.I2_lower = s.II2 * f32(s.r_upper / total)
    s.J2 = s.I2_upper / s.SB
    s.J2_lower = s.I2_lower / s.SB2
    s.Jr = s.II2 * f32(s.Q2 / s.P / s.pi) / s.Sr


def start(s: State) -> None:
    """起动时只对共用槽口施加饱和修正，笼间分流已在阻抗计算中处理。"""
    s.Kcc = sqrt(s.F / s.Lo2) * f32(s.hr - s.hr0) * f32(.001987)
    opening = f32(s.Sp_common - s.dspu2)
    corrected = f32(opening / s.Sp_common * s.Xs_common)
    s.X2s = (s.Xs2s + s.Xd2s + s.Xsks + corrected) * s.Cx
    s.X2s += s.Xe2 * s.Cx
