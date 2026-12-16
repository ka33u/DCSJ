"""Native variable-pole design and compatibility readers for historical YD reports."""
from functools import lru_cache
import hashlib
import math
from pathlib import Path
import re
import threading

from .execution import BusyError
from . import yd_circuit, yd_parameters, yd_resources
from .yd_math import YDCalculationError, f32, printed
from .yd_report import format_speed, format_inputs

ENGINE_ID = 'yd-python'
_slots = threading.BoundedSemaphore(2)
_NUM = r'[+-]?(?:\d+\.?\d*|\.\d+)(?:[DEde][+-]?\d+)?'
_HEADER = re.compile(
    rf'^\s*\*\s*Power:\s*({_NUM})\s*\(kw\)\s*P:\s*({_NUM})\s*U:\s*({_NUM})\s*F:\s*({_NUM})',
    re.I | re.M)
_FIELD = re.compile(rf'\b([A-Za-z][A-Za-z0-9]*)\s*=\s*({_NUM})(?=\s|\*|$)')
_PERFORMANCE = {
    'Eff1': 'efficiency', 'Pf1': 'power_factor', 'Ist1': 'starting_current_ratio',
    'Tst1': 'starting_torque_ratio', 'Tm1': 'maximum_torque_ratio', 'AJ': 'aj', 'Sn': 'slip'}
_DETAILS = {
    'Sf': 'slot_fill_ratio', 'II1': 'current_a', 'Im': 'magnetizing_current_a',
    'A1': 'electric_loading_a_cm', 'J1': 'stator_current_density_a_mm2',
    'Jr': 'rotor_current_density_a_mm2', 'Pcu': 'stator_copper_loss_w', 'Pal': 'rotor_conductor_loss_w',
    'Pfe': 'iron_loss_w', 'Pfw': 'mechanical_loss_w', 'Ps': 'stray_loss_w',
    'Bg': 'airgap_flux_g', 'Bts': 'stator_tooth_flux_g', 'Bys': 'stator_yoke_flux_g',
    'Btru': 'rotor_tooth_upper_flux_g', 'Btrl': 'rotor_tooth_lower_flux_g', 'Byr': 'rotor_yoke_flux_g'}


class YDEngineUnavailable(RuntimeError):
    """The validated material tables are unavailable."""


@lru_cache(maxsize=1)
def kernel_sha256():
    digest = hashlib.sha256()
    for module in ('engine', 'parameters', 'math', 'geometry', 'slots', 'wires',
                   'magnetics', 'bridge', 'cage', 'circuit', 'report'):
        name = f'yd_{module}.py'
        digest.update(name.encode('ascii'))
        digest.update(Path(__file__).with_name(name).read_bytes())
    return digest.hexdigest()


@lru_cache(maxsize=1)
def _decode_table(data):
    try:
        values = tuple(f32(float(value)) for value in re.split(rb'[,\s\x1a]+', data) if value)
    except (ValueError, OverflowError) as exc:
        raise YDEngineUnavailable('YD 常数表数值格式无效') from exc
    if len(values) != 693:
        raise YDEngineUnavailable('YD 常数表长度不符')
    return values


def _load_table(directory):
    try:
        with (Path(directory) / 'CONST').open('rb') as handle:
            data = handle.read(256 * 1024 + 1)
    except OSError as exc:
        raise YDEngineUnavailable('请先导入 YD 常数表 CONST') from exc
    if hashlib.sha256(data).hexdigest() != yd_resources.CONST_SHA256:
        raise YDEngineUnavailable('YD 常数表 CONST 校验失败')
    return _decode_table(data)


def _number(text):
    return float(text.replace('D', 'E').replace('d', 'e'))


_MAX_VARIANTS = 16
_LOSSES = ('stator_copper_loss_w', 'rotor_conductor_loss_w', 'iron_loss_w', 'mechanical_loss_w', 'stray_loss_w')
_DETAIL_COLUMNS = ('efficiency', 'power_factor', 'maximum_torque_ratio', 'starting_torque_ratio',
                   'starting_current_ratio', 'aj', 'slip')


def _sections(text):
    heads = list(_HEADER.finditer(text))
    for i, head in enumerate(heads):
        end = heads[i+1].start() if i+1 < len(heads) else len(text)
        yield tuple(map(_number, head.groups())), text[head.end():end]


