"""Rooms, site plan, movement routes, medical gases and the exports."""
from __future__ import annotations

import io
import json
import math

import pytest

from core.export import (project_from_json, project_to_json, to_excel, to_pdf)
from core.gases import design_flow, load_gas_config, terminal_units_for
from core.models import Settings
from core.pipeline import example_inputs, prepare_standards, run_project

EPS = 1e-6


def _inside(a, b, tol=1e-6):
    return (a.x >= b.x - tol and a.y >= b.y - tol and a.x + a.w <= b.x + b.w + tol and
            a.y + a.d <= b.y + b.d + tol)


def _overlap(a, b):
    w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    d = min(a.y + a.d, b.y + b.d) - max(a.y, b.y)
    return max(w, 0) * max(d, 0)


# ---------------------------------------------------------------------------
# Rooms
# ---------------------------------------------------------------------------
def test_rooms_inside_their_department(case_result):
    res = case_result
    for rm in res.rooms:
        rects = [r for p in res.placements if p.dept_key == rm.dept_key and p.floor == rm.floor for r in p.rects]
        assert any(_inside(rm.rect, r) for r in rects), (rm.dept_key, rm.room)


def test_rooms_do_not_overlap(case_result):
    res = case_result
    by_floor: dict[int, list] = {}
    for rm in res.rooms:
        by_floor.setdefault(rm.floor, []).append(rm)
    for rooms in by_floor.values():
        for i, a in enumerate(rooms):
            for b in rooms[i + 1:]:
                assert _overlap(a.rect, b.rect) < 0.05, (a.room, b.room)


def test_every_scheduled_room_is_drawn(example):
    """The drawn rooms of a department add up to its net area (room schedule), and no room is lost."""
    for d in example.departments:
        drawn = [r for r in example.rooms if r.dept_key == d.key and r.kind == "room"]
        whole = sum(1 for r in drawn if "(part)" not in r.room)
        assert whole <= sum(r.count for r in d.rooms if r.area_each > EPS)
        assert sum(r.area for r in drawn) == pytest.approx(d.net_area, rel=0.02), d.key


def test_doors_on_the_corridor_side(example):
    for f in example.floors:
        cys = [c.y + c.d / 2 for c in f.corridors]
        for rm in (r for r in example.rooms if r.floor == f.index and r.door):
            x0, y0, x1, y1 = rm.door
            assert y0 == y1
            assert rm.rect.x - EPS <= x0 <= x1 <= rm.rect.x + rm.rect.w + EPS
            # the door edge is the room edge nearest to a corridor centre line
            near = min(cys, key=lambda c: abs(c - rm.rect.cy))
            assert abs(y0 - (rm.rect.y + rm.rect.d if near > rm.rect.cy else rm.rect.y)) < EPS


# ---------------------------------------------------------------------------
# Site and entrances
# ---------------------------------------------------------------------------
def test_site_contains_zones_and_building(case_result):
    s = case_result.site
    assert s is not None
    for z in s.zones:
        assert z.rect.x >= -EPS and z.rect.y >= -EPS
        assert z.rect.x + z.rect.w <= s.width + EPS and z.rect.y + z.rect.d <= s.depth + EPS, z.name
    b = next(z.rect for z in s.zones if z.kind == "building")
    assert b.w == pytest.approx(case_result.massing.plate_length)
    assert b.d == pytest.approx(case_result.massing.bounding_depth)


def test_lox_setbacks_use_code_values(example, std):
    sb = std.v("egyptian_code.medical_gases.lox_tank_setbacks")
    checks = {c.feature: c for c in example.site.lox_checks}
    assert checks["Building wall"].required_m == sb["buildings"]
    assert checks["Public gathering (main entrance)"].required_m == sb["gatherings"]
    assert all(c.ok for c in example.site.lox_checks)
    assert all("P2" in c.source and "153" in c.source for c in example.site.lox_checks)


def test_entrances(example):
    ents = {e.key: e for e in example.site.entrances}
    assert {"main", "ambulance", "service", "morgue"} <= set(ents)
    assert ents["main"].dept_key == "lobby_public"
    assert ents["ambulance"].dept_key == "emergency"
    gf = example.floor(0)
    for e in ents.values():  # on the outer wall of the plate
        assert -EPS <= e.x <= gf.width + EPS and -EPS <= e.y <= gf.bounding_depth + EPS
        assert math.hypot(e.dx, e.dy) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Movement routes
# ---------------------------------------------------------------------------
def test_flows_stay_on_the_plate(case_result):
    res = case_result
    for fp in res.flows:
        assert fp.horizontal_m > 0 and fp.time_min > 0
        for s in fp.segments:
            f = res.floor(s.floor)
            assert f is not None
            for x, y in zip(s.xs, s.ys):
                assert -9 <= x <= f.width + 9 and -9 <= y <= f.bounding_depth + 9, fp.key


