"""Record motor tests and transfer comparable residuals between rated-point snapshots."""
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
    main_key: str | None = None
    tx_key: str | None = None
    scale: float = 1
    group: str = "performance"
    allow_zero: bool = False
    maximum: float | None = None

    def metadata(self, comparable):
        result = {"key": self.key, "label": self.label, "unit": self.unit, "group": self.group,
                  "calibratable": comparable, "allow_zero": self.allow_zero,
                  "delta_unit": "百分点" if self.unit == "%" else self.unit}
        if self.maximum is not None:
            result["max"] = self.maximum
        return result


_METRICS = (
    Metric("efficiency_pct", "效率", "%", "ATA1", "efficiency", 100, maximum=100),
    Metric("power_factor", "功率因数", "—", "PF1", "power_factor", maximum=1),
    Metric("speed_rpm", "额定转速", "r/min", "n", "speed_rpm"),
    Metric("starting_current_ratio", "起动电流倍数", "倍", "IST1", "starting_current_ratio"),
    Metric("starting_torque_ratio", "起动转矩倍数", "倍", "TST1", "starting_torque_ratio"),
    Metric("maximum_torque_ratio", "最大转矩倍数", "倍", "TM1", "maximum_torque_ratio"),
    Metric("no_load_line_voltage_v", "空载线电压", "V", group="no_load"),
    Metric("no_load_frequency_hz", "空载频率", "Hz", group="no_load"),
    Metric("no_load_current_l1_a", "空载线电流 L1", "A", group="no_load", allow_zero=True),
    Metric("no_load_current_l2_a", "空载线电流 L2", "A", group="no_load", allow_zero=True),
    Metric("no_load_current_l3_a", "空载线电流 L3", "A", group="no_load", allow_zero=True),
    Metric("no_load_current_a", "空载平均线电流", "A", "I0", group="no_load"),
    Metric("no_load_power_w", "空载三相输入功率", "W", "P0", group="no_load", allow_zero=True),
    Metric("no_load_power_factor", "空载功率因数", "—", "no_load_power_factor", group="no_load",
           allow_zero=True, maximum=1),
    Metric("no_load_speed_rpm", "空载转速", "r/min", group="no_load"),
    Metric("no_load_stator_copper_loss_w", "空载定子铜耗", "W", group="no_load", allow_zero=True),
    Metric("stator_copper_loss_w", "定子铜耗", "W", "Pcu", "stator_copper_loss_w", group="loss", allow_zero=True),
    Metric("rotor_conductor_loss_w", "转子导体损耗", "W", "Pal", "rotor_copper_loss_w", group="loss", allow_zero=True),
    Metric("iron_loss_w", "铁耗", "W", "Pfe", "iron_loss_w", group="loss", allow_zero=True),
    Metric("mechanical_loss_w", "机械损耗", "W", "Pfw1", "mechanical_loss_w", group="loss", allow_zero=True),
    Metric("stray_loss_w", "杂散损耗", "W", "Ps1", "stray_loss_w", group="loss", allow_zero=True),
    Metric("total_loss_w", "总损耗", "W", "total_loss_w", "total_loss_w", group="loss", allow_zero=True),
)
_BY_KEY = {m.key: m for m in _METRICS}
METRIC_COUNT = len(_METRICS)
_RATING_KEYS = ("power_kw", "poles", "frequency_hz", "line_voltage_v")
_NO_LOAD_SUPPLY_MATCH = {
    "no_load_line_voltage_v": {"condition": "line_voltage_v", "abs_tolerance": 0.05},
    "no_load_frequency_hz": {"condition": "frequency_hz", "abs_tolerance": 0.05},
}
_PHASE_CURRENTS = ("no_load_current_l1_a", "no_load_current_l2_a", "no_load_current_l3_a")


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _positive(value):
    return _finite(value) and value > 0


def _in_range(key, value, conditions):
    metric = _BY_KEY[key]
    if not _finite(value) or value < 0 or (value == 0 and not metric.allow_zero):
        return False
    if metric.maximum is not None:
        return value <= metric.maximum
    if key == "speed_rpm":
        frequency, poles = conditions.get("frequency_hz"), conditions.get("poles")
        return _positive(frequency) and _positive(poles) and value <= 120 * frequency / poles
    return True


def _main_measurements(values, voltage):
    values = dict(values)
    # The design sum uses rated loss components. P0 already contains losses at no load.
    components = [values.get(key) for key in ("Pcu", "Pal", "Pfe", "Pfw1", "Ps1")]
    if all(_finite(watts) and watts >= 0 for watts in components):
        values["total_loss_w"] = sum(components)
    # I0 is a line current and P0 is the total three-phase active input power.
    power, current = values.get("P0"), values.get("I0")
    if _finite(power) and power >= 0 and _positive(voltage) and _positive(current):
        apparent = math.sqrt(3) * voltage * current
        if _positive(apparent):
            values["no_load_power_factor"] = power / apparent
    return values


