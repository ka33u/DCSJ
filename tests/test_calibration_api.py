"""Signed bench measurements and traceable calibration through the public API."""
import json
import uuid

import pytest

from dcsj import calculations, storage


def save_run(module, efficiency, *, power=12, name='Test design', model='Synthetic', stator_loss_w=None):
    identity = str(uuid.uuid4())
    with storage.connect() as db:
        if module == 'main':
            params = {'SizeX': model, 'kW': power, 'p': 4, 'f': 50, 'Jiefa': 'Y', 'Ufai': 230}
            result = {'values': {'ATA1': efficiency, 'PF1': .8}, 'inputs': params}
            if stator_loss_w is not None:
                result['values'].update(Pcu=stator_loss_w, P0=375)
            db.execute('INSERT INTO calculations(id,name,parameters,result,created_at) VALUES(?,?,?,?,?)',
                       (identity, name, storage.dumps(params), storage.dumps(result), storage.now()))
        else:
            params = {'TYP': model, 'P2': power, 'P': 4, 'HZ': 50, 'U1': 400}
            result = {'metrics': {'efficiency': efficiency, 'power_factor': .8}}
            if stator_loss_w is not None:
                result['details'] = {'stator_copper_loss_w': stator_loss_w}
            db.execute('INSERT INTO tx_calculations VALUES(?,?,?,?,?)',
                       (identity, name, storage.dumps(params), storage.dumps(result), storage.now()))
    return f'/api/v1/calibration/{module}/calculations/{identity}'


def trial(sample, **measured):
    return {'sample': sample, 'tested_on': '2026-12-10', 'measured': measured,
            'rated_conditions_confirmed': True, 'conditions': '额定电源', 'notes': '合成样本'}


def post(client, url, body):
    response = client.post(url, json=body)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize('module', ['main', 'tx'])
def test_frozen_fit_new_design_retest_and_idempotency(client, module):
    base, revision = save_run(module, .9), save_run(module, .92)
    initial = client.get(revision).json()
    one = trial('01', efficiency_pct=88, power_factor=.81)
    a = post(client, base + '/tests', one)
    b = post(client, base + '/tests', trial('02', efficiency_pct=89))
    assert post(client, base + '/tests', one)['id'] == a['id']
    body = {'name': '样机标定', 'test_ids': [b['id'], a['id']]}
    profile = post(client, base + '/profiles', body)
    body['test_ids'].reverse()
    assert post(client, base + '/profiles', body)['id'] == profile['id']
    assert profile['author'] == '张工'
    assert profile['coefficients']['efficiency_pct'] == {'count': 2, 'offset': -1.5}
    assert profile['coefficients']['power_factor']['count'] == 1
    use = {'profile_id': profile['id']}
    in_sample = post(client, base + '/applications', use)
    assert in_sample['fitted_to_target'] and all(check['training'] for check in in_sample['checks'])
    workspace = client.get(revision).json()
    assert workspace['applications'] == []
    proposed, = workspace['profiles']
    preview = proposed.pop('preview_rows')
    assert proposed == profile
    target = post(client, revision + '/applications', use)
    assert preview == target['rows']
    assert not target['fitted_to_target'] and target['checks'] == []
    assert target['rows'][0]['corrected'] == 90.5
    assert post(client, revision + '/applications', use)['id'] == target['id']

    client.post('/api/v1/auth/login', json={'username': '试验员乙', 'password': '1234'})
    new = post(client, revision + '/tests', trial('03', efficiency_pct=90))
    assert new['author'] == '试验员乙' and new['author_id'] != a['author_id']
    workspace = client.get(revision).json()
    assert len(workspace['applications']) == 1
    check, = workspace['applications'][0]['checks']
    assert check['test_id'] == new['id'] and not check['training']
    assert check['rows'][0]['delta'] == -2 and check['rows'][0]['corrected_delta'] == -.5
    assert workspace['predicted'] == initial['predicted']
    assert len(client.get(base).json()['tests']) == 2