def _scan_axis(initial, step, end):
    # Vintage fixed designs may leave a small positive placeholder below the initial value.
    if end <= initial:
        return [initial]
    if step <= 0:
        raise YDCalculationError('CC 扫描终值高于初值时，步长必须大于零')
    span = (end - initial) / step
    if not math.isfinite(span) or span >= _MAX_VARIANTS:
        raise YDCalculationError('每次最多扫描 16 组候选，请缩小终值或增大步长')
    count = math.floor(span + 1e-8) + 1
    return [round(initial + i * step, 8) for i in range(count)]


def _scan_points(parameters):
    points = []
    windings = parameters['windings']
    for winding in windings:
        cc = winding['cc']
        lengths = _scan_axis(*cc[2:5])
        conductors = _scan_axis(*cc[5:8])
        if len(lengths) * len(conductors) > _MAX_VARIANTS:
            raise YDCalculationError('每次最多扫描 16 组候选，请缩小铁心长度或导体数的范围')
        if len(lengths) > 1 or len(conductors) > 1:
            if len(windings) != 1 or len(winding['speeds']) != 2:
                raise YDCalculationError('几何扫描适用于单绕组双速设计；其他绕组组合请将 CC 扫描终值设为 0 后按指定工况计算')
            points = [(length, count) for length in lengths for count in conductors]
    return points


def _ordered_speeds(rows):
    rows.sort(key=lambda row: row['metrics']['synchronous_speed_rpm'])
    for i, row in enumerate(rows, 1):
        row['label'] = ('低速' if i == 1 else '高速') if len(rows) == 2 else f'工况 {i}'
    return rows


def _parse_speed(header, text, source, expected_frequency):
    winding_index, speed_index, dd = source
    power, poles, voltage, frequency = header
    if not all(math.isclose(a, b, rel_tol=0, abs_tol=t) for a, b, t in zip(
            header, (dd[0], dd[1], dd[2], expected_frequency), (.00501, 0, .50001, .50001))):
        raise YDCalculationError('原计算报告与输入的功率、极数、相电压或频率不匹配')
    # Load curves and the following input echoes use some of the same field names.
    fields = {key: _number(value) for key, value in _FIELD.findall(text.partition('####')[0])}
    if not all(key in fields for key in _PERFORMANCE):
        raise YDCalculationError(f'{int(poles)} 极工况的计算结果缺项或超出原报告打印精度')
    metrics = {key: fields[symbol] for symbol, key in _PERFORMANCE.items()}
    if not (0 < metrics['efficiency'] <= 1 and 0 < metrics['power_factor'] <= 1 and
            0 <= metrics['slip'] < 1 and all(math.isfinite(v) and v >= 0 for v in metrics.values())):
        raise YDCalculationError(f'{int(poles)} 极工况的原程序输出了无效性能指标，请核对参数')
    synchronous = 120 * expected_frequency / poles
    metrics.update(synchronous_speed_rpm=synchronous, speed_rpm=synchronous * (1 - metrics['slip']))
    targets = {key: fields[symbol[:-1]+'0'] for symbol, key in _PERFORMANCE.items()
               if symbol.endswith('1') and symbol[:-1]+'0' in fields}
    details = {key: fields[symbol] for symbol, key in _DETAILS.items() if symbol in fields}
    if all(key in details for key in _LOSSES):
        details['total_loss_w'] = round(sum(details[key] for key in _LOSSES), 1)
    return ({'winding_index': winding_index, 'speed_index': speed_index, 'poles': int(poles),
             'power_kw': dd[0], 'phase_voltage_v': dd[2], 'frequency_hz': expected_frequency,
             'metrics': metrics, 'targets': targets, 'details': details},
            (fields.get('L'), fields.get('Z')))


