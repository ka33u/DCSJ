"""Run the variable-pole design and keep self-contained, immutable calculation records."""
from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from . import __version__, yd_engine, yd_parameters, yd_resources
from .storage import NotFoundError, audit, connect, dumps, now


def calculate(parameters, user, persist=True, base_model_id=None, base_package_id=None):
    inputs = yd_parameters.validate(parameters)
    if base_package_id and not base_model_id:
        raise yd_parameters.YDInputError('指定来源资源版本时需要提供来源型号')
    directory = yd_resources.engine_dir()
    source = {'kind': 'manual'}
    if base_model_id:
        model = yd_resources.model(base_model_id, base_package_id or directory.name)
        source = {'kind': 'yd_catalog', 'id': model['id'], 'name': model['name'],
                  'package_id': model['package_id'],
                  'base_input_sha256': _input_hash(model['parameters'])}
    result = yd_engine.calculate(inputs, directory)
    result.update(module='yd', application_version=__version__, package_id=directory.name,
                  input_sha256=_input_hash(inputs), source=source)
    record = {'id': str(uuid4()) if persist else None, 'name': inputs['name'], 'parameters': inputs,
              'result': result, 'author': user['username'], 'created_at': now()}
    if persist:
        with connect() as db:
            db.execute('INSERT INTO yd_calculations (id,name,parameters,result,author,created_at) VALUES (?,?,?,?,?,?)',
                       (record['id'], record['name'], dumps(inputs), dumps(result), record['author'], record['created_at']))
            audit(db, 'yd.calculation.saved', record['id'], {'actor': user['id']})
    return record


def _input_hash(inputs):
    data = json.dumps(inputs, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def history(q, limit, offset):
    pattern = q.strip()
    cond = ' WHERE instr(lower(name),lower(?))>0 OR instr(lower(author),lower(?))>0' if pattern else ''
    args = [pattern, pattern] if pattern else []
    with connect() as db:
        db.execute('BEGIN')
        total = db.execute('SELECT count(*) FROM yd_calculations' + cond, args).fetchone()[0]
        rows = db.execute('SELECT id,name,author,created_at FROM yd_calculations' + cond +
                          ' ORDER BY created_at DESC,id LIMIT ? OFFSET ?', [*args, limit, offset]).fetchall()
    return {'items': [dict(row) for row in rows], 'total': total, 'limit': limit, 'offset': offset}


def get(identity):
    with connect() as db:
        row = db.execute('SELECT * FROM yd_calculations WHERE id=?', (identity,)).fetchone()
    if row is None:
        raise NotFoundError('双速计算记录不存在')
    return {**dict(row), 'parameters': json.loads(row['parameters']), 'result': json.loads(row['result'])}
