"""YD input layout, private catalog installation and package integrity with synthetic resources."""
import hashlib
from pathlib import Path
from zipfile import ZipFile

import pytest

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


def test_install_is_atomic_and_model_files_are_verified(tmp_path, monkeypatch):
    dest = tmp_path / 'models'
    monkeypatch.setenv('DCSJ_YD_RESOURCES', str(dest))
    blobs = {'YD.EXE': b'synthetic engine', 'CONST': b'synthetic constants'}
    monkeypatch.setattr(yr, 'RUNTIME_FILES', {k: hashlib.sha256(v).hexdigest() for k, v in blobs.items()})
    archive = tmp_path / 'fixture.zip'

    def write(engine):
        with ZipFile(archive, 'w') as zipped:
            zipped.writestr('test/YD.EXE', engine)
            zipped.writestr('test/const', blobs['CONST'])
            zipped.writestr('test/MY-CASE.in', yp.encode_input(specimen()))
            zipped.writestr('test/inp.in', b'temporary')
            zipped.writestr('test/MANUAL.EXE', b'not exported')

    assert not yr.status()['available']
    write(blobs['YD.EXE'])
    installed = yr.install(archive)
    assert yr.install(archive) == installed
    record = yr.example()
    assert record['name'] == 'MY-CASE' and [s['poles'] for s in record['speeds']] == [8, 2, 4]
    assert yr.models(q='my case')['total'] == 1
    assert yr.models(q='other')['total'] == 0
    assert yr.model(record['id'])['parameters']['name'] == 'MY-CASE'
    with pytest.raises(NotFoundError):
        yr.model('missing')
    assert set(p.name for p in yr.engine_dir().iterdir()) == {'manifest.json', yr.CATALOG, *blobs}
    write(b'unexpected version')
    with pytest.raises(yr.YDResourceError, match='不匹配'):
        yr.install(archive)
    assert yr.status()['available']
    (Path(installed['directory']) / 'CONST').write_bytes(b'bad')
    assert not yr.status()['available']
    write(blobs['YD.EXE'])
    assert yr.install(archive) == installed
    assert yr.status()['available']

    from dcsj import yd_engine
    monkeypatch.setattr(yd_engine, 'emulator_path', lambda: 'test')
    root = Path(installed['directory'])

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
    monkeypatch.setattr(yd_engine, 'calculate', fail(yd_engine.YDTimeoutError('超时')))
    assert yr.verify_installation(root) == {'unverified': 1}
    assert yr.example()['available_for_calculation']
    monkeypatch.setattr(yd_engine, 'calculate', lambda *args: {})
    assert yr.verify_installation(root) == {'verified': 1}
    assert yr.example()['verification'] == 'verified'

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