def _bind_reports(text, parameters, points):
    requested = {speed['dd'][1]: (wi, si, speed['dd'])
                 for wi, winding in enumerate(parameters['windings'], 1)
                 for si, speed in enumerate(winding['speeds'], 1)}
    sections = list(_sections(text))
    required = len(requested) * max(1, len(points))
    if len(sections) != required:
        raise YDCalculationError(f'原程序输出 {len(sections)} / {required} 个工况，请检查各档参数、绕组切换和 CC 扫描范围')
    groups = {point: {} for point in (points or [None])}
    for header, entry in sections:
        poles = header[1]
        if poles not in requested:
            raise YDCalculationError('原报告的工况极数与输入不匹配')
        speed, measured = _parse_speed(header, entry, requested[poles], parameters['aa'][0])
        point = None
        if points:
            # OUTD1 prints L and Z rounded to units. Refuse any ambiguous or missing match.
            matches = [pair for pair in points if all(v is not None and abs(k-v) <= .50001
                                                       for k, v in zip(pair, measured))]
            if len(matches) != 1:
                raise YDCalculationError('原报告中的铁心长度或导体数无法唯一对应扫描输入，请增大步长或单独计算该点')
            point = matches[0]
        if poles in groups[point]:
            raise YDCalculationError('原报告同一铁心长度、导体数与极数下有重复候选，请核对扫描范围')
        groups[point][poles] = speed
    if any(results.keys() != requested.keys() for results in groups.values()):
        raise YDCalculationError('原报告未包含每个扫描候选的全部速度档')
    if not points:
        return _ordered_speeds(list(groups[None].values())), []
    variants = [{'length_mm': point[0], 'conductors_per_slot': point[1],
                 'speeds': _ordered_speeds(list(groups[point].values()))} for point in points]
    return variants[0]['speeds'], variants


def parse_report(text, parameters):
    """Extract the fixed design or first complete scan candidate from the original summary."""
    return _bind_reports(text, parameters, _scan_points(parameters))[0]


def verify_detail(text, all_speeds):
    """Check the full report against the complete performance rows of the compact report."""
    from collections import Counter
    expected = Counter((speed['poles'], *(speed['metrics'][key] for key in _DETAIL_COLUMNS)) for speed in all_speeds)
    for header, entry in _sections(text):
        match = re.search(r'Eff\s+Pf\s+Tm\s+Tst\s+Ist\s+AJ\s+Sn[^\n]*\n\s*\*([^\n]*)', entry)
        tokens = match.group(1).strip().rstrip('*').split() if match else []
        if len(tokens) != len(_DETAIL_COLUMNS) or any(not re.fullmatch(_NUM, token) for token in tokens):
            raise YDCalculationError('原程序详表性能行缺失或超出打印精度')
        key = (header[1], *map(_number, tokens))
        if not expected[key]:
            raise YDCalculationError('原程序详表与对应极数的简表不一致')
        expected[key] -= 1
    if any(expected.values()):
        raise YDCalculationError('原程序详表缺少部分工况')


_PRECISION = {
    'Eff1': 4, 'Pf1': 4, 'AJ': 1, 'Sn': 4, 'Sf': 4, 'A1': 1,
    'Pcu': 1, 'Pal': 1, 'Pfe': 1, 'PfwW': 1, 'PsW': 1,
    'Bg': 0, 'Bts': 0, 'Bys': 0, 'Btru': 0, 'Btrl': 0, 'Byr': 0,
}
# In the solver Ps/Pfw are per unit. Printed Ps/Pfw and the API are in watts.
_NATIVE_DETAILS = {**_DETAILS, 'J2': 'bar_current_density_a_mm2'}
for _symbol in ('Pfw', 'Ps'):
    _NATIVE_DETAILS[_symbol + 'W'] = _NATIVE_DETAILS.pop(_symbol)


def _values(s, fields):
    return {key: printed(getattr(s, symbol), _PRECISION.get(symbol, 2))
            for symbol, key in fields.items()}


