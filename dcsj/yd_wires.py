"""YD stator wire selection, slot fill and end-turn dimensions in mm."""
from math import pi, sqrt

from .yd_math import State, YDCalculationError, f32


def _insulated(diameter, enamel):
    if not diameter:
        return 0.
    return f32(diameter + enamel - (f32(.02) if diameter < 1 else 0))


def _select(s: State) -> None:
    """Maximize bare copper area while keeping the insulated bundle within Sf0."""
    # The allowable starting gauge depends on the initial estimate of strands.
    # The wire series occupies entries 119–142 (one-based) in CONST.
    count = int(s.Sf0 * s.Se / s.ZZ / 1.5 + 1.5)
    if count > 32767:
        raise YDCalculationError('自动选线的并绕根数过大，请核对每槽导体数、槽尺寸和目标槽满率')
    start = 6 if count < 3 else 14 if count <= 7 else 18
    gauges = s.table[118 + start:142]
    sizes = [_insulated(d, s.Wi) ** 2 for d in gauges]
    best = 0.
    for strands in range(count, 0, -1):
        # Find the largest gauge that fits as a single size, then substitute
        # as many strands of the next gauge as the target fill permits.
        index = -1
        for i, size in enumerate(sizes):
            fill = f32(strands * size * s.ZZ / s.Se)
            if fill > s.Sf0:
                break
            index = i
        if fill < f32(.9) * s.Sf0:
            break
        if index < 0:
            continue
        first = gauges[index]
        second = 0.
        low, high = 0, strands
        if index + 1 < len(gauges):
            second = gauges[index + 1]
            # All large strands already exceed the limit. Keep at least one
            # of the smaller gauge, matching the original search order.
            while high - low > 1:
                other = (low + high) // 2
                area = (strands - other) * sizes[index] + other * sizes[index + 1]
                if f32(area * s.ZZ / s.Se) <= s.Sf0:
                    low = other
                else:
                    high = other
        copper = f32(((strands - low) * first**2 + low * second**2) * f32(pi) / 4)
        if copper > best:
            s.jj, s.djj, s.mm, s.dmm = strands - low, first, low, second
            best = copper
    if not best:
        raise YDCalculationError('没有满足目标槽满率的线规，请核对槽尺寸、每槽导体数或指定线规')


def _slot_split(s: State, occupied: float) -> None:
    """Resolve the interface between windings in a tapered, round-bottom slot."""
    s.bundle_area = s.cap_area = s.lower_height = s.upper_height = s.split_width = 0
    if not s.ez:
        return
    s.bundle_area = occupied / .75
    s.cap_area = s.pi * (s.Rs - s.Si)**2 / 2
    if s.bundle_area > s.cap_area:
        remaining = f32(s.bundle_area - s.cap_area)
        if s.bs1 == s.bs2:
            s.split_width = s.bs2
            s.lower_height = remaining / s.bs2
        else:
            delta = s.bs2 - s.bs1
            square = s.bs2**2 - 2 * delta * remaining / s.hs2
            if square <= 0:
                raise YDCalculationError('槽内绕组面积过大，请核对线规和槽型尺寸')
            s.split_width = sqrt(square)
            s.lower_height = (s.bs2 - s.split_width) * s.hs2 / delta
        s.upper_height = s.hs2 - s.lower_height
    elif s.bundle_area < s.cap_area:
        s.upper_height = s.hs2


def _end_turn(s: State) -> None:
    if s.D1 < 120 or (s.D1 == 120 and s.P >= 6):
        s.d = 10
    elif s.D1 < 270:
        s.d = 15
    elif s.D1 < 400:
        s.d = 20
    else:
        s.d = 25
    offset = s.hs0 + s.hs1
    offset += offset if s.ez > 0 else s.hs
    offset += s.upper_height
    diameter = s.Di1 + (offset if s.D1 >= s.Di1 else -offset)
    s.Ty = diameter * s.y1 * s.pi / s.P / s.Q1_P
    width = f32(s.bs1 + s.bs2)
    ratio = f32(width / (2 * s.bt1 + width))
    if ratio >= 1:
        raise YDCalculationError('定子齿宽不足，不能计算绕组端部长度')
    span = f32(s.Ty / 2 / f32(sqrt(1 - ratio**2)))
    s.fd = span * ratio
    s.end_span = span if s.Czn == 2 else 0
    if s.Czn == 1:
        correction = {2: 1.15, 4: 1.16, 6: 1.2}.get(s.P, 1.25)
        s.Lz = s.L + 2 * s.d + s.Ty * f32(correction)
    else:
        s.Lz = s.L + 2 * (s.d + span)


def wires(s: State) -> None:
    """Resolve one CC group after slot geometry and stator tooth width are known."""
    height = f32(s.hs1 + s.hs2)
    width = f32((s.bs1 + s.bs2) / 2)
    lined = ((s.Czn - 1) * width + height) * 2 + s.pi * s.Rs
    s.Se = s.pi * s.Rs**2 / 2 + (height - s.HW) * width - lined * s.Si
    if s.Se <= 0 or min(s.bs1, s.bs2, s.hs2) <= 0:
        raise YDCalculationError('定子槽有效尺寸不足，请核对槽型、槽楔和绝缘厚度')
    if s.Wi < 0 or s.Sf0 < 0:
        raise YDCalculationError('双边漆膜厚度和目标槽满率不能为负')
    if s.Sf0:
        _select(s)
    for count, diameter in ((s.jj, s.djj), (s.mm, s.dmm)):
        if count < 0 or int(count) != count or diameter < 0 or (count and not diameter):
            raise YDCalculationError('请核对并绕根数和对应线径')
    s.S = (s.jj * s.djj**2 + s.mm * s.dmm**2) * s.pi / 4
    if not s.S:
        raise YDCalculationError('未指定有效线规，请输入并绕根数和线径或设置目标槽满率')
    occupied = s.ZZ * (s.jj * _insulated(s.djj, s.Wi)**2 + s.mm * _insulated(s.dmm, s.Wi)**2)
    s.Sf = occupied / s.Se
    _slot_split(s, occupied)
    _end_turn(s)
