"""Attach signed bench tests and reproducible corrections to immutable calculation snapshots."""
import hashlib
import json
import unicodedata
import uuid

from . import calibration
from .design_catalog import _rating_number
from .storage import ConflictError, NotFoundError, audit, connect, dumps, now, snapshot_model_sql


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
            if correction is None or row.get('delta') is None:
                continue
            corrected = correction['corrected']
            rows.append({**row, 'corrected': corrected,
                         'corrected_delta': None if corrected is None else row['measured'] - corrected})
        if rows:
            checks.append({'test_id': test['id'], 'sample': test['sample'], 'tested_on': test['tested_on'],
                           'training': test['id'] in application['test_ids'], 'rows': rows})
    return checks


def _listing_query(module, kind):
    table, column, power_key, frequency_key = {
        'main': ('calculations', 'main_id', 'kW', 'f'),
        'tx': ('tx_calculations', 'tx_id', 'P2', 'HZ'),
    }[module]
    model = snapshot_model_sql(module, 's.')
    archived = 's.archived' if module == 'main' else '0'
    snapshot = f"s.id AS calculation_id, s.name AS calculation_name, coalesce({model},'') AS model, {archived} AS archived"
    if kind == 'calculations':
        return (f"SELECT s.id,s.name,s.created_at,'' AS author,{snapshot},"
                f"CASE WHEN json_valid(s.parameters) THEN json_extract(s.parameters,'$.{power_key}') END AS power_kw,"
                f"CASE WHEN json_valid(s.parameters) THEN json_extract(s.parameters,'$.{frequency_key}') END AS frequency_hz "
                f"FROM {table} s"), []

    source_join = ''
    if kind == 'tests':
        entry_table = 'calibration_tests'
        fields = """json_extract(e.document,'$.sample') AS name,
                    json_extract(e.document,'$.tested_on') AS tested_on,
                    json_extract(e.document,'$.notes') AS notes,
                    json_extract(e.document,'$.conditions') AS conditions,
                    (SELECT count(*) FROM json_each(e.document,'$.measured')) AS metric_count,
                    EXISTS (SELECT 1 FROM json_each(e.document,'$.rows') r
                            WHERE json_type(r.value,'$.delta') IN ('integer','real')) AS can_fit,
                    (SELECT group_concat(DISTINCT CASE json_extract(r.value,'$.group')
                        WHEN 'no_load' THEN '空载试验' WHEN 'loss' THEN '损耗试验' ELSE '额定性能' END)
                     FROM json_each(e.document,'$.rows') r) AS group_names,
                    (SELECT group_concat(json_extract(r.value,'$.label'),' ')
                     FROM json_each(e.document,'$.rows') r) AS metric_names"""
        search = ['tested_on', 'notes', 'conditions', 'group_names', 'metric_names']
    elif kind == 'profiles':
        entry_table = 'calibration_profiles'
        fields = """json_extract(e.document,'$.name') AS name,
                    json_array_length(e.document,'$.test_ids') AS sample_count"""
        search = []
    elif kind == 'applications':
        entry_table = 'calibration_applications'
        fields = """json_extract(e.document,'$.profile_name') AS name, e.profile_id,
                    source.id AS source_calculation_id, source.name AS source_calculation_name,
                    json_array_length(e.document,'$.rows') AS metric_count"""
        source_join = ("JOIN calibration_profiles p ON p.id=e.profile_id "
                       "JOIN calibration_contexts pc ON pc.id=p.context_id "
                       f"JOIN {table} source ON source.id=pc.{column}")
        search = ['profile_id', 'source_calculation_id', 'source_calculation_name']
    else:
        raise ValueError('未知记录类别')
    query = (f"SELECT e.id,e.created_at,u.username AS author,{snapshot},{fields} "
             f"FROM {entry_table} e JOIN auth_users u ON u.id=e.author_id "
             f"JOIN calibration_contexts c ON c.id=e.context_id JOIN {table} s ON s.id=c.{column} "
             f"{source_join}")
    return query, search


