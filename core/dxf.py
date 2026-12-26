"""DXF export (AutoCAD-readable, units = metres): site plan + one plan per floor.

Schematic programming drawings on named layers, not construction drawings:

  A-SITE, A-SITE-ROAD, A-SITE-PARKING, A-SITE-LANDSCAPE, A-SITE-YARD, A-SITE-LOX
  A-CORR, A-CORE, A-DEPT (department outlines), A-ROOM, A-SUPPORT, A-DOOR,
  A-TEXT, A-DIM, A-ENTRANCE, A-FLOW-<route>, M-GAS-ZVB, M-GAS-RISER

The site plan sits at the origin; floor plans are placed to its right, one
above the other (basement at the bottom), each with a title.
"""
from __future__ import annotations

import io
from typing import Any

from .models import Rect, Result
from .rooms import short_room_name

# AutoCAD colour index per layer
LAYERS: dict[str, int] = {
    "A-SITE": 3, "A-SITE-ROAD": 8, "A-SITE-PARKING": 9, "A-SITE-LANDSCAPE": 82, "A-SITE-YARD": 33, "A-SITE-LOX": 4,
    "A-CORR": 253, "A-CORE": 250, "A-DEPT": 7, "A-ROOM": 140, "A-SUPPORT": 254, "A-DOOR": 1, "A-TEXT": 7,
    "A-DIM": 2, "A-ENTRANCE": 1, "M-GAS-ZVB": 2, "M-GAS-RISER": 6,
}


