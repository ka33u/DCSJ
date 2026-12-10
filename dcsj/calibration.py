"""Compare motor tests and transfer per-metric residuals between rated-point snapshots."""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import mean

from .semantics import electrical


class CalibrationError(ValueError):
    pass


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    unit: str
    main_key: str
    tx_key: str
    scale: float = 1

    def metadata(self):
        return {"key": self.key, "label": self.label, "unit": self.unit,
                "delta_unit": "百分点" if self.unit == "%" else self.unit}


_METRICS = (
    Metric("efficiency_pct", "效率", "%", "ATA1", "efficiency", 100),
    Metric("power_factor", "功率因数", "—", "PF1", "power_factor"),
    Metric("speed_rpm", "额定转速", "r/min", "n", "speed_rpm"),
    Metric("starting_current_ratio", "起动电流倍数", "倍", "IST1", "starting_current_ratio"),
    Metric("starting_torque_ratio", "起动转矩倍数", "倍", "TST1", "starting_torque_ratio"),
    Metric("maximum_torque_ratio", "最大转矩倍数", "倍", "TM1", "maximum_torque_ratio"),
)
_BY_KEY = {m.key: m for m in _METRICS}
_RATING_KEYS = ("power_kw", "poles", "frequency_hz", "line_voltage_v")


def _positive(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value > 0
    except OverflowError:
        return False


def _in_range(key, value, conditions):
    if not _positive(value):
        return False
    if key == "efficiency_pct":
        return value <= 100
    if key == "power_factor":
        return value <= 1
    if key == "speed_rpm":
        frequency, poles = conditions.get("frequency_hz"), conditions.get("poles")
        return _positive(frequency) and _positive(poles) and value <= 120 * frequency / poles
    return True


def describe(module, record):
    """Describe a calculations.get() or tx.calculation() snapshot in test units."""
    if module == "main":
        p = record["inputs"]
        model, power, poles, frequency = (p.get(k) for k in ("SizeX", "kW", "p", "f"))
        voltage = electrical(p)["line_voltage_v"]
        connection = {"y": "Y", "Y": "Y", "D": "△", "Δ": "△", "△": "△"}.get(p.get("Jiefa"))
        values = record.get("values", {})
    elif module == "tx":
        p = record["parameters"]
        model, power, poles, frequency, voltage = (p.get(k) for k in ("TYP", "P2", "P", "HZ", "U1"))
        connection = None  # TX stores line voltage and has no connection input.
        values = record["result"].get("metrics", {})
    else:
        raise CalibrationError("未知计算模块")
    conditions = dict(module=module, model=model.strip() if isinstance(model, str) else "",
                      power_kw=power, poles=poles, frequency_hz=frequency,
                      line_voltage_v=voltage, connection=connection)
    predicted = {}
    for metric in _METRICS:
        value = values.get(metric.main_key if module == "main" else metric.tx_key)
        if _positive(value) and _in_range(metric.key, value * metric.scale, conditions):
            predicted[metric.key] = value * metric.scale
    return {"conditions": conditions, "predicted": predicted,
            "metrics": [m.metadata() for m in _METRICS if m.key in predicted]}


def compatible(source_conditions, target_conditions):
    """Only transfer between versions of the same model at the same nominal rating."""
    if source_conditions.get("module") not in {"main", "tx"} or not source_conditions.get("model"):
        return False
    if source_conditions["module"] == "main" and source_conditions.get("connection") not in {"Y", "△"}:
        return False
    if any(source_conditions.get(k) != target_conditions.get(k) for k in ("module", "model", "connection")):
        return False
    # Tolerance is for roundoff in line-voltage conversion, not physical test deviations.
    return all(_positive(source_conditions.get(k)) and _positive(target_conditions.get(k))
               and math.isclose(source_conditions[k], target_conditions[k], rel_tol=1e-10)
               for k in _RATING_KEYS)


def compare(predicted, measurements, conditions):
    """Return signed residuals in display units. A partial test is valid."""
    if not isinstance(measurements, dict) or not measurements:
        raise CalibrationError("请至少录入一项实测值")
    if set(measurements) - _BY_KEY.keys():
        raise CalibrationError("包含不支持的试验指标")
    if not compatible(conditions, conditions):
        raise CalibrationError("计算快照缺少型号或额定条件，无法比对试验")
    rows = []
    for m in _METRICS:
        if m.key not in measurements:
            continue
        actual = measurements[m.key]
        if not _in_range(m.key, actual, conditions):
            raise CalibrationError(f"{m.label}实测值超出有效范围（{m.unit}）")
        if not _in_range(m.key, predicted.get(m.key), conditions):
            raise CalibrationError(f"计算快照缺少有效的{m.label}预测值")
        rows.append({**m.metadata(), "predicted": predicted[m.key], "measured": actual,
                     "delta": actual - predicted[m.key]})
    return rows


def fit(rows):
    """Arithmetic mean of measured-minus-predicted errors per recorded metric."""
    residuals = {}
    for trial in rows:
        for row in trial:
            residuals.setdefault(row["key"], []).append(row["delta"])
    if not residuals:
        raise CalibrationError("所选试验没有可标定的实测指标")
    return {key: {"offset": mean(deltas), "count": len(deltas)}
            for key, deltas in residuals.items()}


def apply(profile, predicted, conditions):
    """Return an overlay. Missing predictions and nonphysical results have no estimate."""
    rows = []
    for m in _METRICS:
        if m.key not in profile:
            continue
        offset = profile[m.key]["offset"]
        base = predicted.get(m.key)
        if not _in_range(m.key, base, conditions):
            corrected, status = None, "missing_prediction"
        else:
            corrected = base + offset
            status = "ok"
            if not _in_range(m.key, corrected, conditions):
                corrected, status = None, "out_of_range"
        rows.append({**m.metadata(), "predicted": base, "offset": offset,
                     "count": profile[m.key]["count"], "corrected": corrected, "status": status})
    return rows
