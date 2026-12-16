"""Input contract for the YD motor program. Array positions follow the original input stream."""
import math
import re
from decimal import Decimal


class YDInputError(ValueError):
    pass


def _fields(spec):
    result = []
    for line in spec.strip().splitlines():
        key, label, *unit = line.strip().split('|')
        result.append({'key': key, 'label': label, 'unit': unit[0] if unit else ''})
    return result


AA = _fields("""
F|电源频率|Hz
Kfe|铁心叠压系数
HP|硅钢片代号
HW|定子槽楔厚度|mm
Si|定子槽绝缘厚度|mm
Wi|导线双边漆膜厚度|mm
Lo1|定子导线电阻率|Ω·mm²/m
Lo2|转子导条电阻率|Ω·mm²/m
Lo|计算单输出控制
nk|径向通风道数
dk|轴向通风孔直径|mm
""")
BB = _fields("""
Q1|定子槽数
Q2|转子槽数
D1|定子铁心外径|mm
Di1|定子内径|mm
Di2|转子内径|mm
g|单边气隙|mm
b01|定子槽口宽|mm
hs0|定子槽口高|mm
Zs1|定子槽肩角|°
bs1|定子槽上宽|mm
bs2|定子槽下宽|mm
hs12|定子槽身高|mm
Zc|转子槽型编号
Sk|转子斜槽距与定子齿距之比
b02|转子槽口宽|mm
hr0|转子槽口高|mm
Zs2|转子槽肩角|°
br1|转子上槽顶宽|mm
br2|转子上槽底宽|mm
br3|转子下槽顶宽|mm
br4|转子下槽底宽|mm
hr12|转子上槽高|mm
hr3|转子下槽高|mm
Sr|转子端环面积|mm²
""")
BB_EXTENDED = BB[:16] + [{'key': f'BB{i}', 'label': f'原档第 {i} 项', 'unit': ''} for i in range(17, 28)]
CC = _fields("""
Czn|定子绕组层数
y1|定子绕组跨距|槽
L|铁心长度初值|mm
Ls|铁心长度步长|mm
Lt|铁心长度终值|mm
ZZ|每槽导体数初值
ZZs|每槽导体数步长
ZZt|每槽导体数终值
Sf0|目标槽满率
jj|第一线规并绕根数
djj|第一线规直径|mm
mm|第二线规并绕根数
dmm|第二线规直径|mm
ez|绕组槽内位置代码
""")
DD = _fields("""
kW|额定输出功率|kW
P|极数
U1|相电压|V
ata|参考效率
Pf|参考功率因数
Ist|参考起动电流倍数
Tst|参考起动转矩倍数
Tm|参考最大转矩倍数
a|并联支路数
Pfw|机械损耗|p.u.
Ps|杂散损耗|p.u.
W01|绕组分布系数选择
W02|槽口比漏磁导系数
W03|槽下部比漏磁导系数
W04|谐波比漏磁导系数
ab|后续数据组控制
Kt|定子齿部铁耗校正系数
Ky|定子轭部铁耗校正系数
qly|不同匝数对应槽数
ey|扩展绕组输入代码
pad|原格式末位补零
""")
EXTENDED_REASON = '原文件的 BB 行含 27 项，请核对原图并导入 BB 为 24 项的参数文件。'
_TOKEN = re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eEdD][+-]?\d+)?\Z', re.ASCII)


def schema():
    return {'module': 'yd', 'schema_version': 1,
            'groups': {'aa': AA, 'bb': BB, 'bb_extended': BB_EXTENDED, 'cc': CC, 'dd': DD}}


def _array(values, lengths, label):
    if not isinstance(values, list) or len(values) not in lengths:
        raise YDInputError(f'{label} 数据项数错误（应为 {" 或 ".join(map(str, lengths))} 项）')
    for i, v in enumerate(values, 1):
        if type(v) not in (int, float) or not -1e7 <= v <= 1e7 or not math.isfinite(v):
            raise YDInputError(f'{label} 第 {i} 项超出数值范围')
    return values.copy()


