"""Beds, units, rooms, kitchen table and department areas."""
from __future__ import annotations

import math

import pytest

from core.models import Settings
from core.pipeline import prepare_standards
from core.sizing import (distribute_evenly, interpolate_table, kitchen_area, largest_remainder, nursing_unit_rooms,
                         or_count, pacu_beds, radiology_room_count, size_beds, size_departments, total_beds)
from core.models import Inputs

A = "planning_assumptions."
C = "egyptian_code."


@pytest.mark.parametrize("total", [0, 1, 7, 33, 177, 1000, 3530])
@pytest.mark.parametrize("shares", [{"a": 0.72, "b": 0.10, "c": 0.12, "d": 0.06}, {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3},
                                    {"a": 0.5, "b": 0.5, "c": 0.0}])
def test_largest_remainder_keeps_total(total, shares):
    out = largest_remainder(total, shares)
    assert sum(out.values()) == total
    for k, v in out.items():
        assert abs(v - total * shares[k] / sum(shares.values())) < 1.0


def test_total_beds_formula(std):
    assert total_beds(150, std) == math.ceil(150 / 0.85) == 177


@pytest.mark.parametrize("patients", list(range(10, 3001, 97)) + [3000])
def test_bed_split_keeps_total(std, patients):
    b = size_beds(patients, std, Settings())
    assert b.general + b.burns + b.icu + b.maternity + b.paediatric == b.total_beds
    assert sum(u.beds for u in b.nursing_units) == b.ward_beds
    assert sum(u.beds for u in b.icu_units) == b.icu
    assert all(u.beds <= std.i(C + "nursing_unit.max_beds_per_unit") for u in b.nursing_units)
    assert all(u.beds <= std.i(C + "icu.max_beds_per_unit") for u in b.icu_units)


def test_units_formula_and_even_distribution(std):
    b = size_beds(150, std, Settings())
    gen = [u.beds for u in b.nursing_units if u.kind == "general"]
    assert len(gen) == math.ceil(b.general / 30)
    assert max(gen) - min(gen) <= 1
    icu = [u.beds for u in b.icu_units]
    assert len(icu) == math.ceil(b.icu / 12)


def test_distribute_evenly():
    assert distribute_evenly(121, 5) == [25, 24, 24, 24, 24]
    assert sum(distribute_evenly(17, 5)) == 17
    assert distribute_evenly(0, 0) == []


def test_toggles_remove_beds_but_keep_total(std):
    s = Settings(departments_enabled={"maternity_nicu": False, "paediatrics": False, "burns": False})
    b = size_beds(150, std, s)
    assert b.maternity == b.paediatric == b.burns == b.nicu_cots == 0
    assert b.general + b.icu == b.total_beds == 177


def test_nicu_cots(std):
    b = size_beds(150, std, Settings())
    assert b.nicu_cots == math.ceil(b.maternity * std.f(A + "nicu_cots_per_maternity_bed"))


@pytest.mark.parametrize("beds", [1, 2, 5, 13, 24, 30])
def test_nursing_unit_rooms(std, beds):
    r = nursing_unit_rooms("u", beds, std)
    bed_count = 0
    for line in r.lines:
        if "-bed room" in line.room:
            n = int(line.room.split("-")[0])
            assert n <= std.i(C + "nursing_unit.max_beds_per_ward_room")
            bed_count += n * line.count
        elif line.room.startswith(("Single", "Accessible single", "Isolation room")):
            bed_count += line.count
    assert bed_count == beds
    assert any(l.room.startswith("Isolation room") and l.count >= 1 for l in r.lines)
    single = next(l for l in r.lines if "single room" in l.room.lower() or l.room.startswith("Isolation room"))
    assert single.area_each == pytest.approx(12.0 + 5.0)


def test_shared_room_area(std):
    r = nursing_unit_rooms("u", 24, std)
    four = next(l for l in r.lines if l.room.startswith("4-bed"))
    assert four.area_each == pytest.approx(4 * 9.0 + 5.0)


def test_kitchen_table_points(std):
    table = std.v(C + "kitchen.area_by_meals_per_day")
    for meals, area in table.items():
        assert kitchen_area(meals, std)[0] == pytest.approx(area)


def test_kitchen_interpolation(std):
    assert kitchen_area(150, std)[0] == pytest.approx(97.5)        # between 100:75 and 200:120
    assert kitchen_area(700, std)[0] == pytest.approx(175.0)       # between 600:160 and 800:190
    assert kitchen_area(10, std)[0] == pytest.approx(50.0)         # below the table → minimum
    assert kitchen_area(1100, std)[0] == pytest.approx(220.0)      # extrapolated last segment


def test_interpolate_generic():
    assert interpolate_table({0.0: 0.0, 10.0: 100.0}, 2.5)[0] == pytest.approx(25.0)


def test_or_and_pacu(std):
    assert or_count(20, std) == 2                     # min 2 ORs
    assert or_count(177, std) == round(177 * 4 / 100)
    assert pacu_beds(2, std) == 3
    assert pacu_beds(7, std) == math.ceil(7 * 1.5)
    assert pacu_beds(1, std) == 2


def test_radiology_rule():
    assert radiology_room_count(177, {"per_beds": 100, "min": 1}) == 1
    assert radiology_room_count(50, {"per_beds": 300, "min": 0}) == 0
    assert radiology_room_count(600, {"per_beds": 200, "min": 1}) == 3


def test_department_gross_is_net_times_factor(std):
    inp = Inputs(land_area_m2=20000, coverage_pct=40, height_limit_m=30, patients=150)
    b = size_beds(150, std, Settings())
    depts = size_departments(inp, std, Settings(), b)
    dgf = std.f(A + "departmental_grossing_factor")
    for d in depts:
        assert d.gross_area == pytest.approx(d.net_area * dgf)
        assert d.net_area == pytest.approx(sum(r.total for r in d.rooms))
    assert len({d.key for d in depts}) == len(depts)


def test_upgrade_project_uses_part3_values():
    used = prepare_standards(Settings(project_type="Upgrade of existing hospital"))
    assert used.f(C + "nursing_unit.single_room_min_area") == 10.0
    assert used.i(C + "icu.max_beds_per_unit") == 16
    assert used.item(C + "icu.area_per_bed").doc == "P3"
