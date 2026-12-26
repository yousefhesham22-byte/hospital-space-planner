"""Schematic site plan: building position, access road, parking, landscape,
service yard, building entrances and the liquid-oxygen (LOX) tank compound.

Site coordinates: x along the street, y = 0 on the street boundary. The site
is drawn as a square of side √land (the same assumption as the massing); if
the plate is longer than that, the drawing grows to hold it.

The LOX compound is placed in a back corner of the site and its distances to
the building, parking, roads and the main entrance are checked against the
Egyptian-code setbacks (P2 p.153, cl. 1/2/7/3).
"""
from __future__ import annotations

import math
from typing import Optional

from .layout import corridor_centre_y, wing_of_y, wing_offset
from .models import (Department, Entrance, Floor, Inputs, MassingResult, ParkingResult, Placement, Rect,
                     SetbackCheck, SitePlan, SiteZone, Standards)

A = "planning_assumptions."
C = "egyptian_code."
SERVICE_KEYS = ("stores", "kitchen", "laundry", "maintenance")


# ---------------------------------------------------------------------------
# Entrances on the ground-floor facade
# ---------------------------------------------------------------------------
def _facade_point(r: Rect, f: Floor, prefer_side: bool = False) -> tuple[float, float, float, float]:
    """Point on the outer wall nearest to a ground-floor rectangle and its outward direction."""
    corr = f.corridors[0].d if f.corridors else 2.4
    k = wing_of_y(r.cy, f.depth, f.court, f.wings)
    y0 = wing_offset(k, f.depth, f.court)
    in_front = r.cy < corridor_centre_y(k, f.depth, corr, f.court)
    side_left, side_right = r.x <= 1e-6, r.x + r.w >= f.width - 1e-6
    if prefer_side and (side_left or side_right):
        return (0.0, r.cy, -1.0, 0.0) if side_left else (f.width, r.cy, 1.0, 0.0)
    if k == 0 and in_front:
        return r.cx, 0.0, 0.0, -1.0
    if k == f.wings - 1 and not in_front:
        return r.cx, y0 + f.depth, 0.0, 1.0
    if side_left or side_right:
        return (0.0, r.cy, -1.0, 0.0) if side_left else (f.width, r.cy, 1.0, 0.0)
    cy = corridor_centre_y(k, f.depth, corr, f.court)
    return (0.0, cy, -1.0, 0.0) if r.cx < f.width / 2 else (f.width, cy, 1.0, 0.0)


def _main_rect(key: str, placements: list[Placement], floor: int = 0) -> Optional[Rect]:
    rects = [r for p in placements if p.dept_key == key and p.floor == floor for r in p.rects]
    return max(rects, key=lambda r: r.area) if rects else None


def entrances(floors: list[Floor], placements: list[Placement]) -> list[Entrance]:
    """Main, ambulance, service and morgue entrances on the ground floor."""
    gf = next((f for f in floors if f.index == 0), None)
    if gf is None:
        return []
    out: list[Entrance] = []
    r = _main_rect("lobby_public", placements)
    if r:
        x, y, dx, dy = _facade_point(r, gf)
        out.append(Entrance(key="main", name="Main entrance (patients & visitors)", x=x, y=y, dx=dx, dy=dy,
                            dept_key="lobby_public"))
    r = _main_rect("emergency", placements)
    if r:
        x, y, dx, dy = _facade_point(r, gf, prefer_side=True)
        out.append(Entrance(key="ambulance", name="Ambulance & emergency entrance", x=x, y=y, dx=dx, dy=dy,
                            dept_key="emergency"))
    svc = next((k for k in SERVICE_KEYS if _main_rect(k, placements)), None)
    if svc:
        x, y, dx, dy = _facade_point(_main_rect(svc, placements), gf)  # type: ignore[arg-type]
        out.append(Entrance(key="service", name="Service & staff entrance", x=x, y=y, dx=dx, dy=dy, dept_key=svc))
    else:  # all services below ground: service entrance at the back, by the last wing's lift core
        core = next((c for c in gf.cores if c.has_lifts and c.wing == gf.wings - 1), None)
        x = core.rect.cx if core else gf.width / 2
        out.append(Entrance(key="service", name="Service & staff entrance (service lift to basement)", x=x,
                            y=gf.bounding_depth, dx=0.0, dy=1.0))
    r = _main_rect("morgue", placements)
    if r:
        x, y, dx, dy = _facade_point(r, gf)
        out.append(Entrance(key="morgue", name="Morgue exit (discreet, separate)", x=x, y=y, dx=dx, dy=dy,
                            dept_key="morgue"))
    return out


# ---------------------------------------------------------------------------
# Site plan
# ---------------------------------------------------------------------------
def _dist_rect_rect(a: Rect, b: Rect) -> float:
    dx = max(b.x - (a.x + a.w), a.x - (b.x + b.w), 0.0)
    dy = max(b.y - (a.y + a.d), a.y - (b.y + b.d), 0.0)
    return math.hypot(dx, dy)


def _dist_rect_point(a: Rect, x: float, y: float) -> float:
    dx = max(a.x - x, x - (a.x + a.w), 0.0)
    dy = max(a.y - y, y - (a.y + a.d), 0.0)
    return math.hypot(dx, dy)


