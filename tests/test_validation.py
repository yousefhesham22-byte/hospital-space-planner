"""Every validation rule: input errors, assumption errors, warnings, feasibility + suggestions."""
from __future__ import annotations

import pytest

from core.models import Settings
from core.pipeline import example_inputs, is_feasible, prepare_standards, run_project
from tests.conftest import modified_base
from core.validation import result_warnings, to_inputs, validate_assumptions, validate_inputs

GOOD = example_inputs()


def codes(rep, level="error"):
    return {m.code for m in rep.messages if m.level == level}


@pytest.mark.parametrize("field", list(GOOD))
def test_missing_value(std, field):
    raw = {**GOOD, field: None}
    rep = validate_inputs(raw, std)
    assert "missing" in codes(rep)
    raw = {**GOOD, field: "   "}
    assert "missing" in codes(validate_inputs(raw, std))


@pytest.mark.parametrize("field", list(GOOD))
def test_non_numeric(std, field):
    rep = validate_inputs({**GOOD, field: "abc"}, std)
    assert "non_numeric" in codes(rep)


@pytest.mark.parametrize("field", list(GOOD))
@pytest.mark.parametrize("bad", [0, -5])
def test_zero_or_negative(std, field, bad):
    assert "not_positive" in codes(validate_inputs({**GOOD, field: bad}, std))


@pytest.mark.parametrize("cov,ok", [(0.5, False), (1, True), (100, True), (100.5, False), (140, False)])
def test_coverage_range(std, cov, ok):
    rep = validate_inputs({**GOOD, "coverage_pct": cov}, std)
    assert ("coverage_range" not in codes(rep)) == ok


def test_height_below_one_ground_floor(std):
    g = std.f("planning_assumptions.floor_to_floor_ground")
    assert "height_below_ground" in codes(validate_inputs({**GOOD, "height_limit_m": g - 0.01}, std))
    assert "height_below_ground" not in codes(validate_inputs({**GOOD, "height_limit_m": g}, std))


@pytest.mark.parametrize("p,ok", [(9, False), (10, True), (3000, True), (3001, False)])
def test_patient_range(std, p, ok):
    rep = validate_inputs({**GOOD, "patients": p}, std)
    assert ("patients_range" not in codes(rep)) == ok


def test_numeric_strings_accepted(std):
    rep = validate_inputs({"land_area_m2": "20,000", "coverage_pct": "40", "height_limit_m": "30", "patients": "150"}, std)
    assert not rep.errors
    assert to_inputs({"land_area_m2": "20,000", "coverage_pct": "40", "height_limit_m": "30",
                      "patients": "150"}).land_area_m2 == 20000


def test_valid_example_has_no_errors(example):
    assert not example.validation.errors
    assert example.status in ("Feasible", "Feasible with warnings")


def test_invalid_inputs_block_calculation():
    res, rep = run_project({**GOOD, "patients": None})
    assert res is None and rep.errors


def test_bed_mix_must_sum_to_one():
    res, rep = run_project(GOOD, base=modified_base({"planning_assumptions.bed_mix.icu": 0.3}))
    assert res is None and "bed_mix_sum" in codes(rep)


def test_assumption_checks(std):
    used = prepare_standards(Settings(), modified_base({"planning_assumptions.building_grossing_factor": 0.9}))
    assert "building_grossing_factor_low" in codes(validate_assumptions(used))


# --- warnings --------------------------------------------------------------
def test_warning_tall(example, std):
    r = example.model_copy(deep=True)
    r.massing.floors_above = 13
    assert "tall" in codes(result_warnings(r, std), "warning")


def test_warning_gfa_per_bed_outside_benchmark():
    res, _ = run_project(GOOD, base=modified_base({"planning_assumptions.gfa_per_bed_benchmark_range": [10, 20]}))
    assert "gfa_per_bed" in codes(res.validation, "warning")


def test_warning_no_room_for_surface_parking():
    res, _ = run_project({"land_area_m2": 9000, "coverage_pct": 70, "height_limit_m": 40, "patients": 150},
                         with_suggestions=False)
    assert res.parking.basement_spaces > 0
    assert "no_surface_room" in codes(res.validation, "warning")


def test_warning_small_icu():
    res, _ = run_project({**GOOD, "patients": 15}, with_suggestions=False)
    assert res.beds.icu < 4
    assert "small_icu" in codes(res.validation, "warning")


def test_no_edit_warnings_any_more(example):
    """Values come from the config files only: there is no 'edited' warning."""
    assert not {"edited_assumptions", "code_edited"} & codes(example.validation, "warning")


def test_basement_choice_is_sanitised():
    """Only back-of-house departments may go to the basement; patient departments are ignored."""
    res, _ = run_project(GOOD, Settings(basement_departments=["emergency", "icu", "kitchen"]), with_suggestions=False)
    assert res.settings.basement_departments == ["kitchen"]
    assert res.dept_floors("kitchen") and all(f < 0 for f in res.dept_floors("kitchen"))
    assert all(f >= 0 for f in res.dept_floors("emergency"))

# --- feasibility -----------------------------------------------------------
INFEASIBLE = {"land_area_m2": 6000, "coverage_pct": 40, "height_limit_m": 20, "patients": 300}


@pytest.fixture(scope="module")
def infeasible():
    res, rep = run_project(INFEASIBLE)
    return res, rep


def test_infeasible_site_reports_gap(infeasible):
    res, rep = infeasible
    assert res.status == "Not feasible"
    errs = codes(rep)
    assert "gfa_exceeds" in errs or "ground_not_fit" in errs
    msg = next(m for m in rep.errors if m.code == "gfa_exceeds")
    assert "gap" in msg.message or "floors" in msg.message


def test_infeasible_suggestions_are_correct(infeasible, std):
    res, rep = infeasible
    sug = {m.code: m for m in rep.suggestions}
    assert {"min_land", "min_height", "max_patients", "basement"} <= set(sug)
    st = Settings()
    # suggested minimum land really works, 10 % less does not
    land = float(sug["min_land"].message.split("≈")[1].split("m²")[0].replace(",", ""))
    assert is_feasible(to_inputs({**INFEASIBLE, "land_area_m2": land}), st, std)
    assert not is_feasible(to_inputs({**INFEASIBLE, "land_area_m2": land * 0.8}), st, std)
    # maximum patients is the largest feasible number
    p = int(sug["max_patients"].message.split("about")[1].split("patients")[0])
    assert is_feasible(to_inputs({**INFEASIBLE, "patients": p}), st, std)
    assert not is_feasible(to_inputs({**INFEASIBLE, "patients": p + 1}), st, std)


def test_ground_floor_does_not_fit():
    res, rep = run_project({"land_area_m2": 3000, "coverage_pct": 30, "height_limit_m": 60, "patients": 200})
    assert "ground_not_fit" in codes(rep)
    assert any(m.code == "min_land" for m in rep.suggestions)