def test_lift_rides_connect_the_floors(case_result):
    for fp in case_result.flows:
        floors = [s.floor for s in fp.segments]
        for h in fp.hops:
            assert h.from_floor in floors and h.to_floor in floors
            assert h.from_floor != h.to_floor
        assert fp.lift_rides == len(fp.hops)


def test_emergency_route_order(example):
    fp = next(f for f in example.flows if f.key == "emergency")
    assert fp.nodes[0].startswith("Ambulance")
    assert fp.nodes[1:] == ["Emergency", "Radiology / imaging", "Operating theatres + PACU", "ICU"]


def test_obstetric_travel_limit_from_code(example, std):
    lim = std.v("egyptian_code.labour_delivery.max_travel_to_or")
    d = next(t for t in example.distances if t.origin == "Labour & delivery")
    assert d.ok is not None and str(int(lim["horizontal_m"])) in d.limit
    assert d.ok == (d.horizontal_m <= lim["horizontal_m"] + 0.1 and d.time_min <= lim["minutes"] + 0.01)


def test_routes_skip_switched_off_departments():
    off = Settings(departments_enabled={**Settings().departments_enabled, "maternity_nicu": False, "kitchen": False})
    res, _ = run_project(example_inputs(), off, with_suggestions=False)
    keys = {f.key for f in res.flows}
    assert "obstetric" not in keys and "food" not in keys


def test_basement_services_use_the_service_lift():
    s = Settings(basement_departments=["kitchen", "laundry", "stores", "maintenance", "morgue", "mep_plant"])
    res, _ = run_project(example_inputs(), s, with_suggestions=False)
    food = next(f for f in res.flows if f.key == "food")
    assert food.hops and food.hops[0].from_floor < 0 and food.hops[0].lift == "service lift"


# ---------------------------------------------------------------------------
# Medical gases
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def gcfg():
    return load_gas_config()


@pytest.mark.parametrize("room,dept,expected", [
    # slide 7 reference
    ("General operating room", "operating_theatres", {"O2": 2, "MA4": 2, "SA7": 1, "VAC": 2, "AGSS": 1}),
    ("ICU bed space (room or cubicle)", "icu", {"O2": 2, "MA4": 1, "VAC": 1}),
    ("4-bed room + bathroom", "ward_general_1", {"O2": 4, "VAC": 4}),
    ("Single room + bathroom", "ward_general_1", {"O2": 1, "VAC": 1}),
    ("Treatment bay", "emergency", {"O2": 1, "MA4": 1, "VAC": 1}),
    ("Examination room", "outpatients", {"O2": 1, "VAC": 1}),
    ("Cath lab room", "cath_lab", {"O2": 1, "MA4": 1, "VAC": 1}),
    # slide 4: recovery bed
    ("PACU bed", "operating_theatres", {"O2": 1, "MA4": 1, "VAC": 1}),
    ("Kitchen (incl. stores, prep & wash)", "kitchen", {}),
    ("Induction room", "operating_theatres", {}),
])
def test_outlets_follow_the_reference(gcfg, room, dept, expected):
    assert terminal_units_for(room, dept, gcfg) == expected


def test_optional_outlets(gcfg):
    assert terminal_units_for("3-bed room + bathroom", "ward_general_1", gcfg, optional=True) == \
        {"O2": 3, "MA4": 3, "VAC": 3}
    assert terminal_units_for("CT room", "radiology", gcfg, optional=True)["AGSS"] == 1


def test_slide4_outlet_count(gcfg):
    """Slide 4 method: outlets = beds or rooms × outlets each, summed (slide-7 values per room)."""
    from core.gases import per_position
    count = {"OR": 4, "RECOVERY": 6, "ICU": 16, "INPATIENT": 32}
    tot: dict[str, int] = {}
    for cat, n in count.items():
        for g, k in per_position(cat, gcfg).items():
            tot[g] = tot.get(g, 0) + k * n
    assert tot == {"O2": 4 * 2 + 6 + 16 * 2 + 32, "MA4": 4 * 2 + 6 + 16, "SA7": 4, "VAC": 4 * 2 + 6 + 16 + 32,
                   "AGSS": 4}


def test_slide5_oxygen_example(gcfg):
    """Slide 5 'best solution': 4 OR 130 + 6 recovery 40 + ICU 8+8 104 + in-patient 10/6/8/8 82 = 356 L/min."""
    from core.gases import _split_units, o2_flow
    f = gcfg["o2_flow"]
    assert o2_flow(4, f["theatre"]) == 130
    assert o2_flow(6, f["theatre_recovery"]) == 40
    assert sum(o2_flow(u, f["critical"]) for u in _split_units(16, [8, 8])) == 104
    assert sum(o2_flow(u, f["ward"]) for u in (10, 6, 8, 8)) == pytest.approx(82)
    assert o2_flow(0, f["ward"]) == 0


