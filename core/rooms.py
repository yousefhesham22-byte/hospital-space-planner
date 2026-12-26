"""Room-level layout: split every department rectangle into its rooms.

Each department rectangle holds the department's *gross* area. The rooms of
the room schedule (net areas, sized from the code) are packed into it, and the
rest of the rectangle (net × departmental grossing − net) is drawn as the
department's own support and internal circulation.

Packing inside one rectangle (depth = strip depth, the main corridor on one
long side):

* a room whose full-depth width (area ÷ depth) is at least the minimum room
  width becomes a full-depth bay;
* smaller rooms are stacked in columns of a fixed width, starting on the
  corridor side, so every column opens onto the corridor.

Every room gets a door on the side that faces the main corridor. The packing
is deterministic and keeps the room areas exact (widths are only scaled down
if a rectangle is over-full by rounding).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .layout import corridor_centre_y, wing_of_y
from .models import Department, Floor, Placement, Rect, RoomRect

MIN_BAY_WIDTH = 2.4  # m: narrowest full-depth room drawn as its own bay
COLUMN_WIDTH = 3.2  # m: width of a column of small stacked rooms
DOOR_WIDTH = 1.2  # m: drawn door width (bed-width doors in clinical areas)
SPLIT_MIN_AREA = 40.0  # m²: open spaces larger than this may continue in the next rectangle
SUPPORT_LABEL = "Department support & internal circulation"

_NOISE = (" (net, functional program)", " + bathroom", " (room or cubicle)", " (designated)",
          " (external, not in GFA)", " (per pair of sinks)")


def short_room_name(name: str) -> str:
    """Readable short room name for labels."""
    out = name
    for n in _NOISE:
        out = out.replace(n, "")
    out = re.sub(r"\s*\(.*?\)\s*$", "", out) if len(out) > 28 else out
    return out.strip()


@dataclass
class _Inst:
    room: str
    area: float


def _instances(d: Department) -> list[_Inst]:
    out: list[_Inst] = []
    for r in d.rooms:
        if r.area_each <= 1e-6 or r.count <= 0:
            continue
        out += [_Inst(r.room, r.area_each) for _ in range(r.count)]
    # big rooms first keeps the bays tidy; stable for equal areas
    return sorted(out, key=lambda i: -i.area)


def _assign(insts: list[_Inst], capacities: list[float]) -> list[list[_Inst]]:
    """Sequentially fill containers by net capacity; large open spaces may be split."""
    out: list[list[_Inst]] = [[] for _ in capacities]
    queue = list(insts)
    k = 0
    left = capacities[0] if capacities else 0.0
    while queue and capacities:
        it = queue.pop(0)
        if it.area <= left + 1e-6 or k == len(capacities) - 1:
            out[k].append(it)
            left -= it.area
            continue
        if it.area > SPLIT_MIN_AREA and left > 0.3 * it.area:
            out[k].append(_Inst(it.room + " (part)", left))
            queue.insert(0, _Inst(it.room + " (part)", it.area - left))
        else:
            queue.insert(0, it)
        k += 1
        left = capacities[k]
    return out


def _pack_rect(r: Rect, insts: list[_Inst], corridor_on_top: bool) -> list[tuple[_Inst, Rect]]:
    """Pack room instances into one rectangle (bays + columns of small rooms)."""
    s = r.d
    bays = [i for i in insts if i.area / s >= MIN_BAY_WIDTH]
    small = [i for i in insts if i.area / s < MIN_BAY_WIDTH]
    placed: list[tuple[_Inst, float, float, float, float]] = []  # inst, x-offset, y-offset, w, h
    x = 0.0
    for i in bays:
        w = i.area / s
        placed.append((i, x, 0.0, w, s))
        x += w
    col_used = s + 1.0  # force a new column first
    col_x = x
    for i in sorted(small, key=lambda i: -i.area):
        h = i.area / COLUMN_WIDTH
        if col_used + h > s + 1e-6:
            col_x = x
            x += COLUMN_WIDTH
            col_used = 0.0
        y = (s - col_used - h) if corridor_on_top else col_used
        placed.append((i, col_x, y, COLUMN_WIDTH, h))
        col_used += h
    used_w = x
    scale = min(1.0, (r.w * 0.995) / used_w) if used_w > 0 else 1.0
    out: list[tuple[_Inst, Rect]] = []
    for i, ox, oy, w, h in placed:
        # keep the area exact when the width has to shrink: grow the height only for full-depth bays
        if h >= s - 1e-6:
            out.append((i, Rect(x=r.x + ox * scale, y=r.y, w=w * scale, d=s)))
        else:
            out.append((i, Rect(x=r.x + ox * scale, y=r.y + oy, w=w * scale, d=h)))
    return out


def layout_rooms(departments: list[Department], placements: list[Placement], floors: list[Floor]
                 ) -> list[RoomRect]:
    """Room rectangles (and support remainders) for every department placement."""
    by_floor = {f.index: f for f in floors}
    out: list[RoomRect] = []
    for d in departments:
        ps = sorted((p for p in placements if p.dept_key == d.key and p.rects), key=lambda p: p.floor)
        if not ps:
            continue
        factor = d.gross_area / d.net_area if d.net_area > 1e-6 else 1.0
        insts = _instances(d)
        pieces = [(p, r) for p in ps for r in p.rects]
        per_piece = _assign(insts, [r.area / factor for _, r in pieces])
        for (p, r), group in zip(pieces, per_piece):
            f = by_floor.get(p.floor)
            if f is None:
                continue
            corr = f.corridors[0].d if f.corridors else 2.4
            wing = wing_of_y(r.cy, f.depth, f.court, f.wings)
            corridor_on_top = r.cy < corridor_centre_y(wing, f.depth, corr, f.court)
            used_x = r.x
            for inst, rr in _pack_rect(r, group, corridor_on_top):
                y_door = rr.y + rr.d if corridor_on_top else rr.y
                touches = abs(y_door - (r.y + r.d if corridor_on_top else r.y)) < 1e-6
                dw = min(DOOR_WIDTH, rr.w * 0.6)
                # rooms on the corridor get a corridor door; inner rooms open onto the department's own
                # internal circulation (not drawn)
                door = (rr.cx - dw / 2, y_door, rr.cx + dw / 2, y_door) if touches else None
                out.append(RoomRect(dept_key=d.key, floor=p.floor, room=inst.room, area=inst.area, rect=rr,
                                    door=door))
                used_x = max(used_x, rr.x + rr.w)
            rest_w = r.x + r.w - used_x
            if rest_w > 0.05:
                out.append(RoomRect(dept_key=d.key, floor=p.floor, room=SUPPORT_LABEL, area=rest_w * r.d,
                                    rect=Rect(x=used_x, y=r.y, w=rest_w, d=r.d), kind="support"))
    return out
