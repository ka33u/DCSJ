"""Install the private YD model library and numerical tables from a local archive."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from .storage import ROOT, NotFoundError
from .yd_parameters import YDInputError, parse_input, require_computable, validate


class YDResourceError(ValueError):
    pass


CONST_SHA256 = '09909369043da006a2410410588a516aa82cdeb6de48740fec2b558297b2731f'
CATALOG = 'models.json'
_CATALOG_FORMAT = 1
_MANIFEST_FORMAT = 2


def directory():
    return Path(os.getenv('DCSJ_YD_RESOURCES') or Path(os.getenv('DCSJ_DATA_DIR') or ROOT / '.runtime') / 'yd')


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def _read(path, limit):
    if not path.is_file() or path.stat().st_size > limit:
        raise YDResourceError(f'YD 资源文件缺失或过大（{path.name}）')
    return path.read_bytes()


def _manifest(root, identity):
    data = _read(root / 'manifest.json', 4096)
    if _digest(data) != identity:
        raise YDResourceError('YD 资源清单校验失败')
    try:
        manifest = json.loads(data)
        files = manifest['files']
        # Older packages also list a binary. Only its manifest entry participates
        # in the old package identifier. The native engine reads only CONST.
        version = manifest['format_version']
        expected = {1: {'YD.EXE', 'CONST', CATALOG}, _MANIFEST_FORMAT: {'CONST', CATALOG}}
        if (set(files) != expected[version] or files['CONST'] != CONST_SHA256 or
                not all(re.fullmatch('[0-9a-f]{64}', digest) for digest in files.values())):
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise YDResourceError('YD 资源清单不兼容') from None
    return manifest


def _current():
    base = directory()
    try:
        pointer = base / 'current'
        if not pointer.exists():
            raise YDResourceError('请先导入 YD 私有资源包')
        identity = _read(pointer, 100).decode('ascii').strip()
        if not re.fullmatch('[0-9a-f]{64}', identity):
            raise YDResourceError('YD 当前资源标识无效')
        root = base / identity
        return root, _manifest(root, identity)
    except (OSError, UnicodeError) as exc:
        raise YDResourceError('无法读取 YD 资源，请检查安装目录') from exc


def _check_constants(root):
    try:
        if _digest(_read(root / 'CONST', 256 * 1024)) != CONST_SHA256:
            raise YDResourceError('YD 常数表 CONST 校验失败')
    except OSError as exc:
        raise YDResourceError('无法读取 YD 常数表 CONST') from exc


def engine_dir():
    root, manifest = _current()
    _check_constants(root)
    _load_catalog(root, manifest)
    return root


def _summary(model, checks):
    p = model['parameters']
    speeds = [{'poles': speed['dd'][1], 'power_kw': speed['dd'][0],
               'phase_voltage_v': speed['dd'][2], 'winding_index': j, 'speed_index': k}
              for j, w in enumerate(p['windings']) for k, speed in enumerate(w['speeds'])]
    try:
        require_computable(p)
        state = 'unverified'
        issue = ''
    except YDInputError as exc:
        state = 'invalid_input'
        issue = str(exc)
    check = checks.get(_digest(_json(p)))
    if state == 'unverified' and isinstance(check, dict):
        if check.get('state') == 'verified':
            state = 'verified'
        elif check.get('state') == 'rated_only' and isinstance(check.get('issue'), str):
            state = 'rated_only'
            issue = check['issue']
        elif check.get('state') == 'calculation_failed' and isinstance(check.get('issue'), str):
            state = 'calculation_failed'
            issue = '原库默认参数未完成计算。' + check['issue']
    return {'id': model['id'], 'name': p['name'], 'source': model['source'],
            'frequency_hz': p['aa'][0], 'windings': len(p['windings']), 'speeds': speeds,
            'verification': state, 'available_for_calculation': state in ('unverified', 'verified', 'rated_only'), 'issue': issue}


def _verified_models(base, package_id):
    from . import yd_engine
    path = base / 'verification' / (package_id + '.json')
    if not path.is_file():
        return {}
    try:
        data = json.loads(_read(path, 2 * 1024 * 1024))
        if (data['package_id'] == package_id and data['verifier'] == yd_engine.kernel_sha256()
                and isinstance(data['records'], dict)):
            return data['records']
    except (KeyError, TypeError, ValueError, OSError):
        pass
    return {}


@lru_cache(maxsize=4)
def _catalog_bytes(data):
    try:
        catalog = json.loads(data)
        items = catalog['models']
        if not 1 <= len(items) <= 5000 or catalog['format_version'] != _CATALOG_FORMAT:
            raise ValueError()
        by_id = {}
        for item in items:
            ident = item['id']
            if not isinstance(ident, str) or ident in by_id or not isinstance(item['source'], str):
                raise ValueError()
            validate(item['parameters'])
            by_id[ident] = item
        if catalog['default_id'] not in by_id:
            raise ValueError()
        return by_id, catalog['default_id']
    except (TypeError, KeyError, ValueError) as exc:
        raise YDResourceError('YD 型号库数据不完整') from exc


def _load_catalog(root, manifest):
    try:
        data = _read(root / CATALOG, 8 * 1024 * 1024)
    except OSError as exc:
        raise YDResourceError('无法读取 YD 型号库') from exc
    if _digest(data) != manifest['files'][CATALOG]:
        raise YDResourceError('YD 型号库校验失败')
    by_id, default = _catalog_bytes(data)
    return by_id, default, root.name


def _catalog(package_id=None):
    if package_id is None:
        return _load_catalog(*_current())
    if not isinstance(package_id, str) or not re.fullmatch('[0-9a-f]{64}', package_id):
        raise YDInputError('YD 来源资源标识须为 64 位小写十六进制')
    root = directory() / package_id
    if not root.is_dir():
        raise NotFoundError('本机未安装该版本的 YD 来源资源')
    return _load_catalog(root, _manifest(root, package_id))


def status():
    from . import yd_engine
    try:
        root, manifest = _current()
        _check_constants(root)
        by_id, default, identity = _load_catalog(root, manifest)
        return {'available': True, 'model_versions': len(by_id), 'default_id': default,
                'package_id': identity, 'engine': yd_engine.ENGINE_ID,
                'engine_sha256': yd_engine.kernel_sha256(), 'const_sha256': CONST_SHA256}
    except YDResourceError as exc:
        return {'available': False, 'engine': yd_engine.ENGINE_ID, 'model_versions': 0, 'message': str(exc)}


def models(q='', limit=60, offset=0):
    by_id, _, identity = _catalog()
    terms = q.casefold().split()
    matched = []
    for item in by_id.values():
        text = (item['parameters']['name'] + ' ' + item['source']).casefold()
        if all(term in text for term in terms):
            matched.append(item)
    checks = _verified_models(directory(), identity)
    return {'items': [_summary(item, checks) for item in matched[offset:offset+limit]],
            'total': len(matched), 'offset': offset, 'limit': limit, 'package_id': identity}


def model(identity, package_id=None):
    by_id, _, package = _catalog(package_id)
    if identity not in by_id:
        raise NotFoundError('YD 型号不存在')
    item = by_id[identity]
    return {**_summary(item, _verified_models(directory(), package)),
            'parameters': validate(item['parameters']), 'package_id': package}


def example():
    _, default, identity = _catalog()
    return model(default, identity)


def _archive_files(archive):
    names = {}
    for item in archive.infolist():
        if item.is_dir():
            continue
        key = item.filename.casefold()
        if PurePosixPath(key).name != 'const' and not key.endswith(('.in', '.1')):
            continue
        if key in names:
            raise YDResourceError('YD 压缩包有重名文件')
        names[key] = item
    constants = [item for name, item in names.items() if PurePosixPath(name).name == 'const']
    if len(constants) != 1 or constants[0].file_size > 256 * 1024:
        raise YDResourceError('压缩包应含一份有效的 YD 常数表 CONST')
    parent = PurePosixPath(constants[0].filename.casefold()).parent
    tables = archive.read(constants[0])
    if _digest(tables) != CONST_SHA256:
        raise YDResourceError('YD 常数表 CONST 与支持的版本不匹配')
    files = {'CONST': tables}
    entries = []
    input_bytes = 0
    for key, item in sorted(names.items()):
        path = PurePosixPath(key)
        if path.parent != parent or path.suffix not in {'.in', '.1'} or path.name == 'inp.in':
            continue
        input_bytes += item.file_size
        if item.file_size > 65536 or len(entries) >= 5000 or input_bytes > 8 * 1024 * 1024:
            raise YDResourceError('YD 输入文件过大或过多')
        filename = PurePosixPath(item.filename).name
        try:
            params = parse_input(archive.read(item), PurePosixPath(filename).stem)
        except YDInputError as exc:
            raise YDResourceError(f'{filename}：{exc}') from exc
        entries.append({'id': 'yd-' + _digest(path.name.encode())[:20], 'source': filename, 'parameters': params})
    if not entries:
        raise YDResourceError('YD 型号库为空')
    default = next((entry for entry in entries if entry['source'].lower() == 'yd100l1-42.in'), entries[0])
    files[CATALOG] = _json({'format_version': _CATALOG_FORMAT, 'models': entries, 'default_id': default['id']})
    if len(files[CATALOG]) > 8 * 1024 * 1024:
        raise YDResourceError('YD 型号库过大')
    return files, len(entries)


def install(path, destination=None):
    base = Path(destination) if destination is not None else directory()
    try:
        with zipfile.ZipFile(path) as archive:
            files, count = _archive_files(archive)
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise YDResourceError('不能读取 YD ZIP 安装包') from exc
    manifest = _json({'format_version': _MANIFEST_FORMAT, 'files': {k: _digest(v) for k, v in files.items()}})
    identity = _digest(manifest)
    base.mkdir(parents=True, exist_ok=True)
    final = base / identity
    staging = Path(tempfile.mkdtemp(prefix='.install-', dir=base))
    try:
        for filename, data in files.items():
            (staging / filename).write_bytes(data)
        (staging / 'manifest.json').write_bytes(manifest)
        if not final.exists():
            try:
                staging.rename(final)
            except OSError:
                if not final.is_dir():
                    raise
        if staging.exists():
            # A concurrent install may have won, or a previous installation needs repair.
            # Each replacement has the same expected content as this exact package.
            for filename, data in {**files, 'manifest.json': manifest}.items():
                target = final / filename
                if not target.is_file() or target.stat().st_size != len(data) or target.read_bytes() != data:
                    os.replace(staging / filename, target)
        with tempfile.NamedTemporaryFile(dir=base, prefix='.current-', delete=False) as pointer:
            pointer.write((identity + '\n').encode())
        try:
            os.replace(pointer.name, base / 'current')
        finally:
            Path(pointer.name).unlink(missing_ok=True)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return {'package_id': identity, 'model_versions': count, 'directory': str(final)}


def verify_installation(root):
    """Verify exact original decks and store only outcomes. Failed checks never gate edited designs."""
    from . import yd_engine
    from .execution import BusyError

    root = Path(root)
    package_id = root.name
    models_by_id, _, _ = _load_catalog(root, _manifest(root, package_id))
    _check_constants(root)
    verifier = yd_engine.kernel_sha256()

    def check(model):
        p = model['parameters']
        try:
            run = yd_engine.calculate(p, root)
            if run.get('warnings'):
                result = {'state': 'rated_only', 'issue': '额定工况已完成。' + run['warnings'][0]}
            else:
                result = {'state': 'verified'}
        except (yd_engine.YDEngineUnavailable, BusyError) as exc:
            raise YDResourceError('计算环境不可用，预检中止：' + str(exc)) from exc
        except YDInputError as exc:
            result = {'state': 'invalid_input', 'issue': str(exc)}
        except yd_engine.YDCalculationError as exc:
            result = {'state': 'calculation_failed', 'issue': str(exc)}
        return _digest(_json(p)), result

    with ThreadPoolExecutor(max_workers=2) as executor:
        records = dict(executor.map(check, models_by_id.values()))
    destination = root.parent / 'verification'
    destination.mkdir(exist_ok=True)
    content = {'package_id': package_id, 'verifier': verifier, 'records': records}
    with tempfile.NamedTemporaryFile(dir=destination, prefix='.check-', delete=False) as stream:
        stream.write(_json(content))
    try:
        os.replace(stream.name, destination / (package_id + '.json'))
    finally:
        Path(stream.name).unlink(missing_ok=True)
    return dict(Counter(result['state'] for result in records.values()))


def main():
    cli = argparse.ArgumentParser(description='从 YD ZIP 离线导入双速型号库和常数表')
    cli.add_argument('archive', type=Path)
    cli.add_argument('--directory', type=Path, default=None)
    cli.add_argument('--verify', action='store_true', help='使用双速计算核心逐个验证默认参数')
    args = cli.parse_args()
    try:
        result = install(args.archive, args.directory)
        if args.verify:
            result['verification'] = verify_installation(result['directory'])
    except (OSError, YDResourceError) as exc:
        cli.exit(1, str(exc) + '\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
