"""Department -> floor assignment using the adjacency rules of the build brief.

Rules (in processing order):
1. Ground floor: emergency at the front end (own side ambulance entrance), the
   main lobby on the street facade, radiology across the corridor from the
   emergency department, then pharmacy, records and OPD.
2. Services (kitchen, laundry, stores, maintenance) and morgue: back of the
   ground floor, unless the user places them in the basement. Any department
   the user puts in the basement (from the allowed back-of-house list) goes
   below ground.
3. Clinical core (OR + PACU, CSSD, ICU, cath lab) from floor 1 on the same or
   directly adjacent floors.
4. Laboratory next to the clinical core where there is room.
5. Maternity (L&D + NICU + maternity ward units) together on one floor.
6. Nursing units: whole units per floor where possible (first fit).
7. Administration, staff facilities: first fit.
8. MEP plant: basement if chosen, otherwise the top floor.
A department larger than the free area of a floor is split over consecutive
floors and marked ``split``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Union

from .models import Department, Placement

EPS = 1e-6

GROUND_ORDER = ("emergency", "lobby_public", "radiology", "pharmacy", "medical_records", "outpatients")
SERVICE_ORDER = ("kitchen", "laundry", "stores", "maintenance", "morgue")
CORE_ORDER = ("operating_theatres", "cssd", "icu", "cath_lab")


@dataclass
class StackResult:
    """Placements and level counts."""

    placements: list[Placement]
    floors_above: int
    basement_levels: int
    ground_overflow: float
    remaining: dict[int, float] = field(default_factory=dict)
    ground_demand: float = 0.0


def _basement_set(basement: Union[bool, Iterable[str], None], depts: list[Department]) -> set[str]:
    """Normalise the basement argument: True = all services + morgue + plant (legacy), or a set of keys."""
    if basement is True:
        return {d.key for d in depts if d.key in SERVICE_ORDER or d.placement == "plant"}
    if not basement:
        return set()
    return set(basement)


def ground_keys(depts: list[Department], basement: Union[bool, Iterable[str], None],
                single_storey: bool) -> list[str]:
    """Departments that must be on the ground floor, in plan order (front first, back last)."""
    keys = {d.key for d in depts}
    below = _basement_set(basement, depts)
    services = [k for k in SERVICE_ORDER if k in keys and k not in below]
    if single_storey:
        return [d.key for d in depts if d.placement != "plant" and d.key not in below]
    return [k for k in GROUND_ORDER if k in keys] + services


def ground_demand(depts: list[Department], basement: Union[bool, Iterable[str], None], single_storey: bool) -> float:
    """Σ gross area of the ground-floor departments."""
    want = set(ground_keys(depts, basement, single_storey))
    return sum(d.gross_area for d in depts if d.key in want)


class _Stacker:
    """Mutable helper that tracks the free capacity of every level."""

    def __init__(self, capacity: float) -> None:
        self.cap = capacity
        self.remaining: dict[int, float] = {0: capacity}
        self.placements: list[Placement] = []
        self.ground_overflow = 0.0

    # -- level helpers -------------------------------------------------------
    def ensure(self, level: int) -> None:
        if level not in self.remaining:
            self.remaining[level] = self.cap

    @property
    def top(self) -> int:
        return max(self.remaining)

    @property
    def bottom(self) -> int:
        return min(self.remaining)

    def put(self, key: str, level: int, area: float, split: bool = False) -> None:
        self.ensure(level)
        self.remaining[level] -= area
        self.placements.append(Placement(dept_key=key, floor=level, area=area, split=split))

    def flow(self, key: str, area: float, level: int, step: int = 1) -> None:
        """Fill *level*, continue on level+step, ... until *area* is placed."""
        pieces: list[tuple[int, float]] = []
        while area > EPS:
            self.ensure(level)
            take = min(area, max(self.remaining[level], 0.0))
            if take > EPS:
                pieces.append((level, take))
                self.remaining[level] -= take
                area -= take
            if area > EPS:
                level += step
        split = len(pieces) > 1
        for lv, a in pieces:
            self.placements.append(Placement(dept_key=key, floor=lv, area=a, split=split))

    def first_fit(self, key: str, area: float, lowest: int = 1) -> None:
        """Lowest level >= *lowest* with room for the whole area; else top / new floors."""
        for lv in sorted(k for k in self.remaining if k >= lowest):
            if self.remaining[lv] + EPS >= area:
                self.put(key, lv, area)
                return
        start = max(self.top, lowest)
        if area <= self.cap + EPS:
            # does not fit any existing floor -> a new floor on top
            self.put(key, start + 1 if self.remaining.get(start, self.cap) + EPS < area else start, area)
            return
        if self.remaining.get(start, self.cap) <= EPS:
            start += 1
        self.flow(key, area, start)


def stack_departments(depts: list[Department], capacity: float,
                      basement: Union[bool, Iterable[str], None] = None,
                      single_storey: bool = False) -> StackResult:
    """Assign departments to levels (0 = ground, negative = basement).

    *basement* is the set of department keys placed below ground (``True``
    keeps the old meaning: all services, morgue and MEP plant).
    """
    by_key = {d.key: d for d in depts}
    below = {k for k in _basement_set(basement, depts) if k in by_key}
    s = _Stacker(capacity)

    def area(k: str) -> float:
        return by_key[k].gross_area

    # 1. ground floor
    gf_list = ground_keys(depts, below, single_storey)
    for k in gf_list:
        free = max(s.remaining[0], 0.0)
        a = area(k)
        if a <= free + EPS:
            s.put(k, 0, a)
        else:
            s.ground_overflow += a - free
            if free > EPS:
                s.put(k, 0, free, split=True)
            s.flow(k, a - free, 1)
            for p in s.placements:
                if p.dept_key == k:
                    p.split = True
    placed = set(gf_list)

    # 2. basement departments (back-of-house first, plant last = deepest)
    order = [k for k in SERVICE_ORDER + ("cssd", "staff_facilities") if k in below]
    order += [k for k in sorted(below) if k not in order and by_key[k].placement != "plant"]
    for k in order:
        s.flow(k, area(k), s.bottom if s.bottom < 0 and s.remaining[s.bottom] > EPS else
               (s.bottom - 1 if s.bottom < 0 else -1), step=-1)
        placed.add(k)

    if not single_storey:
        # 3. clinical core
        level = 1
        for k in [k for k in CORE_ORDER if k in by_key and k not in placed]:
            a = area(k)
            s.ensure(level)
            if a <= s.remaining[level] + EPS:
                s.put(k, level, a)
            elif a <= s.cap + EPS and s.remaining[level] < a:
                level += 1
                s.put(k, level, a)
            else:
                s.flow(k, a, level)
                level = max(p.floor for p in s.placements if p.dept_key == k)
            placed.add(k)
        core_levels = sorted({p.floor for p in s.placements if p.dept_key in CORE_ORDER and p.floor >= 1})

        # 4. laboratory near the clinical core
        if "laboratory" in by_key:
            a = area("laboratory")
            target = next((lv for lv in core_levels if s.remaining[lv] + EPS >= a), None)
            if target is not None:
                s.put("laboratory", target, a)
            else:
                s.first_fit("laboratory", a, 1)
            placed.add("laboratory")

        # 5. maternity group together
        mat = [d.key for d in depts if d.placement == "maternity"]
        if mat:
            total = sum(area(k) for k in mat)
            target = next((lv for lv in sorted(k for k in s.remaining if k >= 1)
                           if s.remaining[lv] + EPS >= total), None)
            if target is None:
                target = s.top + 1 if s.remaining.get(s.top, 0) + EPS < total or s.top < 1 else s.top
                if s.top < 1:
                    target = 1
            if total <= s.cap + EPS:
                for k in mat:
                    s.put(k, target, area(k))
            else:
                for k in mat:
                    s.flow(k, area(k), target)
                    target = max(p.floor for p in s.placements if p.dept_key == k)
            placed.update(mat)

        # 6. nursing units (whole units per floor where possible)
        for d in depts:
            if d.placement == "ward" and d.key not in placed:
                s.first_fit(d.key, d.gross_area, 1)
                placed.add(d.key)

        # 7. flexible departments
        for d in depts:
            if d.placement == "flex" and d.key not in placed:
                s.first_fit(d.key, d.gross_area, 1)
                placed.add(d.key)

    # 8. MEP plant
    for d in depts:
        if d.placement != "plant" or d.key in placed:
            continue
        if d.key in below:
            s.flow(d.key, d.gross_area, s.bottom if s.bottom < 0 else -1, step=-1)
        elif single_storey:
            s.flow(d.key, d.gross_area, 0)
        else:
            top = s.top
            if s.remaining[top] + EPS >= d.gross_area:
                s.put(d.key, top, d.gross_area)
            else:
                start = top if s.remaining[top] > EPS else top + 1
                s.flow(d.key, d.gross_area, start)
        placed.add(d.key)

    # anything not covered by a rule (defensive)
    for d in depts:
        if d.key not in placed:
            s.first_fit(d.key, d.gross_area, 1 if not single_storey else 0)

    used_levels = {p.floor for p in s.placements} | {0}
    floors_above = max(used_levels) + 1
    basements = -min(min(used_levels), 0)
    return StackResult(placements=s.placements, floors_above=floors_above, basement_levels=basements,
                       ground_overflow=s.ground_overflow,
                       remaining={k: v for k, v in s.remaining.items() if k in used_levels},
                       ground_demand=sum(area(k) for k in gf_list))


def placement_area(placements: list[Placement], key: str) -> float:
    """Total placed area of one department."""
    return sum(p.area for p in placements if p.dept_key == key)
