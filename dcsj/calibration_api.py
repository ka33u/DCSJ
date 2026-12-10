"""Versioned API for bench measurements and design calibration."""
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from . import calibration_store

router = APIRouter(prefix='/api/v1/calibration/{module}/calculations/{identity}', tags=['试验与标定'])
Module = Literal['main', 'tx']
Identity = Annotated[str, Field(min_length=1, max_length=100)]
Measurement = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class TrialInput(Input):
    sample: str = Field(min_length=1, max_length=120, description='样机编号')
    tested_on: date
    rated_conditions_confirmed: StrictBool = Field(description='确认试验电源与所填指标的工况匹配本次计算')
    measured: dict[str, Measurement] = Field(min_length=1, max_length=6, description='实测值，键和单位见本次计算的 metrics')
    conditions: str = Field(default='', max_length=500)
    notes: str = Field(default='', max_length=1000)

    @field_validator('rated_conditions_confirmed')
    @classmethod
    def confirm_rating(cls, value):
        if not value:
            raise ValueError('请先核对并确认试验工况')
        return value


class ProfileInput(Input):
    name: str = Field(min_length=1, max_length=120)
    test_ids: list[Identity] = Field(min_length=1, max_length=100)

    @field_validator('test_ids')
    @classmethod
    def distinct_tests(cls, values):
        if len(set(values)) != len(values):
            raise ValueError('同一试验不可重复参与标定')
        return values


class ApplicationInput(Input):
    profile_id: Identity


@router.get('')
def workspace(module: Module, identity: str):
    return calibration_store.workspace(module, identity)


@router.post('/tests', status_code=201)
def add_test(module: Module, identity: str, body: TrialInput, request: Request):
    return calibration_store.add_test(module, identity, body.model_dump(mode='json'), request.state.user)


@router.post('/profiles', status_code=201)
def add_profile(module: Module, identity: str, body: ProfileInput, request: Request):
    return calibration_store.add_profile(module, identity, body.name, body.test_ids, request.state.user)


@router.post('/applications', status_code=201)
def apply_profile(module: Module, identity: str, body: ApplicationInput, request: Request):
    return calibration_store.apply_profile(module, identity, body.profile_id, request.state.user)
