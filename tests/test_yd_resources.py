"""YD input layout, private catalog installation and package integrity with synthetic resources."""
import hashlib
from pathlib import Path
from zipfile import ZipFile

import pytest

from dcsj import yd_engine
from dcsj import yd_parameters as yp
from dcsj import yd_resources as yr
from dcsj.storage import NotFoundError


def specimen():
    aa = [55, .96, 2, 2, .32, .05, .023, .046, -2, 0, 0]
    bb = [40, 34, 166, 104, 39, .4, 3, .8, 30, 4, 6, 12, 1, 1, 1, .5, 30, 4, 2, 0, 0, 17, 0, 220]
    cc = [2, 8, 120, 0, 0, 50, 0, 0, .7, 0, 0, 0, 0, -1]
    low = [3, 8, 230, .8, .78, 6, 2, 2, 1, .02, .015, 0, 0, 0, 0, 4, 0, 0, 0, 0, 0]
    high = [5, 2, 400, .83, .82, 6, 2, 2, 1, .02, .025, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0]
    mid = [4, 4, 400, .82, .81, 5, 2, 2, 1, .02, .025, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    return {'name': '合成样机', 'aa': aa, 'bb': bb,
            'windings': [{'cc': cc, 'speeds': [{'dd': low}, {'dd': high}]},
                         {'cc': [*cc[:-1], 1], 'speeds': [{'dd': mid}]}]}


def test_roundtrip_respects_winding_order_and_original_signal():
    p = specimen()
    binary = yp.encode_input(p)
    assert binary.count(b'\r\n') == 7
    assert yp.parse_input(binary.replace(b'34,166', b'34,\r\n166'), p['name']) == p
    assert yp.schema()['groups']['dd'][2] == {'key': 'U1', 'label': '相电压', 'unit': 'V'}
    assert [field['key'] for field in yp.schema()['groups']['aa'][-2:]] == ['nk', 'dk']
    assert yp.parse_input(binary.rstrip().rstrip(b',')[:-1], p['name']) == p  # final reserved zero omitted
    p['windings'][0]['speeds'][1]['dd'][15] = 0
    with pytest.raises(yp.YDInputError, match='ab'):
        yp.validate(p)
    with pytest.raises(yp.YDInputError, match='非数值'):
        yp.parse_input(binary.replace(b'.96', b'.9junk'), p['name'])


def test_anomalous_geometry_and_zero_frequency_require_review():
    p = specimen()
    p['windings'][0]['speeds'].pop(0)
    p['bb'].extend([3, 5, 2])
    assert yp.parse_input(yp.encode_input(p), p['name']) == p
    with pytest.raises(yp.YDInputError, match='27'):
        yp.require_computable(p)
    p['bb'] = p['bb'][:24]
    p['aa'][0] = 0
    yp.validate(p)
    with pytest.raises(yp.YDInputError, match='频率'):
        yp.require_computable(p)
    p['aa'][0] = 50
    p['aa'][-2:] = [2, 5.5]
    assert yp.require_computable(yp.parse_input(yp.encode_input(p), p['name'])) == p
    p['aa'][-2:] = [5.5, 2]
    with pytest.raises(yp.YDInputError, match='通风道数'):
        yp.require_computable(p)


def test_install_is_atomic_and_model_files_are_verified(tmp_path, monkeypatch):
    dest = tmp_path / 'models'
    monkeypatch.setenv('DCSJ_YD_RESOURCES', str(dest))
    constants = b'synthetic constants'
    monkeypatch.setattr(yr, 'CONST_SHA256', hashlib.sha256(constants).hexdigest())
    archive = tmp_path / 'fixture.zip'

    def write(tables):
        with ZipFile(archive, 'w') as zipped:
            zipped.writestr('test/const', tables)
            zipped.writestr('test/MY-CASE.in', yp.encode_input(specimen()))
            zipped.writestr('test/inp.in', b'temporary')

    assert not yr.status()['available']
    write(constants)
    installed = yr.install(archive)
    with ZipFile(archive, 'a') as zipped:
        zipped.writestr('test/YD.EXE', b'ignored')
        zipped.writestr('test/yd.exe', b'also ignored')
    assert yr.install(archive) == installed
    record = yr.example()
    assert record['name'] == 'MY-CASE' and [s['poles'] for s in record['speeds']] == [8, 2, 4]
    assert yr.models(q='my case')['total'] == 1
    assert yr.models(q='other')['total'] == 0
    assert yr.model(record['id'])['parameters']['name'] == 'MY-CASE'
    with pytest.raises(NotFoundError):
        yr.model('missing')
    assert set(p.name for p in yr.engine_dir().iterdir()) == {'manifest.json', yr.CATALOG, 'CONST'}
    write(b'unexpected version')
    with pytest.raises(yr.YDResourceError, match='不匹配'):
        yr.install(archive)
    assert yr.status()['available']
    (Path(installed['directory']) / 'CONST').write_bytes(b'bad')
    assert not yr.status()['available']
    write(constants)
    assert yr.install(archive) == installed
    assert yr.status()['available']

    root = Path(installed['directory'])
    (root / yr.CATALOG).write_bytes(b'{}')
    with pytest.raises(yr.YDResourceError, match='型号库校验失败'):
        yr.engine_dir()
    assert not yr.status()['available']
    assert yr.install(archive) == installed

    def fail(exc):
        def run(*args):
            raise exc
        return run

    monkeypatch.setattr(yd_engine, 'calculate', fail(yd_engine.YDCalculationError('某档未生成')))
    assert yr.verify_installation(root) == {'calculation_failed': 1}
    assert yr.model(record['id'])['verification'] == 'calculation_failed'
    assert '未完成' in yr.models()['items'][0]['issue']
    assert yp.require_computable(yr.model(record['id'])['parameters'])
    monkeypatch.setattr(yd_engine, 'calculate', fail(yd_engine.YDEngineUnavailable('运行环境缺失')))
    with pytest.raises(yr.YDResourceError, match='环境不可用'):
        yr.verify_installation(root)
    assert yr.example()['verification'] == 'calculation_failed'
    monkeypatch.setattr(yd_engine, 'calculate', lambda *args: {'warnings': ['25% 负载未收敛']})
    assert yr.verify_installation(root) == {'rated_only': 1}
    assert yr.example()['available_for_calculation'] and '25%' in yr.example()['issue']
    monkeypatch.setattr(yd_engine, 'calculate', lambda *args: {})
    assert yr.verify_installation(root) == {'verified': 1}
    assert yr.example()['verification'] == 'verified'
    with monkeypatch.context() as update:
        update.setattr(yd_engine, 'kernel_sha256', lambda: '1' * 64)
        assert yr.example()['verification'] == 'unverified'

    with ZipFile(archive, 'a') as zipped:
        zipped.writestr('test/OTHER.in', yp.encode_input(specimen()))
    newer = yr.install(archive)
    assert newer['package_id'] != installed['package_id']
    assert yr.model(record['id'])['package_id'] == newer['package_id']
    old = yr.model(record['id'], installed['package_id'])
    assert old['package_id'] == installed['package_id'] and old['verification'] == 'verified'
    with pytest.raises(yp.YDInputError):
        yr.model(record['id'], '../' + installed['package_id'])
    with pytest.raises(NotFoundError):
        yr.model(record['id'], 'f'*64)


def test_legacy_install_keeps_model_reference_without_executable(tmp_path, monkeypatch):
    base = tmp_path / 'resources'
    monkeypatch.setenv('DCSJ_YD_RESOURCES', str(base))
    constants = b'synthetic tables'
    monkeypatch.setattr(yr, 'CONST_SHA256', hashlib.sha256(constants).hexdigest())
    archive = tmp_path / 'input.zip'
    with ZipFile(archive, 'w') as zipped:
        zipped.writestr('CONST', constants)
        zipped.writestr('SYN.in', yp.encode_input(specimen()))
    new = yr.install(archive)
    original = yr.example()
    catalog = (Path(new['directory']) / yr.CATALOG).read_bytes()
    legacy = yr._json({'format_version': 1, 'files': {
        'YD.EXE': 'd' * 64, 'CONST': yr.CONST_SHA256, yr.CATALOG: hashlib.sha256(catalog).hexdigest()}})
    identity = hashlib.sha256(legacy).hexdigest()
    old = base / identity
    old.mkdir()
    (old / 'manifest.json').write_bytes(legacy)
    (old / 'CONST').write_bytes(constants)
    (old / yr.CATALOG).write_bytes(catalog)
    (base / 'current').write_text(identity)
    assert yr.engine_dir() == old
    assert yr.status()['engine_sha256'] == yd_engine.kernel_sha256()
    assert yr.example() == {**original, 'package_id': identity}
    assert yr.install(archive) == new
    assert yr.model(original['id'], identity)['package_id'] == identity
