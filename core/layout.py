"""Deterministic strip packing of departments on each floor plate.

A floor plate is one or more parallel wings. Each wing is a rectangle
L × D (D ≤ the daylight depth for wards), with a main corridor of the code
width along its length. The two strips either side of the corridor hold the
departments; the vertical cores sit in the back strip at even spacing so that
no point is more than the code distance from a stair. Wings are separated by
light courts. With one wing the plate is the single rectangle of the brief.

Departments are laid out wing by wing: front strip (left to right), then the
back strip between the cores, so the back-of-house departments listed last
end up at the back. Every department receives one or more rectangles whose
total area equals its allocated area exactly.
"""
from __future__ import annotations

from .models import CoreBlock, CoreResult, Placement, Rect

EPS = 1e-9


def strip_depth(wing_depth: float, corridor: float) -> float:
    """Depth of each of the two department strips of a wing."""
    return max((wing_depth - corridor) / 2.0, 0.5)


def wing_offset(k: int, wing_depth: float, court: float) -> float:
    """y origin of wing *k*."""
    return k * (wing_depth + court)


def core_blocks(cores: CoreResult, length: float, depth: float, corridor: float, court: float) -> list[CoreBlock]:
    """Place each wing's cores in its back strip, evenly spaced along the length."""
    s = strip_depth(depth, corridor)
    blocks: list[CoreBlock] = []
    for wk, areas in enumerate(cores.core_areas_by_wing):
        y = wing_offset(wk, depth, court) + s + corridor
        n = len(areas)
        widths = [a / s for a in areas]
        xs: list[float] = []
        for k, w in enumerate(widths):
            if n == 1:
                x = (length - w) / 2.0
            elif k == 0:
                x = 0.0
            elif k == n - 1:
                x = length - w
            else:
                x = k * length / (n - 1) - w / 2.0
            if xs and x < xs[-1] + widths[k - 1]:
                x = xs[-1] + widths[k - 1]
            xs.append(x)
        main = n // 2
        for k, (x, w) in enumerate(zip(xs, widths)):
            parts = ["escape stair", "MEP risers"]
            if k == main:
                parts.insert(0, "lifts + lobbies")
            if wk == 0 and k == 0 and n > 1 and cores.lifts.firefighter:
                parts.insert(0, "firefighters' lift (separate shaft)")
            name = f"Core {k + 1}" if cores.wings == 1 else f"Core W{wk + 1}-{k + 1}"
            blocks.append(CoreBlock(name=name, area=areas[k], contents=", ".join(parts),
                                    rect=Rect(x=x, y=y, w=w, d=s), wing=wk, has_lifts=(k == main)))
    return blocks


def segments(length: float, depth: float, corridor: float, court: float, wings: int,
             blocks: list[CoreBlock]) -> list[tuple[float, float, float, float]]:
    """Free segments (x0, x1, y0, d) in fill order: per wing, front strip then back strip between cores."""
    s = strip_depth(depth, corridor)
    segs: list[tuple[float, float, float, float]] = []
    for wk in range(wings):
        y0 = wing_offset(wk, depth, court)
        segs.append((0.0, length, y0, s))
        yb = y0 + s + corridor
        x = 0.0
        for b in sorted((b for b in blocks if abs(b.rect.y - yb) < 1e-6), key=lambda b: b.rect.x):
            if b.rect.x > x + EPS:
                segs.append((x, b.rect.x, yb, s))
            x = max(x, b.rect.x + b.rect.w)
        if length > x + EPS:
            segs.append((x, length, yb, s))
    return segs


def corridor_rects(length: float, depth: float, corridor: float, court: float, wings: int) -> list[Rect]:
    """Main corridor of each wing."""
    s = strip_depth(depth, corridor)
    return [Rect(x=0.0, y=wing_offset(k, depth, court) + s, w=length, d=corridor) for k in range(wings)]


def corridor_centre_y(wing: int, depth: float, corridor: float, court: float) -> float:
    """y of the centre line of a wing's main corridor."""
    return wing_offset(wing, depth, court) + strip_depth(depth, corridor) + corridor / 2.0


def wing_of_y(y: float, depth: float, court: float, wings: int) -> int:
    """Wing index that contains the plate coordinate *y*."""
    k = int(y // (depth + court)) if depth + court > 0 else 0
    return max(0, min(wings - 1, k))


def link_rects(blocks: list[CoreBlock], depth: float, corridor: float, court: float, wings: int,
               width: float) -> list[Rect]:
    """Bridge corridors across each light court, at the lift core, linking wing k to wing k+1."""
    out: list[Rect] = []
    for k in range(wings - 1):
        main = next((b for b in blocks if b.wing == k and b.has_lifts), None)
        if main is None:
            continue
        x = main.rect.cx - width / 2.0
        y0 = corridor_centre_y(k, depth, corridor, court)
        y1 = corridor_centre_y(k + 1, depth, corridor, court)
        out.append(Rect(x=x, y=y0, w=width, d=y1 - y0))
    return out


def layout_floor(placements: list[Placement], length: float, depth: float, corridor: float, court: float,
                 wings: int, blocks: list[CoreBlock]) -> list[Rect]:
    """Fill rectangles into each placement of one floor (in list order); return corridor rects.

    Areas are exact. If the strips run out (only with inconsistent inputs) the
    remainder is drawn beyond the plate end so it stays visible.
    """
    segs = segments(length, depth, corridor, court, wings, blocks)
    si = 0
    cursor = segs[0][0] if segs else 0.0
    for p in placements:
        p.rects = []
        left = p.area
        while left > 1e-6:
            if si >= len(segs):
                _, x1, y0, d = segs[-1]
                p.rects.append(Rect(x=x1, y=y0, w=left / d, d=d))
                break
            x0, x1, y0, d = segs[si]
            avail = x1 - cursor
            need = left / d
            if need <= avail + 1e-9:
                p.rects.append(Rect(x=cursor, y=y0, w=need, d=d))
                cursor += need
                left = 0.0
            else:
                if avail > 1e-6:
                    p.rects.append(Rect(x=cursor, y=y0, w=avail, d=d))
                    left -= avail * d
                si += 1
                if si < len(segs):
                    cursor = segs[si][0]
    return corridor_rects(length, depth, corridor, court, wings)


def free_rects(placements: list[Placement], length: float, depth: float, corridor: float, court: float,
               wings: int, blocks: list[CoreBlock]) -> list[Rect]:
    """Parts of the strips not used by departments or cores (circulation, structure, spare)."""
    used = [r for p in placements for r in p.rects]
    out: list[Rect] = []
    for x0, x1, y0, d in segments(length, depth, corridor, court, wings, blocks):
        rs = sorted((r for r in used if abs(r.y - y0) < 1e-6 and x0 - 1e-6 <= r.x < x1 - 1e-6), key=lambda r: r.x)
        x = x0
        for r in rs:
            if r.x > x + 1e-6:
                out.append(Rect(x=x, y=y0, w=r.x - x, d=d))
            x = max(x, r.x + r.w)
        if x1 > x + 1e-6:
            out.append(Rect(x=x, y=y0, w=x1 - x, d=d))
    return out
