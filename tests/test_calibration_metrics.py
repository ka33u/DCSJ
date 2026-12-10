import copy
import math
import sys

import pytest

from dcsj import calibration as cal


def main_snapshot(connection="Y"):
    return {"inputs": {"SizeX": "A", "Ufai": 220., "kW": 3., "f": 50., "p": 4, "Jiefa": connection},
            "values": {"ATA1": .862, "PF1": .82, "n": 1430, "IST1": 7.1,
                       "TST1": 2.44, "TM1": 2.91, "TM_curve": 3.05}}


def tx_snapshot():
    return {"parameters": {"TYP": "A", "P2": 3., "U1": 380., "P": 4, "HZ": 50.},
            "result": {"metrics": {"efficiency": .89, "power_factor": .84, "speed_rpm": 1440,
                                   "starting_current_ratio": 6.9}}}


def test_compare_uses_line_voltage_and_calculated_results_in_test_units():
    main = cal.describe("main", main_snapshot())
    assert main["conditions"]["line_voltage_v"] == pytest.approx(220 * math.sqrt(3))
    assert cal.describe("main", main_snapshot("D"))["conditions"]["line_voltage_v"] == 220
    assert main["predicted"]["maximum_torque_ratio"] == 2.91
    tx = cal.describe("tx", tx_snapshot())
    assert tx["conditions"]["line_voltage_v"] == 380
    assert tx["predicted"] == {"efficiency_pct": 89, "power_factor": .84, "speed_rpm": 1440,
                               "starting_current_ratio": 6.9}
    rows = cal.compare(main["predicted"], {"efficiency_pct": 85.2, "power_factor": .8}, main["conditions"])
    assert rows[0]["delta"] == pytest.approx(-1.)
    assert rows[0]["delta_unit"] == "百分点"
    assert rows[1]["delta"] == pytest.approx(-.02)


def test_mean_offset_per_available_metric_and_independent_validation():
    base = cal.describe("main", main_snapshot())
    target = main_snapshot()
    target["values"]["ATA1"] = .902
    prior = copy.deepcopy(target)
    independent = cal.describe("main", target)
    profile = cal.fit([cal.compare(base["predicted"], m, base["conditions"]) for m in
                       [{"efficiency_pct": 84.2, "speed_rpm": 1434}, {"efficiency_pct": 86.2}]])
    rows = cal.apply(profile, independent["predicted"], independent["conditions"])
    assert profile["efficiency_pct"]["count"] == 2 and profile["speed_rpm"]["count"] == 1
    assert rows[0]["corrected"] == pytest.approx(89.2)
    assert rows[1]["corrected"] == 1434
    actual = {"efficiency_pct": 89.4}
    after = cal.compare({r["key"]: r["corrected"] for r in rows}, actual, independent["conditions"])
    before = cal.compare(independent["predicted"], actual, independent["conditions"])
    assert after[0]["delta"] == pytest.approx(.2)
    assert before[0]["delta"] == pytest.approx(-.8)
    assert target == prior


@pytest.mark.parametrize("changes", [
    {"module": "tx"}, {"model": "B"}, {"connection": "△"}, {"connection": None}, {"line_voltage_v": 381},
    {"frequency_hz": 60}, {"poles": 2}, {"power_kw": 4}, {"power_kw": None},
])
def test_explicit_scope_rejects_different_or_unknown_rating(changes):
    source = cal.describe("main", main_snapshot())["conditions"]
    assert cal.compatible(source, source)
    assert not cal.compatible(source, {**source, **changes})


@pytest.mark.parametrize("measurements", [
    {}, {"speed_rpm": 1501}, {"power_factor": 85}, {"efficiency_pct": 100.01},
    {"speed_rpm": 0}, {"other": 12}, {"speed_rpm": float("nan")},
    {"power_factor": False}, {"efficiency_pct": "88"}, {"speed_rpm": 10**1000},
])
def test_measurement_validation(measurements):
    context = cal.describe("main", main_snapshot())
    with pytest.raises(cal.CalibrationError):
        cal.compare(context["predicted"], measurements, context["conditions"])


def test_invalid_corrected_values_are_not_clamped_or_exposed_as_predictions():
    c = cal.describe("main", main_snapshot())
    profile = {"efficiency_pct": {"offset": 19, "count": 3}, "speed_rpm": {"offset": 100, "count": 1},
               "maximum_torque_ratio": {"offset": 0, "count": 2}}
    rows = cal.apply(profile, {"efficiency_pct": 90, "speed_rpm": 1420}, c["conditions"])
    assert [(r["corrected"], r["status"]) for r in rows] == [
        (None, "out_of_range"), (None, "out_of_range"), (None, "missing_prediction")]


def test_legacy_snapshot_missing_conditions_can_be_read_but_not_transferred():
    record = main_snapshot()
    del record["inputs"]["p"]
    d = cal.describe("main", record)
    assert d["predicted"]["efficiency_pct"] == 86.2
    assert "speed_rpm" not in d["predicted"]
    assert not cal.compatible(d["conditions"], d["conditions"])
    with pytest.raises(cal.CalibrationError):
        cal.compare(d["predicted"], {"efficiency_pct": 85}, d["conditions"])


def test_finite_repeated_measurements_do_not_overflow_mean():
    c = cal.describe("main", main_snapshot())
    values = {"starting_current_ratio": sys.float_info.max}
    trials = [cal.compare(c["predicted"], values, c["conditions"])] * 3
    assert math.isfinite(cal.fit(trials)["starting_current_ratio"]["offset"])
