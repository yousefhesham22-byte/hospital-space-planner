"""Stacking rules and the rectangle layout."""
from __future__ import annotations

import pytest

from core.models import Department
from core.stacking import GROUND_ORDER, stack_departments


def test_every_department_placed_once_or_split(case_result):
    r = case_result
    for d in r.departments:
        ps = [p for p in r.placements if p.dept_key == d.key]
        assert ps, d.key
        assert sum(p.area for p in ps) == pytest.approx(d.gross_area, rel=1e-9)
        if len(ps) > 1:
            assert all(p.split for p in ps), d.key
        else:
            assert len({p.floor for p in ps}) == 1


def test_rectangle_areas_within_two_percent(case_result):
    for p in case_result.placements:
        a = sum(rc.area for rc in p.rects)
        assert a == pytest.approx(p.area, rel=0.02), p.dept_key
        assert all(rc.w > 0 and rc.d > 0 for rc in p.rects)


def test_rectangles_inside_plate_and_not_overlapping(case_result):
    r = case_result
    if r.status == "Not feasible":
        pytest.skip("only checked for feasible layouts")
    for f in r.floors:
        rects = [rc for p in r.placements if p.floor == f.index for rc in p.rects] + [c.rect for c in f.cores]
        for rc in rects:
            assert rc.x >= -1e-6 and rc.x + rc.w <= f.width + 1e-6
            assert rc.y >= -1e-6 and rc.y + rc.d <= f.bounding_depth + 1e-6
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                ox = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
                oy = min(a.y + a.d, b.y + b.d) - max(a.y, b.y)
                assert not (ox > 1e-6 and oy > 1e-6), (a, b)


def test_ground_floor_departments(example):
    for k in GROUND_ORDER:
        assert example.dept_floors(k) == [0], k


def test_clinical_core_adjacent(example):
    floors = [f for k in ("operating_theatres", "cssd", "icu", "cath_lab") for f in example.dept_floors(k)]
    assert max(floors) - min(floors) <= 1
    assert min(floors) >= 1


def test_maternity_on_one_floor(example):
    floors = {f for d in example.departments if d.placement == "maternity" for f in example.dept_floors(d.key)}
    assert len(floors) == 1


def test_wards_above_ground(example):
    for d in example.departments:
        if d.key.startswith("ward_"):
            assert all(f >= 1 for f in example.dept_floors(d.key))


def test_floor_balance(example):
    for f in example.floors:
        assert f.area == pytest.approx(f.core_area + f.dept_area + f.circulation_area + f.free_area)
        assert 0 <= f.utilization <= 1 + 1e-9


def _dept(key, area, placement):
    return Department(key=key, name=key, group=key, zone="support", placement=placement, driver="", net_area=area,
                      gross_area=area)


def test_split_over_consecutive_floors():
    depts = [_dept("lobby_public", 100, "ground"), _dept("ward_general_1", 2500, "ward")]
    st = stack_departments(depts, capacity=1000, basement=None)
    ps = [p for p in st.placements if p.dept_key == "ward_general_1"]
    assert len(ps) == 3 and all(p.split for p in ps)
    assert sorted(p.floor for p in ps) == [1, 2, 3]
    assert sum(p.area for p in ps) == pytest.approx(2500)


def test_whole_units_per_floor():
    depts = [_dept("lobby_public", 100, "ground")] + [_dept(f"ward_general_{i}", 400, "ward") for i in range(1, 6)]
    st = stack_departments(depts, capacity=1000, basement=None)
    for p in st.placements:
        assert not p.split
    assert st.floors_above == 1 + 3  # 2 units per floor -> 3 ward floors


def test_ground_overflow_detected():
    depts = [_dept("emergency", 800, "ground"), _dept("radiology", 400, "ground")]
    st = stack_departments(depts, capacity=1000, basement=None)
    assert st.ground_overflow == pytest.approx(200)