def test_reference_validation_and_deletion_protection(client):
    source = save_run('main', .9)
    target = save_run('main', .92)
    other = save_run('main', .92, power=25)
    tx = save_run('tx', .9)
    record = post(client, source + '/tests', trial('S', power_factor=.75))
    fit = {'name': 'F', 'test_ids': [record['id']]}
    assert client.post(other + '/profiles', json=fit).status_code == 409
    assert client.post(source + '/profiles', json={**fit, 'test_ids': fit['test_ids'] * 2}).status_code == 422
    use = {'profile_id': post(client, source + '/profiles', fit)['id']}
    for incompatible in (other, tx):
        assert client.get(incompatible).json()['profiles'] == []
        assert client.post(incompatible + '/applications', json=use).status_code == 409
    assert client.post(tx + '/applications', json={'profile_id': 'missing'}).status_code == 404
    post(client, target + '/applications', use)
    for referenced in (source, target):
        assert client.delete('/api/v1/calculations/' + referenced.rsplit('/', 1)[1]).status_code == 409
    result = calculations.cleanup(name_prefix='Test design', action='delete', dry_run=False)
    assert result['changed'] == 1
    assert {row['id'] for row in result['skipped']} == {s.rsplit('/', 1)[1] for s in (source, target)}


def test_rejected_trials_have_no_side_effects_and_require_login(client):
    base = save_run('tx', .9)
    good = trial('T', efficiency_pct=91)
    for overwrite in ({'rated_conditions_confirmed': False}, {'rated_conditions_confirmed': 'true'},
                      {'measured': {'efficiency_pct': True}}, {'measured': {'efficiency_pct': 120}},
                      {'measured': {'invented': 2}}, {'tested_on': '2026-02-31'}, {'sample': ' '},
                      {'measured': {'speed_rpm': 1490}}, {'author': '伪造'}):
        assert client.post(base + '/tests', json={**good, **overwrite}).status_code == 422
    assert client.get(base).json()['tests'] == []
    with storage.connect() as db:
        assert not db.execute('SELECT 1 FROM calibration_contexts').fetchone()
    client.post('/api/v1/auth/logout')
    assert client.get(base).status_code == 401
    assert client.post(base + '/tests', json=good).status_code == 401


@pytest.mark.parametrize('module', ['main', 'tx'])
def test_directory_without_opening_or_creating_a_calculation(client, module):
    url = f'/api/v1/calibration/{module}/records'
    source = save_run(module, .9, name='初版')
    target = save_run(module, .92, name='二版')
    source_id, target_id = (path.rsplit('/', 1)[1] for path in (source, target))
    other = save_run('tx' if module == 'main' else 'main', .9)
    post(client, other + '/tests', trial('不同模块', efficiency_pct=89))
    snapshots = client.get(url, params={'kind': 'calculations', 'q': 'synthetic'}).json()
    assert snapshots['total'] == 2
    newest, oldest = snapshots['items']
    assert [newest['id'], oldest['id']] == [target_id, source_id]
    assert (newest['model'], newest['power_kw'], newest['frequency_hz']) == ('Synthetic', 12, 50)
    with storage.connect() as db:
        assert db.execute('SELECT count(*) FROM calibration_contexts').fetchone()[0] == 1

    a = post(client, source + '/tests', trial('AB%_01', efficiency_pct=89))
    post(client, source + '/tests', trial('ABX02', efficiency_pct=88))
    p = post(client, source + '/profiles', {'name': '台架标定', 'test_ids': [a['id']]})
    applied = post(client, target + '/applications', {'profile_id': p['id']})
    if module == 'main':
        with storage.connect() as db:
            db.execute('UPDATE calculations SET archived=1 WHERE id=?', (source_id,))
    tests = client.get(url, params={'q': '张工 Ａb%_ 合成样本'}).json()
    assert tests['total'] == 1
    sample, = tests['items']
    assert (sample['id'], sample['name'], sample['model'], sample['tested_on'], sample['metric_count']) == (
        a['id'], 'AB%_01', 'Synthetic', '2026-12-10', 1)
    assert sample['calculation_id'] == source_id and sample['archived'] == (module == 'main')
    assert sample['author'] == '张工' and sample['created_at'] == a['created_at']
    page = client.get(url, params={'limit': 1, 'offset': 999}).json()
    assert page['total'] == 2 and page['offset'] == 1 and page['items'][0]['id'] == a['id']
    profile, = client.get(url, params={'kind': 'profiles', 'q': '台架 初版'}).json()['items']
    assert (profile['calculation_id'], profile['id'], profile['sample_count']) == (source_id, p['id'], 1)
    application, = client.get(url, params={'kind': 'applications', 'q': '台架 初版 二版'}).json()['items']
    assert (application['id'], application['profile_id'], application['source_calculation_id'],
            application['calculation_id']) == (applied['id'], p['id'], source_id, target_id)
    for invalid in ({'kind': 'invalid'}, {'limit': 0}, {'limit': 101}, {'offset': -1}):
        assert client.get(url, params=invalid).status_code == 422
    client.post('/api/v1/auth/logout')
    assert client.get(url).status_code == 401