def test_icu_flow_is_per_unit(example, gcfg):
    rows = [r for r in example.gases.rows if r.dept_key == "icu"]
    units = [u.beds for u in example.beds.icu_units]
    from core.gases import o2_flow
    assert sum(r.design_flow_lpm["O2"] for r in rows) == pytest.approx(
        sum(o2_flow(u, gcfg["o2_flow"]["critical"]) for u in units))
    assert all(r.o2_calc for r in rows)


def test_design_flow_formula():
    assert design_flow(0, [10, 6, 0.25]) == 0
    assert design_flow(1, [10, 6, 0.25]) == 10
    assert design_flow(5, [10, 6, 0.25]) == pytest.approx(10 + 4 * 6 * 0.25)


def test_gas_totals_add_up(example):
    g = example.gases
    for k, n in g.totals_outlets.items():
        assert n == sum(r.outlets.get(k, 0) for r in g.rows)
        assert n == sum(v.get(k, 0) for v in g.by_floor_outlets.values())
    drawn = sum(sum(r.gases.values()) for r in example.rooms)
    assert drawn == sum(g.totals_outlets.values())


def test_oxygen_volume_uses_the_code_formula(example):
    g = example.gases
    rooms = [rl for d in example.departments for rl in d.rooms]
    pts = sum(r.count for r in rooms if any(w in r.room.lower() for w in ("operating room", "c-section", "induction",
                                                                       "delivery room")))
    assert g.anaesthesia_points == pts
    base = example.beds.total_beds + pts
    assert g.o2_monthly_m3 == pytest.approx((base * 10, base * 30))


def test_lox_tank_size_covers_storage(example, gcfg):
    p = next(i for i in example.gases.plant if i.item.startswith("Liquid-oxygen"))
    size = float(p.value.split(" L")[0].replace(",", ""))
    need = example.gases.o2_monthly_m3[1] / 30 * gcfg["plant"]["o2_storage_days"] * gcfg["plant"]["lox_litres_per_m3_gas"]
    assert size >= need


def test_zone_valves_and_risers(example):
    g = example.gases
    assert g.zone_valves >= len(g.rows) and g.area_alarms == len(g.rows)
    assert len(g.riser_points) == example.massing.wings
    assert g.plant_floor in {f.index for f in example.floors}


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------
def test_excel_workbook(example):
    from openpyxl import load_workbook
    std = prepare_standards(example.settings)
    wb = load_workbook(io.BytesIO(to_excel(example, std)))
    assert wb.sheetnames[0] == "Summary"
    for s in ("Departments", "Room schedule", "Routes", "Gas outlets", "Gas plant", "LOX setbacks"):
        assert s in wb.sheetnames
    ws = wb["Departments"]
    assert ws.freeze_panes and ws.auto_filter.ref
    assert any(str(c.value).startswith("=SUM(") for c in ws[ws.max_row])


def test_pdf_without_images(example):
    pdf = to_pdf(example, prepare_standards(example.settings), {})
    assert pdf[:4] == b"%PDF" and len(pdf) > 20_000


def test_dxf_layers(example):
    import ezdxf
    from core.dxf import to_dxf
    doc = ezdxf.read(io.StringIO(to_dxf(example).decode("utf-8")))
    layers = {e.dxf.layer for e in doc.modelspace()}
    assert {"A-SITE", "A-DEPT", "A-ROOM", "A-DOOR", "A-CORE", "A-FLOW-EMERGENCY", "M-GAS-ZVB"} <= layers
    assert doc.units == ezdxf.units.M


def test_project_file_round_trip():
    s = Settings(project_name="Test", basement_departments=["kitchen"],
                 departments_enabled={**Settings().departments_enabled, "burns": False})
    data = project_from_json(project_to_json(example_inputs(), s))
    assert data["inputs"] == example_inputs() and data["settings"] == s


def test_old_project_file_still_opens():
    old = {"app": "hospital_planner", "version": 1, "inputs": example_inputs(),
           "settings": {"project_type": "New hospital", "use_basement": True, "start_year": 2026},
           "overrides": {}, "scenarios": []}
    data = project_from_json(json.dumps(old))
    assert "kitchen" in data["settings"].basement_departments


def test_bad_project_file():
    with pytest.raises(ValueError):
        project_from_json("{not json")
    with pytest.raises(ValueError):
        project_from_json(json.dumps({"app": "other"}))
