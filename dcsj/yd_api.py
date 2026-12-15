"""HTTP interface and print view for variable-pole induction motors."""
from html import escape
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from . import yd_engine, yd_parameters, yd_resources, yd_runs
from .storage import ROOT

router = APIRouter(tags=['YD 双速电机'])
Search = Annotated[str, Query(max_length=120)]
PageSize = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


class Parameters(BaseModel):
    model_config = ConfigDict(extra='forbid')
    parameters: dict = Field(description='共用 AA、BB，每个绕组一组 CC，各速度档使用独立 DD。')


class Calculation(Parameters):
    persist: bool = True
    base_model_id: str | None = Field(default=None, max_length=160)
    base_package_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


class InputFile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=64000)


@router.get('/yd', include_in_schema=False)
def page():
    return FileResponse(ROOT / 'frontend/yd.html')


@router.get('/yd.js', include_in_schema=False)
def script():
    return FileResponse(ROOT / 'frontend/yd.js', media_type='application/javascript')


@router.get('/yd.css', include_in_schema=False)
def styles():
    return FileResponse(ROOT / 'frontend/yd.css', media_type='text/css')


@router.get('/api/v1/yd/status')
def status():
    info = yd_resources.status()
    engine_available = info['available'] and bool(yd_engine.emulator_path())
    if info['available'] and not engine_available:
        info = {**info, 'message': '已载入双速型号资源，计算服务需要 DOSBox。'}
    return {**info, 'engine_available': engine_available, 'model_count': info.get('model_versions', 0)}


@router.get('/api/v1/yd/schema')
def schema():
    return yd_parameters.schema()


@router.get('/api/v1/yd/models')
def models(q: Search = '', limit: PageSize = 60, offset: Offset = 0):
    return yd_resources.models(q, limit, offset)


@router.get('/api/v1/yd/models/{identity}')
def model(identity: str):
    return yd_resources.model(identity)


@router.get('/api/v1/yd/example')
def example():
    return yd_resources.example()


@router.post('/api/v1/yd/validate')
def validate(body: Parameters):
    return {'valid': True, 'parameters': yd_parameters.validate(body.parameters)}


@router.post('/api/v1/yd/import-input')
def import_input(body: InputFile):
    inputs = yd_parameters.parse_input(body.text, body.name)
    return {'name': inputs['name'], 'parameters': inputs}


@router.post('/api/v1/yd/export-input', response_class=PlainTextResponse)
def export_input(body: Parameters):
    return PlainTextResponse(yd_parameters.encode_input(body.parameters),
                             headers={'Content-Disposition': 'attachment; filename="YD.IN"'})


@router.post('/api/v1/yd/calculate')
def calculate(body: Calculation, request: Request):
    return yd_runs.calculate(body.parameters, request.state.user, body.persist, body.base_model_id, body.base_package_id)


@router.get('/api/v1/yd/calculations')
def history(q: Search = '', limit: PageSize = 60, offset: Offset = 0):
    return yd_runs.history(q, limit, offset)


@router.get('/api/v1/yd/calculations/{identity}')
def calculation(identity: str):
    return yd_runs.get(identity)


def _speed_table(speeds):
    headers = ('工况', '极数', '功率 / kW', '相电压 / V', '转速 / r/min', '效率 / %', '功率因数', '最大转矩倍数')
    rows = []
    for speed in speeds:
        metrics = speed.get('metrics', {})
        efficiency = metrics.get('efficiency')
        values = [speed.get('label'), speed.get('poles'), speed.get('power_kw'), speed.get('phase_voltage_v'),
                  metrics.get('speed_rpm'), efficiency * 100 if efficiency is not None else None,
                  metrics.get('power_factor'), metrics.get('maximum_torque_ratio')]
        cells = [escape(format(v, '.6g') if isinstance(v, (int, float)) else str(v or '—')) for v in values]
        rows.append('<tr>' + ''.join('<td>' + v + '</td>' for v in cells) + '</tr>')
    return ('<table><thead><tr>' + ''.join('<th>' + h + '</th>' for h in headers) + '</tr></thead><tbody>' +
            ''.join(rows) + '</tbody></table>')


@router.get('/yd/reports/{identity}', response_class=HTMLResponse, include_in_schema=False)
def report(identity: str):
    record = yd_runs.get(identity)
    name, author, stamp = (escape(record[key]) for key in ('name', 'author', 'created_at'))
    result = record['result']
    text = escape(result['report_text'])
    variants = result.get('variants')
    if variants:
        summary = ''.join(f'<h3>铁心长 {v["length_mm"]:g} mm · 每槽导体数 {v["conductors_per_slot"]:g}</h3>' +
                          _speed_table(v['speeds']) for v in variants)
    else:
        summary = _speed_table(result['speeds'])
    return HTMLResponse(f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{name} · 双速计算单</title>
<style>@page {{size:A4 portrait;margin:15mm}}*{{box-sizing:border-box}}
body{{max-width:190mm;margin:1rem auto;padding:0 8px;color:#17272c;font-family:system-ui,sans-serif}}
h1{{font-size:18px}} p,h3{{font-size:12px}} table{{border-collapse:collapse;margin:12px 0;font-size:12px}}
th,td{{border:1px solid #bbc7c9;padding:4px;text-align:right}}tr{{break-inside:avoid}}
pre{{overflow-x:auto;font:12px/1.4 "Courier New",monospace}}
@media print{{body{{margin:0;padding:0;max-width:none}}button{{display:none}}pre{{font-size:9.5pt;overflow:visible}}}}
</style><h1>{name} · 双速电机计算单</h1><p>{author} · {stamp}</p>
<button onclick="window.print()">打印计算单</button>{summary}<pre>{text}</pre></html>''')
