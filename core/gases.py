"""Medical gas pre-design: outlets, oxygen flows, sources, valves, alarms.

Basis (config/medical_gases.yaml), from the reference the user supplied —
"Medical planning(Final).pdf", slides 4 – 7:

* outlets: number of beds / rooms × outlets per bed / room of the reference
  table (slide 7; recovery beds from slide 4), summed per gas (slide 4);
* oxygen flow: the diversified-flow equation of Table 13 (slide 6),
  Q = first + (n − 1) × each, applied to every unit separately and added
  (slide 5, "best solution": ICU 16 beds = 8 + 8, wards per nursing unit);
* oxygen use per month from the Egyptian code:
  (beds + anaesthesia points) × (10..30) m³/month, LOX tank and cylinder room;
* air, vacuum and AGSS flows and the plant are planning defaults (the slides
  give none);
* zone valves (one per department per floor + one per theatre), area alarms,
  master alarms and risers (one per wing, in the lift core).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

from .models import (Department, Floor, GasOutletRow, GasPlantItem, GasResult, Placement, RoomRect, Standards)
from .rooms import SUPPORT_LABEL

C = "egyptian_code."
GASES_FILE = Path(__file__).resolve().parent.parent / "config" / "medical_gases.yaml"


def load_gas_config(path: Path = GASES_FILE) -> dict[str, Any]:
    """Read and check medical_gases.yaml."""
    with path.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    for k in ("gases", "reference_outlets", "rooms", "o2_flow", "area_types", "design_flow", "plant"):
        if k not in cfg:
            raise ValueError(f"medical_gases.yaml: missing section '{k}'")
    cats = cfg["reference_outlets"]["categories"]
    for rule in cfg["rooms"]:
        re.compile(rule["match"])
        if rule["category"] not in cats:
            raise ValueError(f"medical_gases.yaml: unknown category {rule['category']}")
        if rule["flow"] not in cfg["o2_flow"]:
            raise ValueError(f"medical_gases.yaml: unknown oxygen flow group {rule['flow']}")
    for k, c in cats.items():
        for g in list(c) + list(c.get("optional", {})):
            if g not in ("label", "optional") and g not in cfg["gases"]:
                raise ValueError(f"medical_gases.yaml: unknown gas {g} in category {k}")
    return cfg


@dataclass
class RoomGas:
    """Gas classification of one room."""

    category: str
    positions: int
    flow: str
    outlets: dict[str, int]


def _base_room(name: str) -> str:
    return name.replace(" (part)", "")


def per_position(category: str, cfg: dict[str, Any], optional: bool = False) -> dict[str, int]:
    """Outlets per bed / room of a reference category (slide 7)."""
    c = cfg["reference_outlets"]["categories"][category]
    out = {g: int(c[g]) for g in cfg["gases"] if c.get(g)}
    if optional:
        for g, n in (c.get("optional") or {}).items():
            out[g] = out.get(g, 0) + int(n)
    return out


def classify_room(room: str, dept_key: str, cfg: dict[str, Any], optional: bool = False) -> Optional[RoomGas]:
    """Reference category, positions, oxygen flow group and outlets of one room (first matching rule)."""
    name = _base_room(room)
    for rule in cfg["rooms"]:
        depts = rule.get("departments")
        if depts and dept_key not in depts:
            continue
        pre = rule.get("dept_prefix")
        if pre and not dept_key.startswith(pre):
            continue
        m = re.search(rule["match"], name, flags=re.IGNORECASE)
        if not m:
            continue
        pos = int(rule.get("positions", 1))
        if rule.get("per_bed"):
            pos = int(m.group(1)) if m.groups() and m.group(1) else 1
        each = per_position(rule["category"], cfg, optional)
        return RoomGas(category=rule["category"], positions=pos, flow=rule["flow"],
                       outlets={g: n * pos for g, n in each.items()})
    return None


def terminal_units_for(room: str, dept_key: str, cfg: dict[str, Any], optional: bool = False) -> dict[str, int]:
    """Outlets of one room (empty when the room has no gas)."""
    rg = classify_room(room, dept_key, cfg, optional)
    return dict(rg.outlets) if rg else {}


def reference_rows(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """The reference outlets table (slide 7) for display; optional outlets in brackets."""
    rows = []
    for k, c in cfg["reference_outlets"]["categories"].items():
        row: dict[str, Any] = {"Department": c.get("label", k)}
        for g, info in cfg["gases"].items():
            base = c.get(g)
            opt = (c.get("optional") or {}).get(g)
            row[info["short"]] = (str(base) if base else "") + (f" ({opt} optional)" if opt else "") or "—"
        rows.append(row)
    return rows


def o2_flow(n: int, grp: dict[str, Any]) -> float:
    """Table 13: Q = first + (n − 1) × each (0 when there is no position)."""
    return 0.0 if n <= 0 else float(grp["first"]) + (n - 1) * float(grp["each"])


def area_type(d: Department, cfg: dict[str, Any]) -> str:
    """Area type (theatre / critical / ward / general) of a department, for air / vacuum / AGSS flows."""
    for t, keys in cfg["area_types"].items():
        if d.key in keys or ("ward" in keys and d.key.startswith("ward_")):
            return t
    return "general"


def design_flow(n: int, params: Optional[list[float]]) -> float:
    """Planning default for air / vacuum / AGSS: Q = q_first + (n − 1) × q_each × diversity."""
    if n <= 0 or not params:
        return 0.0
    q1, q, div = params
    return q1 + (n - 1) * q * div


def _o2_range(std: Standards) -> tuple[float, float]:
    txt = str(std.v(C + "medical_gases.oxygen_monthly_volume_formula"))
    m = re.search(r"\(\s*(\d+(?:\.\d+)?)\s*\.\.\s*(\d+(?:\.\d+)?)\s*\)", txt)
    if not m:
        raise ValueError("cannot read the oxygen range from the code formula: " + txt)
    return float(m.group(1)), float(m.group(2))


def _split_units(n: int, queue: list[int]) -> list[int]:
    """Split n positions into units, taking unit sizes from the front of *queue* (consumed)."""
    out: list[int] = []
    while n > 0:
        size = queue.pop(0) if queue else n
        take = min(size, n)
        out.append(take)
        if take < size:  # the rest of this unit continues on the next floor
            queue.insert(0, size - take)
        n -= take
    return out


def _fmt(v: float) -> str:
    return f"{v:,.1f}".rstrip("0").rstrip(".")


def compute_gases(departments: list[Department], placements: list[Placement], floors: list[Floor],
                  rooms: list[RoomRect], total_beds: int, std: Standards, cfg: dict[str, Any],
                  optional: bool = False, icu_units: Optional[list[int]] = None) -> GasResult:
    """Full medical-gas pre-design. Also writes the outlets onto each RoomRect."""
    gases = {k: {"name": str(v["name"]), "short": str(v.get("short", k)), "colour": str(v["colour"])}
             for k, v in cfg["gases"].items()}
    plant_cfg = cfg["plant"]
    own_valve = re.compile(plant_cfg["own_valve_rooms"], re.IGNORECASE)
    anaes = re.compile(plant_cfg["anaesthesia_rooms"], re.IGNORECASE)
    size_of = {(d.key, rl.room): rl.area_each for d in departments for rl in d.rooms}

    # outlets on the drawn rooms; a room split over several blocks gets them on its first piece only
    info: dict[int, RoomGas] = {}
    part_left: dict[tuple[str, str], float] = {}  # area still to come of a split room
    for idx, r in enumerate(rooms):
        r.gases = {}
        if r.kind == "support" or r.room == SUPPORT_LABEL:
            continue
        if "(part)" in r.room:
            key = (r.dept_key, _base_room(r.room))
            left = part_left.get(key, 0.0)
            if left > 1e-3:  # a later piece of a room already counted
                part_left[key] = left - r.area
                continue
            part_left[key] = size_of.get(key, r.area) - r.area
        rg = classify_room(r.room, r.dept_key, cfg, optional)
        if rg:
            r.gases = dict(rg.outlets)
            info[idx] = rg

    rows: list[GasOutletRow] = []
    zone_valves = 0
    anaesthesia_points = 0
    unit_queue = list(icu_units or [])
    for d in departments:
        per_floor: dict[int, dict[str, Any]] = {}
        for idx, rg in info.items():
            r = rooms[idx]
            if r.dept_key != d.key:
                continue
            acc = per_floor.setdefault(r.floor, {"outlets": {}, "groups": {}, "positions": 0})
            for g, n in rg.outlets.items():
                acc["outlets"][g] = acc["outlets"].get(g, 0) + n
            acc["groups"][rg.flow] = acc["groups"].get(rg.flow, 0) + rg.positions
            acc["positions"] += rg.positions
        if not per_floor:
            continue
        t = area_type(d, cfg)
        params = cfg["design_flow"].get(t, {})
        for fl, acc in sorted(per_floor.items()):
            outs = acc["outlets"]
            flow = {g: round(design_flow(n, params.get(g)), 1) for g, n in outs.items() if g != "O2"}
            q_o2, calc = 0.0, []
            for grp_key, n in acc["groups"].items():
                grp = cfg["o2_flow"][grp_key]
                units = _split_units(n, unit_queue) if (d.key == "icu" and grp_key == "critical" and unit_queue) \
                    else [n]
                qs = [o2_flow(u, grp) for u in units]
                q_o2 += sum(qs)
                if len(units) > 1:
                    calc.append(f"{grp['label']}: {grp['formula']}, n = {' + '.join(map(str, units))} → "
                                f"{' + '.join(_fmt(q) for q in qs)} = {_fmt(sum(qs))} L/min")
                else:
                    calc.append(f"{grp['label']}: {grp['formula']}, n = {n} → {_fmt(qs[0])} L/min")
            if outs.get("O2"):
                flow["O2"] = round(q_o2, 1)
            rows.append(GasOutletRow(dept_key=d.key, department=d.name, floor=fl, area_type=t, outlets=outs,
                                     design_flow_lpm=flow, positions=acc["positions"], o2_calc=calc))
            zone_valves += 1
        for rl in d.rooms:
            if own_valve.search(rl.room):
                zone_valves += rl.count
            if anaes.search(rl.room):
                anaesthesia_points += rl.count

    tot_out: dict[str, int] = {}
    tot_flow: dict[str, float] = {}
    f_out: dict[int, dict[str, int]] = {}
    f_flow: dict[int, dict[str, float]] = {}
    for row in rows:
        for g, n in row.outlets.items():
            tot_out[g] = tot_out.get(g, 0) + n
            f_out.setdefault(row.floor, {})[g] = f_out.setdefault(row.floor, {}).get(g, 0) + n
        for g, q in row.design_flow_lpm.items():
            tot_flow[g] = round(tot_flow.get(g, 0.0) + q, 1)
            f_flow.setdefault(row.floor, {})[g] = round(f_flow.setdefault(row.floor, {}).get(g, 0.0) + q, 1)
    lo, hi = _o2_range(std)
    o2_base = total_beds + anaesthesia_points
    o2_lo, o2_hi = o2_base * lo, o2_base * hi
    plant: list[GasPlantItem] = []
    o2_src = std.item(C + "medical_gases.oxygen_monthly_volume_formula").reference()
    plant.append(GasPlantItem(gas="O2", item="Oxygen use per month",
                              value=f"{o2_lo:,.0f} – {o2_hi:,.0f} m³",
                              basis=f"({total_beds} beds + {anaesthesia_points} anaesthesia points) × {lo:g}–{hi:g} "
                                    f"m³/month — {o2_src}"))
    days = float(plant_cfg["o2_storage_days"])
    lox_l = o2_hi / 30.0 * days * float(plant_cfg["lox_litres_per_m3_gas"])
    sizes = [float(s) for s in plant_cfg["lox_tank_sizes_l"]]
    tank = next((s for s in sizes if s >= lox_l), sizes[-1])
    plant.append(GasPlantItem(gas="O2", item="Liquid-oxygen (VIE) tank",
                              value=f"{tank:,.0f} L (need ≈ {lox_l:,.0f} L)",
                              basis=f"{days:g} days at the high monthly use; next standard size"))
    weekly = o2_hi / 4.0
    cyl = math.ceil(weekly / float(plant_cfg["cylinder_gas_m3"]))
    cyl_room = cyl * float(plant_cfg["cylinder_floor_area_m2"]) + float(plant_cfg["cylinder_room_extra_m2"])
    plant.append(GasPlantItem(gas="O2", item="Cylinder supply / reserve manifold (code method)",
                              value=f"{cyl} cylinders/week · room ≈ {cyl_room:,.0f} m²",
                              basis=f"weekly use = monthly ÷ 4 = {weekly:,.0f} m³ (code note) ÷ "
                                    f"{float(plant_cfg['cylinder_gas_m3']):g} m³ per cylinder"))
    if tot_flow.get("O2"):
        plant.append(GasPlantItem(gas="O2", item="Peak design flow (vaporiser / pipeline)",
                                  value=f"{tot_flow['O2']:,.0f} L/min",
                                  basis="Σ Table 13 diversified flows of every unit (slides 5–6)"))
    for g, u in plant_cfg["units"].items():
        q = tot_flow.get(g, 0.0)
        if q <= 0:
            continue
        each = q * float(u["each_share"])
        plant.append(GasPlantItem(gas=g, item=str(u["name"])[:1].upper() + str(u["name"])[1:],
                                  value=f"{int(u['units'])} × {each:,.0f} L/min",
                                  basis=f"design flow {q:,.0f} L/min (planning default, not in the slides); each unit "
                                        f"{float(u['each_share']):.0%} of it"))


    # risers: one per wing at the lift core (MEP riser shaft)
    risers: list[tuple[int, float, float]] = []
    f0 = next((f for f in floors if f.index == 0), floors[0] if floors else None)
    if f0 is not None:
        for c in f0.cores:
            if c.has_lifts:
                risers.append((c.wing, c.rect.x + min(1.2, c.rect.w / 3), c.rect.y + min(1.2, c.rect.d / 3)))
    mep_floors = sorted({p.floor for p in placements if p.dept_key == "mep_plant"})
    plant_floor = mep_floors[0] if mep_floors else 0
    notes = [str(n) for n in cfg.get("notes", [])]
    return GasResult(gases=gases, rows=rows, totals_outlets=tot_out, totals_flow_lpm=tot_flow,
                     by_floor_outlets=f_out, by_floor_flow_lpm=f_flow, plant=plant, zone_valves=zone_valves,
                     area_alarms=len(rows), master_alarms=int(plant_cfg["master_alarms"]),
                     o2_monthly_m3=(o2_lo, o2_hi), anaesthesia_points=anaesthesia_points, riser_points=risers,
                     plant_floor=plant_floor, notes=notes, basis=str(cfg.get("meta", {}).get("basis", "")))


def lox_compound_size(cfg: dict[str, Any]) -> float:
    """Side of the LOX compound on the site plan."""
    return float(cfg["plant"].get("lox_compound_size_m", 6.0))
