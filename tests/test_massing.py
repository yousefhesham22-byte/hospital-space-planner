"""Massing, GFA, height limit, lifts, stairs and parking."""
from __future__ import annotations

import math

import pytest

from core.massing import (bed_lifts_required, building_height, lift_requirements, max_floors, parking,
                          plate_dimensions, stair_count)
from core.pipeline import run_project

A = "planning_assumptions."
C = "egyptian_code."


def test_max_floors_ignores_float_noise(std):
    # (30 − 4.8) / 4.2 = 6 exactly; float noise must not drop a floor
    assert max_floors(30.0, std) == 7
    assert max_floors(4.8, std) == 1
    assert max_floors(4.79, std) == 0
    assert max_floors(9.0, std) == 2


def test_gfa_is_sum_of_parts(case_result, std):
    r = case_result
    parts = r.gfa_parts
    assert r.massing.gfa == pytest.approx(sum(parts.values()))
    dept_sum = sum(d.gross_area for d in r.departments if d.key != "mep_plant")
    assert parts["departments_gross"] == pytest.approx(dept_sum)
    bgf = std.f(A + "building_grossing_factor")
    assert parts["building_circulation"] == pytest.approx(
        (bgf - 1) * (parts["departments_gross"] + parts["mep_plant"] + parts["cores"]))
    # MEP plant (with its circulation) is the configured share of GFA
    assert parts["mep_plant"] * bgf / r.massing.gfa == pytest.approx(std.f(A + "mep_plant_share_of_gfa"), rel=0.02)


def test_floors_never_exceed_height_limit_when_feasible(case_result):
    r = case_result
    if r.status != "Not feasible":
        assert r.massing.floors_above <= r.massing.max_floors
        assert r.massing.height <= r.inputs.height_limit_m + 1e-9
        assert r.massing.footprint <= r.massing.max_footprint + 1e-6
        assert r.massing.coverage_used_pct <= r.inputs.coverage_pct + 1e-6


def test_built_area_covers_gfa(case_result):
    m = case_result.massing
    assert m.built_area_total + 1e-6 >= m.gfa
    for f in case_result.floors:
        assert f.free_area >= -1e-6


def test_height_formula(std, example):
    assert example.massing.height == pytest.approx(building_height(example.massing.floors_above, std))
    assert building_height(4, std) == pytest.approx(4.8 + 3 * 4.2)


def test_plate_respects_daylight_depth(std):
    for fp in (500, 3000, 8000, 40000):
        p = plate_dimensions(fp, std, 20000)
        assert p.depth <= std.f(A + "max_building_depth_wards") + 1e-9
        assert p.wings * p.length * p.depth == pytest.approx(fp)


def test_plate_wings_fit_square_site(std):
    p = plate_dimensions(5500, std, 20000)
    assert p.fits_site and p.length <= math.sqrt(20000) and p.bounding_depth <= math.sqrt(20000)


@pytest.mark.parametrize("length,expected", [(0, 2), (20, 2), (35, 2), (35.01, 3), (70, 3), (70.5, 4), (102, 4),
                                             (140, 5)])
def test_escape_stair_count(std, length, expected):
    n = stair_count(length, std)
    assert n == expected
    assert length / (n - 1) <= std.f(C + "stairs.max_distance_between_escape_stairs") + 1e-9


@pytest.mark.parametrize("beds,expected,study", [(200, 2, False), (201, 3, False), (350, 3, False), (351, 4, True)])
def test_bed_lift_rules(std, beds, expected, study):
    n, traffic, _ = bed_lifts_required(beds, beds, False, std)
    assert n == expected
    assert traffic is study


def test_bed_lift_extra_for_upper_floor_or(std):
    n, _, _ = bed_lifts_required(200, 200, True, std)
    assert n == 3


def test_bed_lift_traffic_default_scales(std):
    n, traffic, _ = bed_lifts_required(1000, 1000, False, std)
    assert traffic and n == 10


def test_lift_minimums(std):
    l = lift_requirements(177, 177, True, 4, std)
    assert l.total >= std.i(C + "lifts.lifts_over_2_storeys_min")
    assert l.types >= std.i(C + "lifts.min_lift_types")
    assert l.firefighter == 1 and l.service == 1
    assert lift_requirements(177, 0, False, 1, std).total == 0


def test_parking_shortfall_goes_to_basement(std):
    p = parking(5000, 3000, 177, std)
    assert p.required_spaces == 177
    assert p.surface_spaces + p.basement_spaces == p.required_spaces
    assert p.basement_area == pytest.approx(p.basement_spaces * std.f(A + "parking_area_per_space"))
    p2 = parking(20000, 5000, 177, std)
    assert p2.basement_spaces == 0


def test_footprint_independent_of_non_binding_coverage():
    fps = []
    for cov in (30, 40, 50):
        res, _ = run_project({"land_area_m2": 20000, "coverage_pct": cov, "height_limit_m": 30, "patients": 150},
                             with_suggestions=False)
        assert res.massing.footprint < res.massing.max_footprint
        fps.append(res.massing.footprint)
    assert max(fps) - min(fps) < 1e-6


def test_basement_option_moves_services_below_ground():
    res, _ = run_project({"land_area_m2": 20000, "coverage_pct": 40, "height_limit_m": 30, "patients": 150},
                         settings=__import__("core.models", fromlist=["Settings"]).Settings(
                             basement_departments=["kitchen", "laundry", "stores", "maintenance", "morgue",
                                                   "mep_plant"]))
    for k in ("kitchen", "laundry", "stores", "maintenance", "morgue", "mep_plant"):
        assert all(f < 0 for f in res.dept_floors(k)), k
    assert res.massing.basement_levels >= 1
