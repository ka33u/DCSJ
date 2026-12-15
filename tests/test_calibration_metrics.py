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


def test_main_no_load_uses_line_quantities_and_total_requires_all_rated_losses():
    record = main_snapshot()
    record["values"].update(I0=2, P0=132, Pcu=130, Pal=80, Pfe=90, Pfw1=20, Ps1=0)
    d = cal.describe("main", record)
    predicted = d["predicted"]
    assert predicted["no_load_power_factor"] == pytest.approx(132 / (3 * 220 * 2))
    assert predicted["no_load_current_a"] == 2
    assert predicted["no_load_power_w"] == 132
    assert predicted["total_loss_w"] == 320
    assert predicted["stray_loss_w"] == 0
    assert "no_load_line_voltage_v" not in predicted
    assert "no_load_frequency_hz" not in predicted
    assert "no_load_stator_copper_loss_w" not in predicted
    assert d["no_load_supply_match"]["no_load_frequency_hz"]["abs_tolerance"] == .05
    del record["values"]["Pcu"]
    record["values"]["P0"] = 1e5
    incomplete = cal.describe("main", record)["predicted"]
    assert "total_loss_w" not in incomplete and "no_load_power_factor" not in incomplete
    assert incomplete["no_load_power_w"] == 1e5
    record["values"]["P0"] = 132
    record["inputs"]["Jiefa"] = "D"
    assert cal.describe("main", record)["predicted"]["no_load_power_factor"] == pytest.approx(132 / (math.sqrt(3) * 220 * 2))


def test_tx_loss_components_use_snapshot_details_and_no_load_values_can_be_recorded_without_baselines():
    record = tx_snapshot()
    record["result"]["details"] = {
        "current_a": 29, "magnetizing_current_a": 8.2, "iron_loss_w": 100,
        "stator_copper_loss_w": 220, "rotor_copper_loss_w": 70, "mechanical_loss_w": 25,
        "stray_loss_w": 10, "total_loss_w": 425.5,
    }
    d = cal.describe("tx", record)
    predicted = d["predicted"]
    assert not any(key.startswith("no_load_") for key in predicted)
    assert predicted["rotor_conductor_loss_w"] == 70 and predicted["total_loss_w"] == 425.5
    measured = {"no_load_current_a": 8.5, "no_load_speed_rpm": 1498, "no_load_stator_copper_loss_w": 30,
                "iron_loss_w": 105, "stray_loss_w": 0}
    rows = {r["key"]: r for r in cal.compare(predicted, measured, d["conditions"])}
    assert rows["no_load_current_a"]["comparison_status"] == "no_prediction"
    assert rows["no_load_speed_rpm"]["comparison_status"] == "record_only"
    assert rows["no_load_current_a"]["measured"] == 8.5 and rows["no_load_current_a"]["predicted"] is None
    assert rows["no_load_stator_copper_loss_w"]["delta"] is None
    profile = cal.fit([list(rows.values())])
    assert set(profile) == {"iron_loss_w", "stray_loss_w"}
    overlay = {r["key"]: r for r in cal.apply(profile, predicted, d["conditions"])}
    assert overlay["iron_loss_w"]["corrected"] == 105 and overlay["stray_loss_w"]["corrected"] == 0
    with pytest.raises(cal.CalibrationError, match="没有可标定"):
        cal.fit([[rows["no_load_current_a"]]])


@pytest.mark.parametrize("supply,expected", [
    ({}, True), ({"no_load_frequency_hz": 50.05}, True), ({"no_load_line_voltage_v": 220.05}, True),
    ({"no_load_frequency_hz": 49.94}, False), ({"no_load_line_voltage_v": 216}, False),
    ({"no_load_frequency_hz": 60, "no_load_speed_rpm": 1790}, False),
])
def test_real_no_load_supply_only_controls_no_load_residuals(supply, expected):
    record = main_snapshot("D")
    record["values"].update(I0=2.5, P0=100, Pfe=30)
    d = cal.describe("main", record)
    measurements = {"no_load_power_w": 102, "iron_loss_w": 29, "efficiency_pct": 87, **supply}
    rows = {r["key"]: r for r in cal.compare(d["predicted"], measurements, d["conditions"])}
    power = rows["no_load_power_w"]
    assert power["comparison_status"] == ("comparable" if expected else "off_rating")
    assert power["predicted"] == (100 if expected else None)
    assert power["delta"] == (2 if expected else None)
    assert rows["iron_loss_w"]["delta"] == -1
    assert rows["efficiency_pct"]["delta"] == pytest.approx(.8)


def test_line_currents_preserve_instrument_readings_and_explicit_average_precedence():
    record = main_snapshot()
    record["values"].update(I0=2)
    d = cal.describe("main", record)
    phases = {"no_load_current_l1_a": 2, "no_load_current_l2_a": 2.1, "no_load_current_l3_a": 2.5}

    def compare(values):
        return {r["key"]: r for r in cal.compare(d["predicted"], values, d["conditions"])}

    rows = compare(phases)
    assert "no_load_current_a" not in phases
    assert rows["no_load_current_a"]["measurement_source"] == "phase_average"
    assert rows["no_load_current_a"]["measured"] == pytest.approx(2.2)
    assert rows["no_load_current_a"]["delta"] == pytest.approx(.2)
    assert all(rows[k]["delta"] is None and rows[k]["measured"] == v for k, v in phases.items())
    manual = compare({**phases, "no_load_current_a": 2.45})["no_load_current_a"]
    assert manual["measurement_source"] == "entered" and manual["measured"] == 2.45
    assert "no_load_current_a" not in compare({"no_load_current_l1_a": 2, "no_load_current_l3_a": 2.5})
    assert "no_load_current_a" not in compare(dict.fromkeys(phases, 0))
    off = compare({**phases, "no_load_frequency_hz": 60})
    assert off["no_load_current_a"]["measurement_source"] == "phase_average"
    assert off["no_load_current_a"]["delta"] is None


@pytest.mark.parametrize("bad", [
    {"no_load_power_factor": 1.01}, {"stator_copper_loss_w": -1}, {"no_load_line_voltage_v": 0},
    {"no_load_frequency_hz": 0}, {"no_load_power_w": float("inf")}, {"no_load_current_l1_a": -1},
])
def test_loss_and_operating_condition_ranges(bad):
    d = cal.describe("main", main_snapshot())
    with pytest.raises(cal.CalibrationError, match="实测值超出有效范围"):
        cal.compare(d["predicted"], bad, d["conditions"])


def test_incomplete_legacy_rating_still_accepts_new_groups_as_observations_only():
    record = main_snapshot()
    record["values"].update(I0=2, Pfe=30)
    del record["inputs"]["Ufai"]
    d = cal.describe("main", record)
    assert d["predicted"]["power_factor"] == .82
    assert all(metric["group"] != "performance" and not metric["calibratable"] for metric in d["metrics"])
    assert "no_load_current_a" not in d["predicted"] and "iron_loss_w" not in d["predicted"]
    measured = {"no_load_line_voltage_v": 380, "no_load_current_a": 3.5, "iron_loss_w": 31}
    rows = cal.compare(d["predicted"], measured, d["conditions"])
    assert all(row["predicted"] is None and row["delta"] is None for row in rows)
    assert {row["key"]: row["measured"] for row in rows} == measured
    with pytest.raises(cal.CalibrationError, match="额定条件"):
        cal.compare(d["predicted"], {**measured, "power_factor": .8}, d["conditions"])