def _hex_to_aci(hex_color: str) -> int:
    """Nearest of a few AutoCAD colour indexes (for route layers)."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return _nearest_aci(r, g, b)


_ACI = {1: (255, 0, 0), 2: (255, 255, 0), 3: (0, 255, 0), 4: (0, 255, 255), 5: (0, 0, 255), 6: (255, 0, 255),
        30: (255, 127, 0), 40: (255, 191, 0), 140: (0, 127, 255), 150: (0, 63, 255), 200: (127, 0, 255),
        210: (191, 0, 255), 8: (128, 128, 128), 34: (127, 63, 0)}


def _nearest_aci(r: int, g: int, b: int) -> int:
    return min(_ACI, key=lambda k: sum((a - c) ** 2 for a, c in zip(_ACI[k], (r, g, b))))


def to_dxf(res: Result) -> bytes:
    """Build the DXF drawing and return it as bytes."""
    import ezdxf
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.M
    for name, col in LAYERS.items():
        doc.layers.add(name, color=col)
    for fp in res.flows:
        doc.layers.add(f"A-FLOW-{fp.key.upper()}", color=_hex_to_aci(fp.color))
    msp = doc.modelspace()
    names = {d.key: d.name for d in res.departments}

    def rect(r: Rect, layer: str, dx: float = 0.0, dy: float = 0.0) -> None:
        msp.add_lwpolyline([(dx + r.x, dy + r.y), (dx + r.x + r.w, dy + r.y), (dx + r.x + r.w, dy + r.y + r.d),
                            (dx + r.x, dy + r.y + r.d)], close=True, dxfattribs={"layer": layer})

    def text(s: str, x: float, y: float, h: float, layer: str = "A-TEXT", rot: float = 0.0) -> None:
        t = msp.add_text(s, height=h, dxfattribs={"layer": layer, "rotation": rot})
        t.set_placement((x, y), align=TextEntityAlignment.MIDDLE_CENTER)

    def dim(p1: tuple[float, float], p2: tuple[float, float], base: tuple[float, float], angle: float = 0) -> None:
        d = msp.add_linear_dim(base=base, p1=p1, p2=p2, angle=angle, dxfattribs={"layer": "A-DIM"},
                               override={"dimtxt": 1.2, "dimasz": 0.8, "dimdec": 1})
        d.render()

    # --- site ------------------------------------------------------------------
    s = res.site
    if s is not None:
        rect(Rect(x=0, y=0, w=s.width, d=s.depth), "A-SITE")
        layer_of = {"road": "A-SITE-ROAD", "parking": "A-SITE-PARKING", "landscape": "A-SITE-LANDSCAPE",
                    "yard": "A-SITE-YARD", "building": "A-DEPT"}
        for z in s.zones:
            rect(z.rect, layer_of.get(z.kind, "A-SITE"))
            if z.kind != "road" and z.rect.w > 8 and z.rect.d > 4:
                text(z.name, z.rect.cx, z.rect.cy if z.kind != "building" else z.rect.y + z.rect.d + 2.5, 1.6)
        if s.lox_tank is not None:
            t = s.lox_tank
            rect(t, "A-SITE-LOX")
            msp.add_circle((t.cx, t.cy), radius=min(t.w, t.d) * 0.25, dxfattribs={"layer": "A-SITE-LOX"})
            text("LOX", t.cx, t.cy, 1.0, "A-SITE-LOX")
        for e in s.entrances:
            x, y = s.origin_x + e.x, s.origin_y + e.y
            msp.add_line((x + e.dx * 10, y + e.dy * 10), (x, y), dxfattribs={"layer": "A-ENTRANCE"})
            text(e.name.split(" (")[0], x + e.dx * 12, y + e.dy * 12, 1.2, "A-ENTRANCE")
        text(f"SITE PLAN — land {res.inputs.land_area_m2:,.0f} m2 (square assumed)", s.width / 2, s.depth + 8, 3.0)
        text("STREET", s.width / 2, -4, 2.0)
        dim((0, 0), (s.width, 0), (0, -10))
    x0 = (s.width if s else 0) + 40

    # --- floors ----------------------------------------------------------------
    y = 0.0
    for f in sorted(res.floors, key=lambda f: f.index):
        dx, dy = x0, y
        for c in list(f.corridors) + list(f.links):
            rect(c, "A-CORR", dx, dy)
        for c in f.cores:
            rect(c.rect, "A-CORE", dx, dy)
            if c.has_lifts:
                r = c.rect
                msp.add_line((dx + r.x, dy + r.y), (dx + r.x + r.w, dy + r.y + r.d), dxfattribs={"layer": "A-CORE"})
                msp.add_line((dx + r.x, dy + r.y + r.d), (dx + r.x + r.w, dy + r.y), dxfattribs={"layer": "A-CORE"})
            text("LIFTS" if c.has_lifts else "STAIR", dx + c.rect.cx, dy + c.rect.cy, 0.8)
        for p in res.placements:
            if p.floor != f.index:
                continue
            for r in p.rects:
                rect(r, "A-DEPT", dx, dy)
            if p.rects:
                big = max(p.rects, key=lambda r: r.area)
                text(f"{names.get(p.dept_key, p.dept_key).upper()} {p.area:,.0f} m2", dx + big.x + big.w / 2,
                     dy + big.y + big.d - 1.0, 0.9)
        for rm in res.rooms:
            if rm.floor != f.index:
                continue
            rect(rm.rect, "A-SUPPORT" if rm.kind == "support" else "A-ROOM", dx, dy)
            if rm.kind == "room" and rm.rect.w >= 3.0 and rm.rect.d >= 2.5:
                text(short_room_name(rm.room)[:20], dx + rm.rect.cx, dy + rm.rect.cy + 0.35, 0.45,
                     rot=0 if rm.rect.w >= rm.rect.d else 90)
                text(f"{rm.area:,.1f} m2", dx + rm.rect.cx, dy + rm.rect.cy - 0.45, 0.4,
                     rot=0 if rm.rect.w >= rm.rect.d else 90)
            if rm.door:
                x1, y1, x2, y2 = rm.door
                msp.add_line((dx + x1, dy + y1), (dx + x2, dy + y2), dxfattribs={"layer": "A-DOOR",
                                                                                   "lineweight": 50})
        for fp in res.flows:
            for sg in fp.segments:
                if sg.floor == f.index and len(sg.xs) > 1:
                    msp.add_lwpolyline([(dx + a, dy + b) for a, b in zip(sg.xs, sg.ys)],
                                       dxfattribs={"layer": f"A-FLOW-{fp.key.upper()}"})
        if res.gases:
            for row in res.gases.rows:
                if row.floor != f.index:
                    continue
                ps = [p for p in res.placements if p.dept_key == row.dept_key and p.floor == f.index and p.rects]
                if ps:
                    r = max(ps[0].rects, key=lambda r: r.area)
                    msp.add_circle((dx + r.x + 1.5, dy + r.cy), radius=0.5, dxfattribs={"layer": "M-GAS-ZVB"})
                    text("ZVB", dx + r.x + 1.5, dy + r.cy - 1.0, 0.4, "M-GAS-ZVB")
            for _, rx, ry in res.gases.riser_points:
                msp.add_circle((dx + rx, dy + ry), radius=0.4, dxfattribs={"layer": "M-GAS-RISER"})
        if f.index == 0 and s is not None:
            for e in s.entrances:
                msp.add_line((dx + e.x + e.dx * 8, dy + e.y + e.dy * 8), (dx + e.x, dy + e.y),
                             dxfattribs={"layer": "A-ENTRANCE"})
                text(e.name.split(" (")[0], dx + e.x + e.dx * 10, dy + e.y + e.dy * 10, 0.9, "A-ENTRANCE")
        text(f"{f.name.upper()} ({f.area:,.0f} m2) — level {f.elevation:+.2f} m", dx + f.width / 2,
             dy + f.bounding_depth + 5, 2.0)
        dim((dx, dy), (dx + f.width, dy), (dx, dy - 5))
        dim((dx + f.width, dy), (dx + f.width, dy + f.bounding_depth), (dx + f.width + 5, dy), angle=90)
        y += f.bounding_depth + 30

    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def dxf_layers(res: Result) -> list[dict[str, Any]]:
    """Layer list for the UI / report."""
    out = [{"Layer": k, "Contents": v} for k, v in (
        ("A-SITE*", "site boundary, road, parking, landscape, service yard, LOX compound"),
        ("A-DEPT", "department outlines with names and areas"), ("A-ROOM", "rooms (with name and m²)"),
        ("A-SUPPORT", "department support & internal circulation"), ("A-DOOR", "doors to the main corridor"),
        ("A-CORR / A-CORE", "corridors, bridge links, lift and stair cores"), ("A-ENTRANCE", "entrances"),
        ("A-DIM", "overall dimensions"), ("M-GAS-ZVB / M-GAS-RISER", "zone valve boxes and gas risers"))]
    out += [{"Layer": f"A-FLOW-{fp.key.upper()}", "Contents": f"route: {fp.name}"} for fp in res.flows]
    return out