def describe(module, record):
    """Describe a calculations.get() or tx.calculation() snapshot in test units."""
    if module == "main":
        p = record["inputs"]
        model, power, poles, frequency = (p.get(k) for k in ("SizeX", "kW", "p", "f"))
        voltage = electrical(p)["line_voltage_v"]
        connection = {"y": "Y", "Y": "Y", "D": "△", "Δ": "△", "△": "△"}.get(p.get("Jiefa"))
        values = _main_measurements(record.get("values", {}), voltage)
        losses = values
    elif module == "tx":
        p = record["parameters"]
        model, power, poles, frequency, voltage = (p.get(k) for k in ("TYP", "P2", "P", "HZ", "U1"))
        connection = None  # TX stores line voltage and has no connection input.
        values = record["result"].get("metrics", {})
        losses = record["result"].get("details") or {}
    else:
        raise CalibrationError("未知计算模块")
    conditions = dict(module=module, model=model.strip() if isinstance(model, str) else "",
                      power_kw=power, poles=poles, frequency_hz=frequency,
                      line_voltage_v=voltage, connection=connection)
    complete_rating = compatible(conditions, conditions)
    predicted = {}
    for metric in _METRICS:
        if not complete_rating and metric.group != "performance":
            continue
        source = losses if metric.group == "loss" else values
        value = source.get(metric.main_key if module == "main" else metric.tx_key)
        if _finite(value):
            scaled = value * metric.scale
            if _in_range(metric.key, scaled, conditions):
                predicted[metric.key] = scaled
    return {"conditions": conditions, "predicted": predicted,
            "no_load_supply_match": _NO_LOAD_SUPPLY_MATCH,
            "metrics": [m.metadata(m.key in predicted) for m in _METRICS
                        if m.group != "performance" or (complete_rating and m.key in predicted)]}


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
    complete_rating = compatible(conditions, conditions)
    if not complete_rating and any(_BY_KEY[key].group == "performance" for key in measurements):
        raise CalibrationError("计算快照缺少型号或额定条件，无法比对试验")
    supply_matches = complete_rating and all(
        _finite(measurements[key]) and
        abs(measurements[key] - conditions[rule["condition"]]) <= rule["abs_tolerance"] + 1e-10
        for key, rule in _NO_LOAD_SUPPLY_MATCH.items() if key in measurements)
    derived_average = False
    if "no_load_current_a" not in measurements and all(
            _in_range(key, measurements.get(key), conditions) for key in _PHASE_CURRENTS):
        average = mean(measurements[key] for key in _PHASE_CURRENTS)
        if average > 0:
            measurements = {**measurements, "no_load_current_a": average}
            derived_average = True
    rows = []
    for m in _METRICS:
        if m.key not in measurements:
            continue
        actual = measurements[m.key]
        if not _in_range(m.key, actual, conditions):
            raise CalibrationError(f"{m.label}实测值超出有效范围（{m.unit}）")
        base = predicted.get(m.key)
        has_prediction = _in_range(m.key, base, conditions)
        if m.group == "performance" and not has_prediction:
            raise CalibrationError(f"计算快照缺少有效的{m.label}预测值")
        if m.main_key is None and m.tx_key is None:
            status = "record_only"
        elif not complete_rating:
            status = "no_prediction"
        elif m.group == "no_load" and not supply_matches:
            status = "off_rating"
        elif not has_prediction:
            status = "no_prediction"
        else:
            status = "comparable"
        if status != "comparable":
            base = None
        rows.append({**m.metadata(base is not None), "comparison_status": status,
                     "measurement_source": "phase_average" if derived_average and m.key == "no_load_current_a" else "entered",
                     "predicted": base, "measured": actual, "delta": actual - base if base is not None else None})
    return rows


def fit(rows):
    """Arithmetic mean of measured-minus-predicted errors per recorded metric."""
    residuals = {}
    for trial in rows:
        for row in trial:
            if _finite(row.get("delta")):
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
        has_prediction = _in_range(m.key, base, conditions)
        if not has_prediction:
            corrected, status = None, "missing_prediction"
        else:
            corrected = base + offset
            status = "ok"
            if not _in_range(m.key, corrected, conditions):
                corrected, status = None, "out_of_range"
        rows.append({**m.metadata(has_prediction), "predicted": base, "offset": offset,
                     "count": profile[m.key]["count"], "corrected": corrected, "status": status})
    return rows