def plan_site(inputs: Inputs, m: MassingResult, park: ParkingResult, floors: list[Floor],
              placements: list[Placement], departments: list[Department], std: Standards,
              lox_compound: float = 6.0) -> SitePlan:
    """Lay out the site around the building and check the LOX tank setbacks."""
    side = math.sqrt(inputs.land_area_m2)
    setback = std.f(A + "site_front_setback")
    road = std.f(A + "site_internal_road_width")
    width = max(side, m.plate_length + 2 * (setback + road))
    depth = max(side, m.bounding_depth + 2 * (setback + road))
    ox = (width - m.plate_length) / 2.0
    oy = max(setback + road, (depth - m.bounding_depth) / 2.0)
    bx0, by0, bx1, by1 = ox, oy, ox + m.plate_length, oy + m.bounding_depth
    building = Rect(x=bx0, y=by0, w=m.plate_length, d=m.bounding_depth)
    zones: list[SiteZone] = [SiteZone(kind="building", name="Building footprint", rect=building)]

    # access road ring around the building
    ring = Rect(x=bx0 - road, y=by0 - road, w=m.plate_length + 2 * road, d=m.bounding_depth + 2 * road)
    zones.append(SiteZone(kind="road", name="Access road (ambulance, fire, service)", rect=ring))

    # parking: front band first (between the street and the road ring), rest at the back
    need = park.surface_parking_area
    front_d = max(ring.y - setback * 0.5, 0.0)
    back_y = ring.y + ring.d
    back_d = max(depth - back_y, 0.0)
    if need > 0 and front_d > 1.0:
        d = min(front_d, need / width)
        zones.append(SiteZone(kind="parking", name="Surface parking (front)",
                              rect=Rect(x=0.0, y=ring.y - d, w=width, d=d)))
        need -= d * width
    tank: Optional[Rect] = None
    # LOX compound in the back corner opposite the main entrance side, 3 m inside the boundary
    edge = 3.0
    if back_d >= lox_compound + edge:
        tank = Rect(x=width - edge - lox_compound, y=depth - edge - lox_compound, w=lox_compound, d=lox_compound)
    else:  # no back zone: side of the building
        tank = Rect(x=width - edge - lox_compound, y=max(ring.y, depth / 2 - lox_compound / 2), w=lox_compound,
                    d=lox_compound)
    yard_area = std.f(A + "service_yard_area")
    if back_d > 2.0:
        yd = min(back_d - 0.5, max(yard_area / max(m.plate_length * 0.4, 1.0), 6.0))
        yard = Rect(x=bx0 + m.plate_length * 0.55, y=back_y, w=min(m.plate_length * 0.4, yard_area / yd), d=yd)
        zones.append(SiteZone(kind="yard", name="Service yard (deliveries, waste)", rect=yard))
    if need > 1.0 and back_d > 1.0:
        x_lim = (tank.x - 15.0) if tank else width  # keep well clear of the LOX compound
        w = max(min(x_lim, width), 1.0)
        d = min(back_d, need / w)
        zones.append(SiteZone(kind="parking", name="Surface parking (back)", rect=Rect(x=0.0, y=depth - d, w=w, d=d)))
        need -= w * d
    # landscape: the side strips beside the road ring
    left_w = ring.x
    if left_w > 1.0:
        zones.append(SiteZone(kind="landscape", name="Landscape", rect=Rect(x=0.0, y=ring.y, w=left_w, d=ring.d)))
        zones.append(SiteZone(kind="landscape", name="Landscape",
                              rect=Rect(x=ring.x + ring.w, y=ring.y, w=width - ring.x - ring.w, d=ring.d)))

    ents = entrances(floors, placements)
    checks: list[SetbackCheck] = []
    key = C + "medical_gases.lox_tank_setbacks"
    if tank is not None and key in std.items:
        sb = std.v(key)
        src = std.item(key).reference()
        parking_rects = [z.rect for z in zones if z.kind == "parking"]
        main = next((e for e in ents if e.key == "main"), None)
        feats: list[tuple[str, float, float]] = [
            ("Building wall", float(sb.get("buildings", 0)), _dist_rect_rect(tank, building)),
            ("Wall openings (doors / windows)", float(sb.get("openings", 0)), _dist_rect_rect(tank, building)),
            ("Roads (access road ring / street)", float(sb.get("roads", 0)),
             min(_dist_rect_rect(tank, ring), tank.y)),
            ("Parking", float(sb.get("parking", 0)),
             min((_dist_rect_rect(tank, p) for p in parking_rects), default=999.0)),
        ]
        if main is not None:
            feats.append(("Public gathering (main entrance)", float(sb.get("gatherings", 0)),
                          _dist_rect_point(tank, ox + main.x, oy + main.y)))
        for name, req, got in feats:
            checks.append(SetbackCheck(feature=name, required_m=req, provided_m=round(got, 2), ok=got + 1e-6 >= req,
                                       source=src))
    return SitePlan(width=width, depth=depth, origin_x=ox, origin_y=oy, zones=zones, entrances=ents,
                    lox_tank=tank, lox_checks=checks)
