"""Attach signed bench tests and reproducible corrections to immutable calculation snapshots."""
import hashlib
import json
import uuid

from . import calibration
from .storage import ConflictError, NotFoundError, audit, connect, dumps, now


def _snapshot(db, module, identity):
    table = {'main': 'calculations', 'tx': 'tx_calculations'}[module]
    row = db.execute(f'SELECT id,name,parameters,result FROM {table} WHERE id=?', (identity,)).fetchone()
    if row is None:
        raise NotFoundError('计算记录不存在，请先保存本次计算')
    result = json.loads(row['result'])
    parameters = json.loads(row['parameters'])
    record = ({**result, 'inputs': parameters, 'name': row['name'], 'calculation_id': identity}
              if module == 'main' else
              {'result': result, 'parameters': parameters, 'name': row['name'], 'id': identity})
    return {'module': module, 'calculation_id': identity, 'name': row['name'], **calibration.describe(module, record)}


def _context(db, module, identity, *, create=False):
    column = {'main': 'main_id', 'tx': 'tx_id'}[module]
    if create:
        db.execute(f'INSERT INTO calibration_contexts({column}) VALUES (?) ON CONFLICT({column}) DO NOTHING', (identity,))
    row = db.execute(f'SELECT id FROM calibration_contexts WHERE {column}=?', (identity,)).fetchone()
    return row['id'] if row else None


def _document(row):
    return {**json.loads(row['document']), 'id': row['id'], 'created_at': row['created_at'],
            'author_id': row['author_id'], 'author': row['username']}


def _select(table):
    return (f'SELECT e.*,u.username FROM {table} e '
            'JOIN auth_users u ON u.id=e.author_id ')


def _list(db, table, context):
    rows = db.execute(_select(table) + 'WHERE e.context_id=? ORDER BY e.created_at DESC,e.id', (context,))
    return [_document(row) for row in rows]


def _save_submission(db, table, action, context, user, submission, document):
    # Exact retries retain the first signed record. Distinct specimens, notes or test dates remain separate.
    encoded = json.dumps(submission, sort_keys=True, ensure_ascii=False, allow_nan=False)
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    row = db.execute(_select(table) + 'WHERE e.context_id=? AND e.author_id=? AND e.submission_hash=?',
                     (context, user['id'], digest)).fetchone()
    if row is not None:
        return _document(row)
    identity, stamp = str(uuid.uuid4()), now()
    db.execute(f'INSERT INTO {table}(id,context_id,document,author_id,created_at,submission_hash) VALUES(?,?,?,?,?,?)',
               (identity, context, dumps(document), user['id'], stamp, digest))
    audit(db, action, identity, {'actor': user['id'], 'calculation_id': document['calculation_id']})
    return {**document, 'id': identity, 'created_at': stamp, 'author_id': user['id'], 'author': user['username']}


def _checks(application, tests):
    corrections = {row['key']: row for row in application['rows']}
    checks = []
    for test in tests:
        rows = []
        for row in test['rows']:
            correction = corrections.get(row['key'])
            if correction is None:
                continue
            corrected = correction['corrected']
            rows.append({**row, 'corrected': corrected,
                         'corrected_delta': None if corrected is None else row['measured'] - corrected})
        checks.append({'test_id': test['id'], 'sample': test['sample'], 'tested_on': test['tested_on'],
                       'training': test['id'] in application['test_ids'], 'rows': rows})
    return checks


def workspace(module, identity):
    with connect() as db:
        db.execute('BEGIN')
        snapshot = _snapshot(db, module, identity)
        context = _context(db, module, identity)
        tests = _list(db, 'calibration_tests', context)
        applications = _list(db, 'calibration_applications', context)
        for entry in applications:
            entry['checks'] = _checks(entry, tests)
        column = {'main': 'main_id', 'tx': 'tx_id'}[module]
        records = db.execute(_select('calibration_profiles') +
                             f'JOIN calibration_contexts c ON c.id=e.context_id WHERE c.{column} IS NOT NULL '
                             "AND json_extract(e.document,'$.conditions.model')=? ORDER BY e.created_at DESC,e.id",
                             (snapshot['conditions']['model'],))
        profiles = []
        for row in records:
            profile = _document(row)
            if row['context_id'] == context or calibration.compatible(profile['conditions'], snapshot['conditions']):
                preview = calibration.apply(profile['coefficients'], snapshot['predicted'], snapshot['conditions'])
                profiles.append({**profile, 'preview_rows': preview})
        return {**snapshot, 'tests': tests, 'applications': applications, 'profiles': profiles}