@pytest.mark.parametrize('module', ['main', 'tx'])
def test_directory_filter_matches_profile_application_rules(client, module):
    url = f'/api/v1/calibration/{module}/records'
    source = save_run(module, .9)
    match = save_run(module, .92, name='迭代', model='　Synthetic\t')
    others = [save_run(module, .9, power=24), save_run(module, .9, model='X'), save_run(module, None)]
    sample = post(client, source + '/tests', trial('S', efficiency_pct=90))
    profile = post(client, source + '/profiles', {'name': 'A', 'test_ids': [sample['id']]})
    params = {'kind': 'calculations', 'profile_id': profile['id']}
    available = client.get(url, params=params).json()
    assert available['total'] == 2
    assert {row['id'] for row in available['items']} == {path.rsplit('/', 1)[1] for path in (source, match)}
    assert client.get(url, params={**params, 'q': '迭代'}).json()['total'] == 1
    for path in others:
        assert client.post(path + '/applications', json={'profile_id': profile['id']}).status_code == 409
    post(client, match + '/applications', {'profile_id': profile['id']})
    assert client.get(url, params={**params, 'profile_id': 'missing'}).status_code == 404
    other_module = 'tx' if module == 'main' else 'main'
    assert client.get(f'/api/v1/calibration/{other_module}/records', params=params).status_code == 409
    assert client.get(url, params={**params, 'kind': 'tests'}).status_code == 422


@pytest.mark.parametrize('module', ['main', 'tx'])
def test_partial_no_load_and_loss_records_fit_and_retest(client, module):
    source = save_run(module, .9, stator_loss_w=144)
    target = save_run(module, .92, stator_loss_w=160)
    missing = save_run(module, .9)
    url = f'/api/v1/calibration/{module}/records'
    observations = trial('空载记录', no_load_line_voltage_v=380, no_load_frequency_hz=50,
                         no_load_current_l1_a=3, no_load_current_l2_a=3.1, no_load_current_l3_a=3.3,
                         no_load_speed_rpm=1499, no_load_power_w=390, no_load_stator_copper_loss_w=12)
    recorded = post(client, source + '/tests', observations)
    # This non-rated-voltage bench run is searchable but cannot supply a correction.
    assert recorded['measured'] == observations['measured']
    assert {row['key'] for row in recorded['rows']} == set(observations['measured']) | {'no_load_current_a'}
    assert all(row['delta'] is None for row in recorded['rows'])
    assert post(client, source + '/tests', observations)['id'] == recorded['id']
    fit = {'name': '仅有观测', 'test_ids': [recorded['id']]}
    assert client.post(source + '/profiles', json=fit).status_code == 422
    indexed, = client.get(url, params={'q': '空载试验'}).json()['items']
    assert indexed['metric_count'] == len(observations['measured']) and indexed['can_fit'] is False

    mixed = post(client, source + '/tests', trial('分离损耗', no_load_frequency_hz=55,
                 no_load_power_w=400, stator_copper_loss_w=154))
    indexed, = client.get(url, params={'q': '损耗试验 定子'}).json()['items']
    assert indexed['id'] == mixed['id'] and indexed['can_fit'] is True
    invalid = {**fit, 'test_ids': [mixed['id'], recorded['id']]}
    assert client.post(source + '/profiles', json=invalid).status_code == 422
    profile = post(client, source + '/profiles', {'name': '铜耗修正', 'test_ids': [mixed['id']]})
    assert profile['coefficients'] == {'stator_copper_loss_w': {'count': 1, 'offset': 10}}
    params = {'kind': 'calculations', 'profile_id': profile['id']}
    targets = client.get(url, params=params).json()['items']
    assert {row['id'] for row in targets} == {path.rsplit('/', 1)[1] for path in (source, target)}
    assert client.post(missing + '/applications', json={'profile_id': profile['id']}).status_code == 409
    applied = post(client, target + '/applications', {'profile_id': profile['id']})
    correction, = applied['rows']
    assert (correction['predicted'], correction['corrected'], correction['unit']) == (160, 170, 'W')
    post(client, target + '/tests', observations)
    assert client.get(target).json()['applications'][0]['checks'] == []
    verified = post(client, target + '/tests', trial('损耗复测', no_load_current_l1_a=2.8, stator_copper_loss_w=160))
    check, = client.get(target).json()['applications'][0]['checks']
    assert check['test_id'] == verified['id']
    row, = check['rows']
    assert (row['key'], row['delta'], row['corrected_delta']) == ('stator_copper_loss_w', 0, -10)

    # Omitting a previously unavailable loss prediction preserves the measured value without fitting.
    unknown = post(client, missing + '/tests', trial('历史快照实测', iron_loss_w=50))
    row, = unknown['rows']
    assert row['measured'] == 50 and row['predicted'] is None and row['delta'] is None
    assert client.get(missing).json()['tests'][0] == unknown


