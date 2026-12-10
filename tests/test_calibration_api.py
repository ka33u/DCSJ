"""Signed bench measurements and traceable calibration through the public API."""
import uuid

import pytest

from dcsj import calculations, storage


def save_run(module, efficiency, *, power=12):
    identity = str(uuid.uuid4())
    with storage.connect() as db:
        if module == 'main':
            params = {'SizeX': 'Synthetic', 'kW': power, 'p': 4, 'f': 50, 'Jiefa': 'Y', 'Ufai': 230}
            result = {'values': {'ATA1': efficiency, 'PF1': .8}, 'inputs': params}
            db.execute('INSERT INTO calculations(id,name,parameters,result,created_at) VALUES(?,?,?,?,?)',
                       (identity, 'Test design', storage.dumps(params), storage.dumps(result), storage.now()))
        else:
            params = {'TYP': 'Synthetic', 'P2': power, 'P': 4, 'HZ': 50, 'U1': 400}
            result = {'metrics': {'efficiency': efficiency, 'power_factor': .8}}
            db.execute('INSERT INTO tx_calculations VALUES(?,?,?,?,?)',
                       (identity, 'Test design', storage.dumps(params), storage.dumps(result), storage.now()))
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