def add_test(module, identity, submission, user):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        snapshot = _snapshot(db, module, identity)
        rows = calibration.compare(snapshot['predicted'], submission['measured'], snapshot['conditions'])
        context = _context(db, module, identity, create=True)
        document = {**submission, 'module': module, 'calculation_id': identity, 'rows': rows,
                    'rated_conditions': snapshot['conditions']}
        return _save_submission(db, 'calibration_tests', 'calibration.test_recorded', context, user, submission, document)


def add_profile(module, identity, name, test_ids, user):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        snapshot = _snapshot(db, module, identity)
        context = _context(db, module, identity)
        ordered = sorted(test_ids)
        placeholders = ','.join('?' for _ in ordered)
        selected = db.execute('SELECT document FROM calibration_tests WHERE context_id=? '
                              f'AND id IN ({placeholders}) ORDER BY id', [context, *ordered]).fetchall()
        if not selected or len(selected) != len(ordered):
            raise ConflictError('所选试验必须是本次计算的不同试验记录')
        coefficients = calibration.fit([json.loads(row['document'])['rows'] for row in selected])
        submission = {'name': name, 'test_ids': ordered}
        document = {**submission, 'method': 'mean-measured-minus-predicted-v1', 'calculation_id': identity,
                    'module': module, 'conditions': snapshot['conditions'], 'coefficients': coefficients}
        return _save_submission(db, 'calibration_profiles', 'calibration.profile_created', context, user, submission, document)


def apply_profile(module, identity, profile_id, user):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        snapshot = _snapshot(db, module, identity)
        row = db.execute(_select('calibration_profiles') + 'WHERE e.id=?', (profile_id,)).fetchone()
        if row is None:
            raise NotFoundError('标定方案不存在')
        profile = _document(row)
        same_record = profile['calculation_id'] == identity
        if profile['module'] != module or not (same_record or calibration.compatible(profile['conditions'], snapshot['conditions'])):
            raise ConflictError('标定方案与目标计算的模块、型号或额定工况不一致')
        context = _context(db, module, identity, create=True)
        existing = db.execute(_select('calibration_applications') + 'WHERE e.context_id=? AND e.profile_id=?',
                              (context, profile_id)).fetchone()
        if existing:
            application = _document(existing)
        else:
            rows = calibration.apply(profile['coefficients'], snapshot['predicted'], snapshot['conditions'])
            if not any(row['predicted'] is not None for row in rows):
                raise ConflictError('标定方案与目标计算没有可比指标')
            document = {'module': module, 'calculation_id': identity, 'profile_id': profile_id,
                        'profile_name': profile['name'], 'test_ids': profile['test_ids'],
                        'source_calculation_id': profile['calculation_id'], 'fitted_to_target': same_record,
                        'method': profile['method'], 'rows': rows}
            app_id, stamp = str(uuid.uuid4()), now()
            db.execute('INSERT INTO calibration_applications(id,context_id,profile_id,document,author_id,created_at) '
                       'VALUES (?,?,?,?,?,?)', (app_id, context, profile_id, dumps(document), user['id'], stamp))
            audit(db, 'calibration.profile_applied', app_id, {'actor': user['id'], 'calculation_id': identity,
                                                             'profile_id': profile_id})
            application = {**document, 'id': app_id, 'created_at': stamp, 'author_id': user['id'], 'author': user['username']}
        return {**application, 'checks': _checks(application, _list(db, 'calibration_tests', context))}
