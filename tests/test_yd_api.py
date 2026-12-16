"""YD public endpoints and durable calculation history, using synthetic data."""
import pytest

from dcsj import yd_engine, yd_resources, yd_runs


def inputs():
    shared = [50, .94, 1, 2, .25, .06, .02, .04, -2, 0, 0]
    geometry = [36, 28, 150, 105, 38, .35, 3, 1, 30, 5, 7, 12, 1, 1, 1, .5, 30, 5, 2, 0, 0, 15, 0, 165]
    winding = [2, 8, 125, 0, 0, 55, 0, 0, 0, 1, .9, 0, 0, 0]
    low = [2, 4, 220, .84, .83, 6, 1.5, 2, 1, .015, .02, 0, 0, 0, 0, 4, 0, 0, 0, 0, 0]
    high = [3, 2, 220, .84, .83, 6, 1.5, 2, 1, .015, .02, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    return {'name': '试制双速', 'aa': shared, 'bb': geometry, 'windings': [{'cc': winding, 'speeds': [{'dd': low}, {'dd': high}]}]}


def test_run_exports_and_history_survive_resource_removal(client, monkeypatch, tmp_path):
    root = '/api/v1/yd'
    params = inputs()
    payload = {'parameters': params}
    exported = client.post(root + '/export-input', json=payload)
    assert exported.status_code == 200, exported.text
    parsed = client.post(root + '/import-input', json={'text': exported.text, 'name': params['name']})
    assert parsed.json()['parameters'] == params
    assert client.post(root + '/validate', json=payload).json()['valid']
    monkeypatch.setattr(yd_resources, 'engine_dir', lambda: tmp_path)
    monkeypatch.setattr(yd_engine, 'calculate', lambda inputs, directory: {
        'speeds': [{'poles': 4}, {'poles': 2}], 'report_text': '合成输出 <test>', 'engine': yd_engine.ENGINE_ID})
    preview = client.post(root + '/calculate', json={**payload, 'persist': False})
    assert preview.status_code == 200 and preview.json()['id'] is None
    assert client.get(root + '/calculations').json()['total'] == 0
    response = client.post(root + '/calculate', json=payload)
    assert response.status_code == 200
    saved = response.json()
    assert saved['author'] == '张工' and saved['parameters'] == params
    assert saved['result']['source']['kind'] == 'manual'
    assert [r['poles'] for r in saved['result']['speeds']] == [4, 2]
    assert client.get(root + '/calculations', params={'q':'试制'}).json()['items'][0]['id'] == saved['id']
    assert client.get(root + '/calculations', params={'q':'缺席'}).json()['total'] == 0
    def fail(*args):
        raise yd_engine.YDEngineUnavailable('缺少计算资源')
    monkeypatch.setattr(yd_resources, 'engine_dir', fail)
    assert client.get(root + '/calculations/' + saved['id']).json() == saved
    print_view = client.get('/yd/reports/' + saved['id']).text
    assert '&lt;test&gt;' in print_view and 'YD 原生 Python 核心' in print_view
    assert client.post(root + '/calculate', json=payload).status_code == 503
    assert client.get(root + '/calculations').json()['total'] == 1
    assert client.get(root + '/calculations/not-saved').status_code == 404
    client.post('/api/v1/auth/logout')
    assert client.get(root + '/calculations').status_code == 401


def test_status_and_previous_report_distinguish_calculation_engines(client, monkeypatch, tmp_path):
    monkeypatch.setenv('DCSJ_YD_RESOURCES', str(tmp_path))
    status = client.get('/api/v1/yd/status').json()
    assert status['engine'] == 'yd-python' and not status['engine_available']
    monkeypatch.setattr(yd_runs, 'get', lambda _: {
        'name': '历史计算', 'author': '张工', 'created_at': '2026-01-01',
        'result': {'engine': 'yd-dos-fortran', 'speeds': [], 'report_text': '旧版计算结果'},
    })
    report = client.get('/yd/reports/legacy').text
    assert '原版 YD Fortran 核心' in report and '旧版计算结果' in report
    assert '原生 Python' not in report


@pytest.mark.parametrize('path', ['/validate', '/calculate', '/export-input'])
def test_bad_deck_is_rejected_before_starting_kernel(client, path):
    response = client.post('/api/v1/yd' + path, json={'parameters': {'name': '不完整'}})
    assert response.status_code == 422


def test_failed_engine_keeps_history_empty(client, tmp_path, monkeypatch):
    monkeypatch.setattr(yd_resources, 'engine_dir', lambda: tmp_path)
    def fail(*args):
        raise yd_engine.YDCalculationError('某个速度档缺少结果')
    monkeypatch.setattr(yd_engine, 'calculate', fail)
    response = client.post('/api/v1/yd/calculate', json={'parameters': inputs()})
    assert response.status_code == 422
    assert yd_runs.history('', 10, 0)['total'] == 0


def test_existing_input_keeps_its_source_package_after_catalog_switch(client, tmp_path, monkeypatch):
    old, current = 'a' * 64, 'b' * 64
    original = inputs()
    edited = inputs()
    edited['bb'][5] += .02
    def source(identity, version):
        assert identity == 'source-id' and version == old
        return {'id': identity, 'package_id': old, 'name': original['name'], 'parameters': original}
    monkeypatch.setattr(yd_resources, 'model', source)
    monkeypatch.setattr(yd_resources, 'engine_dir', lambda: tmp_path / current)
    monkeypatch.setattr(yd_engine, 'calculate', lambda *_: {'speeds': [], 'report_text': '测试'})
    record = client.post('/api/v1/yd/calculate', json={
        'parameters': edited, 'base_model_id': 'source-id', 'base_package_id': old}).json()
    result = record['result']
    assert result['package_id'] == current and result['source']['package_id'] == old
    assert result['input_sha256'] != result['source']['base_input_sha256']