def _target_filter(db, module, profile_id):
    row = db.execute('SELECT document FROM calibration_profiles WHERE id=?', (profile_id,)).fetchone()
    if row is None:
        raise NotFoundError('标定方案不存在')
    profile = json.loads(row['document'])
    if module != profile['module']:
        raise ConflictError('标定方案属于其他计算模块')
    source = profile['conditions']

    def applicable(identity, parameters, result):
        params = json.loads(parameters)
        if not isinstance(params, dict) or result is None:
            return False
        sections = {key: value for key, value in json.loads(result).items() if isinstance(value, dict)}
        record = ({'inputs': params, **sections} if module == 'main'
                  else {'parameters': params, 'result': sections})
        target = calibration.describe(module, record)
        return (identity == profile['calculation_id'] or calibration.compatible(source, target['conditions'])) and bool(
            target['predicted'].keys() & profile['coefficients'].keys())

    db.create_function('calibration_target', 3, applicable, deterministic=True)
    # Filter on the indexed model before reading the small result sections used by describe().
    keys = ('values',) if module == 'main' else ('metrics', 'details')
    fields = ','.join(f"'{key}',json_extract(s.result,'$.{key}')" for key in keys)
    result = f'CASE WHEN json_valid(s.result) THEN json_object({fields}) END'
    clause = (f" WHERE {snapshot_model_sql(module, 's.')}=? "
              f"AND calibration_target(s.id,s.parameters,{result})")
    return clause, [source['model']]


def records(module, kind, query, limit, offset, profile_id=None):
    """Page searchable metadata without loading a complete result or recalculating a motor."""
    listing, extra_fields = _listing_query(module, kind)
    columns = ['name', 'model', 'calculation_name', 'author', 'id', 'calculation_id', 'created_at', *extra_fields]

    def normalized(value):
        return unicodedata.normalize('NFKC', value or '').casefold()

    terms = normalized(query).split()
    text = " || ' ' || ".join(f"coalesce({field},'')" for field in columns)
    clause = ' AND '.join(f'instr(record_search({text}), ?) > 0' for _ in terms)
    with connect() as db:
        db.create_function('record_search', 1, normalized, deterministic=True)
        db.execute('BEGIN')
        args = []
        if profile_id is not None:
            if kind != 'calculations':
                raise calibration.CalibrationError('仅选择目标计算时可筛选标定方案')
            target_filter, args = _target_filter(db, module, profile_id)
            listing += target_filter
        args += terms
        source = f' FROM ({listing})' + (' WHERE ' + clause if terms else '')
        total = db.execute('SELECT count(*)' + source, args).fetchone()[0]
        offset = min(offset, max(0, (total - 1) // limit * limit))
        rows = db.execute('SELECT *' + source + ' ORDER BY created_at DESC,id LIMIT ? OFFSET ?', [*args, limit, offset])
        items = [dict(row) for row in rows]
    for item in items:
        if kind == 'calculations':
            parts = []
            for key, unit in [('power_kw', 'kW'), ('frequency_hz', 'Hz')]:
                item[key] = _rating_number(item[key])
                if item[key] is not None:
                    parts.append(f'{item[key]:g} {unit}')
            item['summary'] = ' · '.join(parts)
        elif kind == 'profiles':
            item['summary'] = f"{item['sample_count']} 条来源试验"
        elif kind == 'tests':
            item['can_fit'] = bool(item['can_fit'])
            groups = (item.pop('group_names') or '').split(',')
            item.pop('metric_names')
            item['summary'] = ' · '.join([*filter(None, groups), f"{item['metric_count']} 项"])
        else:
            item['summary'] = f"{item['metric_count']} 项标定指标"
    return {'total': total, 'items': items, 'limit': limit, 'offset': offset}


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
        trials = [json.loads(row['document']) for row in selected]
        for trial in trials:
            if not any(row.get('delta') is not None for row in trial['rows']):
                raise calibration.CalibrationError(f"试验「{trial['sample']}」没有可标定的实测指标")
        coefficients = calibration.fit([trial['rows'] for trial in trials])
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
