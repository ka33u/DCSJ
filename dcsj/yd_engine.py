"""Run the original dual-speed solver inside a private, per-calculation DOS drive."""
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading

from .execution import BusyError

_slots = threading.BoundedSemaphore(2)
_TIMEOUT = 25
_MAX_REPORT = 512 * 1024
_KERNEL_HASH = '0899a4a4976f8a173ae9c1c04eeaed99501b1d7457cb9da3c005d1f60426f6c9'
_CONST_HASH = '09909369043da006a2410410588a516aa82cdeb6de48740fec2b558297b2731f'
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
# DOSBox reads only this generated configuration, and mounts only the numerical job.
_CONFIG = r"""[sdl]
fullscreen=false
output=surface
[dosbox]
machine=svga_s3
memsize=16
[cpu]
core=normal
cycles=fixed 70000
[mixer]
nosound=true
[midi]
mpu401=none
mididevice=none
[sblaster]
sbtype=none
[autoexec]
mount C .
C:
Z:\CONFIG.COM -securemode
YD.EXE <INPUT.DAT >LOG.TXT
exit
"""


class YDEngineUnavailable(RuntimeError):
    """The emulator or the pinned calculation resource is unavailable."""


class YDCalculationError(ValueError):
    """The original program could not produce complete, interpretable speed results."""


class YDTimeoutError(YDCalculationError):
    """The emulator exceeded this run's time budget."""


def emulator_path():
    override = os.environ.get('DCSJ_YD_DOSBOX')
    if override:
        return shutil.which(override)
    for candidate in ('dosbox', '/Applications/dosbox.app/Contents/MacOS/DOSBox'):
        found = shutil.which(candidate)
        if found:
            return found
    for base in ('ProgramFiles(x86)', 'ProgramFiles'):
        if os.environ.get(base):
            for exe in sorted(Path(os.environ[base]).glob('DOSBox-*/DOSBox.exe'), reverse=True):
                if exe.is_file():
                    return str(exe)
    return None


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


def _stage(directory, resource, name, expected_hash):
    try:
        if resource.stat().st_size > 256 * 1024:
            raise YDEngineUnavailable(f'YD 资源大小无效：{name}')
        payload = resource.read_bytes()
    except OSError as exc:
        raise YDEngineUnavailable(f'请先安装 YD 计算资源：{name}') from exc
    if hashlib.sha256(payload).hexdigest() != expected_hash:
        raise YDEngineUnavailable(f'YD 资源校验失败：{name}')
    (directory / name).write_bytes(payload)


def _report(directory, name):
    path = directory / name
    if not path.is_file():
        path = directory / name.lower()
    if not path.is_file():
        raise YDCalculationError(f'原程序未生成 {name}，请核对参数与绕组切换标志')
    if not 0 < path.stat().st_size <= _MAX_REPORT:
        raise YDCalculationError(f'原程序的 {name} 报告长度异常')
    return path.read_bytes().decode('gbk', errors='replace').replace('\r\n', '\n').rstrip('\x1a\n')


def calculate(parameters, runtime_dir):
    from .yd_parameters import encode_input, require_computable
    parameters = require_computable(parameters)
    points = _scan_points(parameters)
    input_bytes = encode_input(parameters)
    executable = emulator_path()
    if not executable:
        raise YDEngineUnavailable('需要安装 DOSBox 0.74-3，或通过 DCSJ_YD_DOSBOX 指定安装路径')
    if not _slots.acquire(blocking=False):
        raise BusyError('YD 计算正在运行，请稍后重试')
    try:
        with tempfile.TemporaryDirectory(prefix='dcsj-yd-') as temp:
            root = Path(temp)
            drive = root / 'drive'
            drive.mkdir()
            _stage(drive, Path(runtime_dir) / 'YD.EXE', 'YD.EXE', _KERNEL_HASH)
            _stage(drive, Path(runtime_dir) / 'CONST', 'CONST', _CONST_HASH)
            (drive / 'INPUT.DAT').write_bytes(input_bytes)
            config = root / 'emulator.conf'
            config.write_text(_CONFIG, encoding='ascii')
            env = {**os.environ, 'SDL_VIDEODRIVER':'dummy', 'SDL_AUDIODRIVER':'dummy'}
            try:
                run = subprocess.run([executable, '-conf', str(config), '-noconsole'], cwd=drive, env=env,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     timeout=_TIMEOUT, check=False)
            except subprocess.TimeoutExpired as exc:
                raise YDTimeoutError('原程序计算超时，请检查绕组切换和迭代参数') from exc
            except OSError as exc:
                raise YDEngineUnavailable('DOSBox 无法启动，请检查安装路径及运行权限') from exc
            if run.returncode:
                raise YDEngineUnavailable(f'DOSBox 未正常结束（退出码 {run.returncode}）')
            summary = _report(drive, 'OUTD1')
            speeds, variants = _bind_reports(summary, parameters, points)
            detailed = ''
            if parameters['aa'][8] < 0:
                detailed = _report(drive, 'OUTD2')
                verify_detail(detailed, [s for v in variants for s in v['speeds']] if variants else speeds)
    finally:
        _slots.release()
    return {'engine':'yd-dos-fortran', 'kernel_sha256':_KERNEL_HASH, 'const_sha256':_CONST_HASH,
            'speeds':speeds, **({'variants':variants} if variants else {}), 'report_text':'\n\n'.join(part for part in (summary, detailed) if part)}