def validate(parameters):
    if not isinstance(parameters, dict) or set(parameters) != {'name', 'aa', 'bb', 'windings'}:
        raise YDInputError('参数须包含型号名称、AA、BB 和绕组组别')
    name = parameters['name']
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120 or not name.isprintable():
        raise YDInputError('型号名称无效或过长')
    aa = _array(parameters['aa'], [11], 'AA')
    bb = _array(parameters['bb'], [24, 27], 'BB')
    if aa[0] < 0 or not 0 < aa[1] <= 1:
        raise YDInputError('频率不能为负，叠压系数须大于零且不超过 1')
    if not (0 < bb[4] < bb[3] - 2 * bb[5] < bb[2]) or bb[5] <= 0:
        raise YDInputError('请核对定转子直径与单边气隙')
    if any(x != int(x) or x <= 0 for x in bb[:2]):
        raise YDInputError('定转子槽数须为正整数')
    groups = parameters['windings']
    if not isinstance(groups, list) or not 1 <= len(groups) <= 2:
        raise YDInputError('请提供一组或两组定子绕组')
    windings = []
    poles_seen = set()
    for j, group in enumerate(groups):
        if not isinstance(group, dict) or set(group) != {'cc', 'speeds'}:
            raise YDInputError('绕组参数应包含 CC 和速度档')
        cc = _array(group['cc'], [14], 'CC')
        if cc[0] not in (1, 2) or cc[1] <= 0 or cc[2] <= 0 or cc[5] <= 0:
            raise YDInputError('请核对绕组层数、跨距、铁心长度及每槽导体数')
        speeds = group['speeds']
        if not isinstance(speeds, list) or not 1 <= len(speeds) <= 4:
            raise YDInputError('每组绕组须有 1–4 个速度档')
        output = []
        for k, speed in enumerate(speeds):
            if not isinstance(speed, dict) or set(speed) != {'dd'}:
                raise YDInputError('速度档参数应包含 DD')
            dd = _array(speed['dd'], [21], 'DD')
            power, poles, voltage = dd[:3]
            if power <= 0 or voltage <= 0 or poles != int(poles) or poles < 2 or poles % 2:
                raise YDInputError('额定功率和相电压须大于零，极数须为正偶数')
            if poles in poles_seen:
                raise YDInputError('不同速度档需要不同的极数')
            poles_seen.add(poles)
            if not (0 < dd[3] <= 1 and 0 < dd[4] <= 1 and dd[8] > 0 and dd[8] == int(dd[8])):
                raise YDInputError('请核对参考效率、功率因数及并联支路数')
            expected = 4 if k + 1 < len(speeds) else 3 if j + 1 < len(groups) else 0
            if dd[15] != expected:
                raise YDInputError(f'第 {j+1} 组绕组第 {k+1} 档的后续数据组控制 ab 应为 {expected}')
            if dd[19] != 0 or dd[20] != 0:
                raise YDInputError('当前模块支持常规变极绕组；DD 的 ey 和末位补零须为 0')
            output.append({'dd': dd})
        windings.append({'cc': cc, 'speeds': output})
    return {'name': name.strip(), 'aa': aa, 'bb': bb, 'windings': windings}


def require_computable(parameters):
    p = validate(parameters)
    if p['aa'][0] == 0:
        raise YDInputError('原档频率为 0，请填写实际电源频率后再计算。')
    nk, dk = p['aa'][9:11]
    if nk < 0 or nk != int(nk) or dk < 0:
        raise YDInputError('请核对 AA 第 10 项径向通风道数 nk（非负整数）和第 11 项轴向通风孔直径 dk（非负）')
    if len(p['bb']) != len(BB):
        raise YDInputError(EXTENDED_REASON)
    return p


def _decode(values, name, bb_len):
    position = 0

    def take(count):
        nonlocal position
        if position + count > len(values):
            raise YDInputError('输入文件的数据组不完整')
        row = values[position:position+count]
        position += count
        return row

    aa, bb = take(11), take(bb_len)
    windings = []
    while True:
        winding = {'cc': take(14), 'speeds': []}
        windings.append(winding)
        while True:
            # Some original decks omit the final reserved zero; archived output prints it as zero.
            if len(values) - position == 20 and values[position + 15] == 0:
                dd = take(20) + [0]
            else:
                dd = take(21)
            winding['speeds'].append({'dd': dd})
            if dd[15] != 4:
                break
        if dd[15] == 0:
            break
        if dd[15] != 3:
            raise YDInputError('该输入未按原程序控制位组织速度档（ab 须为 0、3 或 4）')
    if position != len(values):
        raise YDInputError('末个速度档之后还有多余数据')
    return validate({'name': name, 'aa': aa, 'bb': bb, 'windings': windings})


def parse_input(text, name):
    if isinstance(text, bytes):
        try:
            text = text.decode('ascii')
        except UnicodeDecodeError as exc:
            raise YDInputError('型号输入文件必须是 ASCII 数值文本') from exc
    if not isinstance(text, str) or len(text) > 65536:
        raise YDInputError('型号输入文件无效或大于 64 KiB')
    text = text.strip().rstrip('\x1a').strip().strip(',').strip()
    if not text:
        raise YDInputError('型号输入为空')
    # A comma at a line break may be printed at either end of the two lines.
    values = []
    for line in text.splitlines():
        line = line.strip().strip(',').strip()
        if not line:
            continue
        for part in line.split(','):
            token = part.strip()
            if not _TOKEN.fullmatch(token):
                raise YDInputError('输入文件含空白项或非数值项')
            values.append(float(token.replace('d', 'e').replace('D', 'E')))
    try:
        return _decode(values, name, 24)
    except YDInputError as original:
        # A historical 27-value geometry record exists in the supplied library.
        try:
            return _decode(values, name, 27)
        except YDInputError:
            pass
        raise original


def encode_input(parameters):
    p = validate(parameters)
    rows = [p['aa'], p['bb']]
    for winding in p['windings']:
        rows.append(winding['cc'])
        rows.extend(speed['dd'] for speed in winding['speeds'])
    def number(value):
        text = format(Decimal(str(value)), 'f')
        return text.rstrip('0').rstrip('.') if '.' in text else text
    return ''.join(','.join(number(x) for x in row) + ',\r\n' for row in rows).encode('ascii')