def _result(s, wi, si, dd, frequency):
    metrics = _values(s, _PERFORMANCE)
    details = _values(s, _NATIVE_DETAILS)
    if s.Zc >= 5:
        details['lower_bar_current_density_a_mm2'] = printed(s.J2_lower, 2)
    if not (0 < metrics['efficiency'] <= 1 and 0 < metrics['power_factor'] <= 1 and
            0 <= metrics['slip'] < 1 and all(v >= 0 for v in metrics.values()) and
            all(details[k] >= 0 for k in _LOSSES)):
        raise YDCalculationError('计算所得性能或损耗超出有效范围，请核对绕组、材料及功率参数')
    synchronous = 120 * frequency / dd[1]
    metrics.update(synchronous_speed_rpm=synchronous, speed_rpm=synchronous * (1 - metrics['slip']))
    details['total_loss_w'] = round(sum(details[key] for key in _LOSSES), 1)
    targets = {_PERFORMANCE[symbol]: dd[i] for i, symbol in
               enumerate(('Eff1', 'Pf1', 'Ist1', 'Tst1', 'Tm1'), 3)}
    return {'winding_index': wi, 'speed_index': si, 'poles': int(dd[1]), 'power_kw': dd[0],
            'phase_voltage_v': dd[2], 'frequency_hz': frequency, 'metrics': metrics,
            'targets': targets, 'details': details}


def _load_curve(state):
    for ratio, s in yd_circuit.load_points(state):
        yield {
            'load_ratio': printed(ratio, 2), 'power_kw': printed(s.kW, 2),
            'input_kw': printed(f32(s.Pg * f32(.001) + s.kW), 2),
            'efficiency': printed(s.Eff1, 4), 'power_factor': printed(s.Pf1, 4),
            'maximum_torque_ratio': printed(s.Tm1, 2), 'current_a': printed(s.II1, 2),
            'slip': printed(s.Sn, 4), 'mechanical_loss_kw': printed(f32(s.PfwW * f32(.001)), 4),
            'iron_loss_kw': printed(f32(s.Pfe * f32(.001)), 4),
            'stator_copper_loss_kw': printed(f32(s.Pcu * f32(.001)), 4),
            'rotor_conductor_loss_kw': printed(f32(s.Pal * f32(.001)), 4),
            'total_loss_kw': printed(f32(s.pg * s.kW), 4),
        }


def _candidate(table, p, point, warnings):
    speeds, reports = [], {}
    for wi, winding in enumerate(p['windings'], 1):
        cc = winding['cc'].copy()
        if point is not None:
            cc[2], cc[5] = point
        for si, speed in enumerate(winding['speeds'], 1):
            dd = speed['dd']
            context = f'绕组 {wi}，{int(dd[1])} 极'
            if point is not None:
                context += f'，L={cc[2]:g}，Z={cc[5]:g}'
            try:
                state = yd_circuit.solve(table, p['aa'], p['bb'], cc, dd)
                row = _result(state, wi, si, dd, p['aa'][0])
                if abs(state.Lo) == 2:
                    row['load_curve'] = []
                    try:
                        row['load_curve'].extend(_load_curve(state))
                    except YDCalculationError as exc:
                        row['load_warning'] = str(exc)
                        warnings.append(f'{context}：{exc}')
                reports[row['poles']] = format_speed(state, row, p['aa'][8] < 0)
            except YDCalculationError as exc:
                raise YDCalculationError(f'{context}：{exc}') from exc
            except (ArithmeticError, ValueError) as exc:
                raise YDCalculationError(f'{context}：数值超出计算范围，请核对槽型尺寸、气隙和绕组参数') from exc
            speeds.append(row)
    _ordered_speeds(speeds)
    return speeds, '\n\n'.join(reports[row['poles']] for row in speeds)


def calculate(parameters, runtime_dir):
    """Solve in memory. All rated speed and scan combinations are required."""
    p = yd_parameters.require_computable(parameters)
    points = _scan_points(p)
    table = _load_table(runtime_dir)
    if not _slots.acquire(blocking=False):
        raise BusyError('YD 计算正在运行，请稍后重试')
    try:
        variants, reports, warnings = [], [], []
        for point in points or [None]:
            speeds, text = _candidate(table, p, point, warnings)
            if point is not None:
                variants.append({'length_mm': point[0], 'conductors_per_slot': point[1], 'speeds': speeds})
            reports.append(text)
        reports.append(format_inputs(p))
        return {'engine': ENGINE_ID, 'kernel_sha256': kernel_sha256(), 'const_sha256': yd_resources.CONST_SHA256,
                'speeds': variants[0]['speeds'] if variants else speeds,
                **({'warnings': warnings} if warnings else {}),
                **({'variants': variants} if variants else {}), 'report_text': '\n\n'.join(reports)}
    finally:
        _slots.release()
