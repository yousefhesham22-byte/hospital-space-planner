"""Movement routes and travel distances, routed along the real corridors.

Routing rules (deterministic, schematic):

* Inside a floor a route leaves a department through its corridor door, runs
  along the centre line of the wing's main corridor and, to reach another
  wing, crosses the light court on the bridge corridor at the lift core.
* Between floors the route goes to the lift core of the wing it is in, rides
  the lift named by the route (bed / visitor / service) and continues from the
  same core on the target floor.
* Travel time = horizontal length ÷ stretcher speed + per lift ride the wait
  time + time per floor (planning assumptions).

The routes themselves (who goes where) are read from ``config/flows.yaml``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

from .layout import corridor_centre_y, wing_of_y
from .models import (Department, Entrance, Floor, FlowHop, FlowPath, FlowSegment, Placement, Standards,
                     TravelDistance)

A = "planning_assumptions."
FLOWS_FILE = Path(__file__).resolve().parent.parent / "config" / "flows.yaml"
LIFT_NAMES = {"bed": "bed lift", "visitor": "visitor lift", "service": "service lift"}


def load_flow_config(path: Path = FLOWS_FILE) -> dict[str, Any]:
    """Routes and distance pairs from flows.yaml."""
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data.get("flows", []), list):
        raise ValueError("flows.yaml: 'flows' must be a list")
    return data


@dataclass
class _Node:
    """A stop: its floor, corridor door point and the approach polyline (inside → door)."""

    label: str
    floor: int
    wing: int
    x: float  # door x on the corridor centre line
    approach: list[tuple[float, float]]  # from the stop's inner point to the corridor centre line


class Router:
    """Routes between stops of one building."""

    def __init__(self, floors: list[Floor], placements: list[Placement], departments: list[Department],
                 entrances: list[Entrance], std: Standards) -> None:
        self.floors = {f.index: f for f in floors}
        self.placements = placements
        self.depts = {d.key: d for d in departments}
        self.entrances = {e.key: e for e in entrances}
        f0 = self.floors.get(0) or floors[0]
        self.depth, self.court, self.wings, self.length = f0.depth, f0.court, f0.wings, f0.width
        self.corr = f0.corridors[0].d if f0.corridors else 2.4
        self.cores = f0.cores
        self.speed = std.f(A + "stretcher_speed")
        self.wait = std.f(A + "lift_wait_time")
        self.per_floor = std.f(A + "lift_time_per_floor")
        wards = [d.key for d in departments if d.key.startswith("ward_general")]
        self.ward_key = wards[0] if wards else next((d.key for d in departments if d.placement == "ward"), None)

    # -- geometry -------------------------------------------------------------
    def cy(self, wing: int) -> float:
        return corridor_centre_y(wing, self.depth, self.corr, self.court)

    def lift_x(self, wing: int) -> float:
        core = next((c for c in self.cores if c.wing == wing and c.has_lifts), None)
        return core.rect.cx if core else self.length / 2.0

    def corridor_path(self, x0: float, w0: int, x1: float, w1: int) -> list[tuple[float, float]]:
        """Corridor polyline from (x0, wing w0) to (x1, wing w1), crossing courts at the lift cores."""
        pts = [(x0, self.cy(w0))]
        w, x = w0, x0
        step = 1 if w1 > w0 else -1
        while w != w1:
            link_w = w if step > 0 else w - 1  # bridges sit at the lift core of the lower wing
            xl = self.lift_x(link_w)
            pts.append((xl, self.cy(w)))
            w += step
            pts.append((xl, self.cy(w)))
            x = xl
        pts.append((x1, self.cy(w1)))
        return pts

    # -- stops ----------------------------------------------------------------
    def resolve_key(self, stop: str) -> Optional[str]:
        if stop == "ward":
            return self.ward_key
        return stop if stop in self.depts else None

    def node(self, stop: str, prefer_floor: Optional[int] = None) -> Optional[_Node]:
        if stop.startswith("entrance:"):
            e = self.entrances.get(stop.split(":", 1)[1])
            if e is None:
                return None
            outside = (e.x + e.dx * 8.0, e.y + e.dy * 8.0)
            if abs(e.dy) > 0.5:  # front / back facade
                wing = 0 if e.dy < 0 else self.wings - 1
                return _Node(e.name, 0, wing, e.x, [outside, (e.x, e.y), (e.x, self.cy(wing))])
            wing = wing_of_y(e.y, self.depth, self.court, self.wings)
            return _Node(e.name, 0, wing, e.x, [outside, (e.x, e.y), (e.x, self.cy(wing))])
        key = self.resolve_key(stop)
        if key is None:
            return None
        ps = [p for p in self.placements if p.dept_key == key and p.rects]
        if not ps:
            return None
        on_pref = [p for p in ps if p.floor == prefer_floor]
        p = max(on_pref or ps, key=lambda p: p.area)
        r = max(p.rects, key=lambda r: r.area)
        wing = wing_of_y(r.cy, self.depth, self.court, self.wings)
        return _Node(self.depts[key].name, p.floor, wing, r.cx, [(r.cx, r.cy), (r.cx, self.cy(wing))])

    # -- one leg ----------------------------------------------------------------
    def leg(self, a: _Node, b: _Node, lift: str) -> tuple[list[FlowSegment], list[FlowHop], float]:
        """Route a → b. Returns floor segments, lift hops and the horizontal length."""
        segs: list[FlowSegment] = []
        hops: list[FlowHop] = []
        if a.floor == b.floor:
            pts = a.approach + self.corridor_path(a.x, a.wing, b.x, b.wing)[1:] + list(reversed(b.approach))[1:]
            segs.append(_seg(a.floor, pts))
        else:
            lx = self.lift_x(a.wing)
            p1 = a.approach + self.corridor_path(a.x, a.wing, lx, a.wing)[1:] + [(lx, self.cy(a.wing) + 1.5)]
            segs.append(_seg(a.floor, p1))
            hops.append(FlowHop(from_floor=a.floor, to_floor=b.floor, x=lx, y=self.cy(a.wing) + 1.5,
                                lift=LIFT_NAMES.get(lift, lift)))
            p2 = [(lx, self.cy(a.wing) + 1.5)] + self.corridor_path(lx, a.wing, b.x, b.wing) + \
                list(reversed(b.approach))[1:]
            segs.append(_seg(b.floor, p2))
        length = sum(_length(s.xs, s.ys) for s in segs)
        return segs, hops, length

    def time_min(self, horizontal: float, hops: list[FlowHop]) -> float:
        t = horizontal / self.speed if self.speed > 0 else 0.0
        for h in hops:
            t += self.wait + self.per_floor * abs(h.to_floor - h.from_floor)
        return t / 60.0


def _seg(floor: int, pts: list[tuple[float, float]]) -> FlowSegment:
    clean: list[tuple[float, float]] = []
    for p in pts:
        if not clean or abs(p[0] - clean[-1][0]) > 1e-6 or abs(p[1] - clean[-1][1]) > 1e-6:
            clean.append(p)
    return FlowSegment(floor=floor, xs=[p[0] for p in clean], ys=[p[1] for p in clean])


def _length(xs: list[float], ys: list[float]) -> float:
    return sum(math.hypot(xs[i + 1] - xs[i], ys[i + 1] - ys[i]) for i in range(len(xs) - 1))


def compute_flows(router: Router, cfg: dict[str, Any]) -> list[FlowPath]:
    """All configured routes that have at least two stops in this program."""
    out: list[FlowPath] = []
    for spec in cfg.get("flows", []):
        lift = str(spec.get("lift", "bed"))
        nodes: list[_Node] = []
        for stop in spec.get("stops", []):
            n = router.node(str(stop), prefer_floor=nodes[-1].floor if nodes else None)
            if n is not None:
                nodes.append(n)
        if len(nodes) < 2:
            continue
        fp = FlowPath(key=str(spec["key"]), name=str(spec["name"]), color=str(spec.get("color", "#333333")),
                      description=str(spec.get("description", "")), nodes=[n.label for n in nodes])
        for a, b in zip(nodes, nodes[1:]):
            segs, hops, length = router.leg(a, b, lift)
            fp.segments += segs
            fp.hops += hops
            fp.horizontal_m += length
        fp.lift_rides = len(fp.hops)
        fp.floors_travelled = sum(abs(h.to_floor - h.from_floor) for h in fp.hops)
        fp.time_min = router.time_min(fp.horizontal_m, fp.hops)
        out.append(fp)
    return out


def compute_distances(router: Router, cfg: dict[str, Any], std: Standards) -> list[TravelDistance]:
    """Travel between the configured department pairs (with code limits where given)."""
    out: list[TravelDistance] = []
    for pair in cfg.get("distances", []):
        a_key, b_key = str(pair[0]), str(pair[1])
        opts = pair[2] if len(pair) > 2 and isinstance(pair[2], dict) else {}
        a, b = router.node(a_key), None
        if a is None:
            continue
        b = router.node(b_key, prefer_floor=a.floor)
        if b is None:
            continue
        segs, hops, length = router.leg(a, b, "bed")
        t = router.time_min(length, hops)
        td = TravelDistance(origin=a.label, destination=b.label, horizontal_m=round(length, 1),
                            floors=sum(abs(h.to_floor - h.from_floor) for h in hops), time_min=round(t, 2))
        src = opts.get("limit_from")
        if src and src in std.items:
            lim = std.v(src)
            mins, metres = float(lim.get("minutes", math.inf)), float(lim.get("horizontal_m", math.inf))
            td.limit = f"≤ {metres:g} m and ≤ {mins:g} min ({std.item(src).reference()})"
            td.ok = length <= metres + 1e-6 and t <= mins + 1e-6
            note = std.item(src).notes or ""
            td.note = note
        out.append(td)
    return out