def test_non_rated_no_load_retests_do_not_verify_a_rated_calibration(client):
    source = save_run('main', .9, stator_loss_w=144)
    source_test = post(client, source + '/tests', trial('额定电源', no_load_power_w=380))
    profile = post(client, source + '/profiles', {'name': '空载功率', 'test_ids': [source_test['id']]})
    assert profile['coefficients'] == {'no_load_power_w': {'count': 1, 'offset': 5}}
    post(client, source + '/applications', {'profile_id': profile['id']})
    off_rating = post(client, source + '/tests', trial('变频空载', no_load_power_w=320, no_load_frequency_hz=40))
    power_row = next(row for row in off_rating['rows'] if row['key'] == 'no_load_power_w')
    assert power_row['comparison_status'] == 'off_rating' and power_row['delta'] is None
    state = client.get(source).json()
    assert len(state['tests']) == 2
    check, = state['applications'][0]['checks']
    assert check['training'] and check['test_id'] == source_test['id']


def test_existing_signed_trial_without_group_metadata_still_fits_and_retries(client):
    source = save_run('main', .90)
    submission = trial('旧样机', efficiency_pct=88)
    entry = post(client, source + '/tests', submission)
    with storage.connect() as db:
        old = json.loads(db.execute('SELECT document FROM calibration_tests WHERE id=?', (entry['id'],)).fetchone()[0])
        # Shape of the original signed rows stored before the no-load and loss sections were available.
        old_row, = old['rows']
        old['rows'] = [{key: old_row[key] for key in ('key', 'label', 'unit', 'delta_unit', 'measured', 'predicted', 'delta')}]
        db.execute('UPDATE calibration_tests SET document=? WHERE id=?', (storage.dumps(old), entry['id']))
    retry = post(client, source + '/tests', submission)
    assert retry['id'] == entry['id'] and retry['rows'] == old['rows']
    directory = '/api/v1/calibration/main/records'
    indexed, = client.get(directory, params={'q': '额定性能 效率'}).json()['items']
    assert indexed['id'] == entry['id'] and indexed['metric_count'] == 1 and indexed['can_fit']
    profile = post(client, source + '/profiles', {'name': '历史数据', 'test_ids': [entry['id']]})
    assert profile['coefficients'] == {'efficiency_pct': {'offset': -2, 'count': 1}}
    application = post(client, source + '/applications', {'profile_id': profile['id']})
    check, = application['checks']
    assert check['training'] and check['rows'][0]['corrected_delta'] == 0
