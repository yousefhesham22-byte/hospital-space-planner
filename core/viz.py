"""Plotly figure builders. Every function returns a figure; nothing is displayed here.

Coordinates: plan figures use plate coordinates (x along the plate from the
left end, y = 0 on the front facade that faces the street). Site and 3D
figures use site coordinates (plate + site origin).
"""
from __future__ import annotations

import math
from typing import Iterable, Optional

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .layout import free_rects
from .models import Floor, FlowPath, Rect, Result
from .rooms import short_room_name

GROUP_COLORS: dict[str, str] = {
    "Emergency": "#e4572e",
    "Radiology": "#7b5ea7",
    "Lobby & public": "#e0b341",
    "Outpatients": "#4c9bd6",
    "Pharmacy": "#59b38a",
    "Admin & records": "#8d8680",
    "Services": "#b08968",
    "Morgue": "#5c5c5c",
    "Operating theatres": "#c0392b",
    "CSSD": "#d98880",
    "ICU": "#8e44ad",
    "Cath lab": "#e67e22",
    "Laboratory": "#16a085",
    "Maternity": "#e91e63",
    "NICU": "#f06292",
    "Staff facilities": "#cfa36b",
    "MEP plant": "#7f8c8d",
    "In-patient wards": "#2e86c1",
    "Burns unit": "#f39c12",
    "Paediatrics": "#27ae60",
}
CORE_COLOR = "#5f6368"
CORRIDOR_COLOR = "#e3e6e8"
FREE_COLOR = "#f7f8f9"
SITE_COLORS = {"road": "#cfd2d4", "parking": "#b0bec5", "landscape": "#c5e1a5", "yard": "#d7ccc8",
               "building": "#90a4ae"}
FONT = dict(family="Segoe UI, Helvetica, Arial, sans-serif", size=12)


def group_color(group: str) -> str:
    """Colour of a department group (same on every page)."""
    return GROUP_COLORS.get(group, "#95a5a6")


def floor_label(i: int) -> str:
    """Short floor label: GF, F1, B1 …"""
    return "GF" if i == 0 else (f"B{-i}" if i < 0 else f"F{i}")


def _mix(hex_color: str, t: float) -> str:
    """Blend a colour towards white (t = 0 keeps it, 1 = white)."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return "#{:02x}{:02x}{:02x}".format(*(int(c + (255 - c) * t) for c in (r, g, b)))


def _shade(hex_color: str, factor: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, int(c * factor))) for c in (r, g, b)))


def _base_layout(fig: go.Figure, title: str = "", height: int = 420) -> go.Figure:
    fig.update_layout(title=dict(text=title, x=0.01, font=dict(size=15)), font=FONT, height=height,
                      margin=dict(l=10, r=10, t=45 if title else 10, b=10), plot_bgcolor="white",
                      paper_bgcolor="white", legend=dict(orientation="h", y=-0.12))
    return fig


def _poly(rects: Iterable[Rect]) -> tuple[list[Optional[float]], list[Optional[float]]]:
    """Closed outlines of several rectangles in one trace (None-separated)."""
    xs: list[Optional[float]] = []
    ys: list[Optional[float]] = []
    for r in rects:
        xs += [r.x, r.x + r.w, r.x + r.w, r.x, r.x, None]
        ys += [r.y, r.y, r.y + r.d, r.y + r.d, r.y, None]
    return xs, ys


def _fill(rects: list[Rect], color: str, name: str, group: str, showlegend: bool, line: str = "white",
          width: float = 1.0, hover: Optional[str] = None, opacity: float = 1.0) -> go.Scatter:
    xs, ys = _poly(rects)
    return go.Scatter(x=xs, y=ys, fill="toself", mode="lines", fillcolor=color, opacity=opacity,
                      line=dict(color=line, width=width), name=name, legendgroup=group, showlegend=showlegend,
                      hoveron="fills" if hover else None, text=hover, hoverinfo="text" if hover else "skip")


def _corridor(floor: Floor) -> float:
    return floor.corridors[0].d if floor.corridors else 2.4


# ---------------------------------------------------------------------------
# Data tab charts
# ---------------------------------------------------------------------------
def area_by_department(res: Result) -> go.Figure:
    """Horizontal bars: gross area per department, coloured by group."""
    depts = sorted(res.departments, key=lambda d: d.gross_area)
    fig = go.Figure(go.Bar(
        x=[d.gross_area for d in depts], y=[d.name for d in depts], orientation="h",
        marker_color=[group_color(d.group) for d in depts],
        hovertemplate="%{y}<br>%{x:,.0f} m² gross<extra></extra>"))
    fig.update_xaxes(title="Gross area (m²)", gridcolor="#eee")
    return _base_layout(fig, "Area by department (gross)", height=max(380, 18 * len(depts) + 80))


def area_by_floor(res: Result) -> go.Figure:
    """Stacked bars per floor: departments by group + cores + circulation + free."""
    floors = res.floors
    xs = [floor_label(f.index) for f in floors]
    by_key = {d.key: d for d in res.departments}
    groups: dict[str, list[float]] = {}
    for fi, f in enumerate(floors):
        for p in res.placements:
            if p.floor == f.index:
                g = by_key[p.dept_key].group
                groups.setdefault(g, [0.0] * len(floors))[fi] += p.area
    fig = go.Figure()
    for g, vals in groups.items():
        fig.add_bar(x=xs, y=vals, name=g, marker_color=group_color(g),
                    hovertemplate=f"{g}<br>%{{x}}: %{{y:,.0f}} m²<extra></extra>")
    fig.add_bar(x=xs, y=[f.core_area for f in floors], name="Cores", marker_color=CORE_COLOR)
    fig.add_bar(x=xs, y=[f.circulation_area for f in floors], name="Circulation & structure",
                marker_color=CORRIDOR_COLOR)
    fig.add_bar(x=xs, y=[max(f.free_area, 0) for f in floors], name="Free", marker_color="#eef2f3",
                marker_line=dict(color="#bbb", width=1))
    fig.update_layout(barmode="stack")
    fig.update_yaxes(title="m²", gridcolor="#eee")
    fig = _base_layout(fig, "Area by floor", height=440)
    fig.update_layout(legend=dict(orientation="v", y=1, x=1.02, font=dict(size=10)))
    return fig


def bed_mix_donut(res: Result) -> go.Figure:
    """Donut of the bed mix (+ NICU cots shown separately)."""
    b = res.beds
    labels, vals, cols = [], [], []
    for lab, v, g in (("General in-patient", b.general, "In-patient wards"), ("Burns", b.burns, "Burns unit"),
                      ("ICU", b.icu, "ICU"), ("Maternity / post-natal", b.maternity, "Maternity"),
                      ("Paediatric", b.paediatric, "Paediatrics")):
        if v:
            labels.append(lab)
            vals.append(v)
            cols.append(group_color(g))
    fig = go.Figure(go.Pie(labels=labels, values=vals, hole=0.55, marker_colors=cols, sort=False,
                           textinfo="label+value", hovertemplate="%{label}: %{value} beds (%{percent})<extra></extra>"))
    fig.update_layout(annotations=[dict(text=f"{b.total_beds}<br>beds" + (f"<br>+{b.nicu_cots} NICU cots"
                                                                          if b.nicu_cots else ""),
                                        showarrow=False, font=dict(size=14))])
    return _base_layout(fig, "Bed mix", height=380)


def travel_chart(res: Result) -> go.Figure:
    """Travel time of every movement route (horizontal walk + lift)."""
    flows = sorted(res.flows, key=lambda f: f.time_min)
    fig = go.Figure(go.Bar(x=[f.time_min for f in flows], y=[f.name for f in flows], orientation="h",
                           marker_color=[f.color for f in flows],
                           customdata=[[f.horizontal_m, f.lift_rides] for f in flows],
                           hovertemplate="%{y}<br>%{x:.1f} min · %{customdata[0]:,.0f} m walk · "
                                         "%{customdata[1]} lift ride(s)<extra></extra>"))
    fig.update_xaxes(title="Travel time (min, stretcher speed + lift)", gridcolor="#eee")
    return _base_layout(fig, "Travel time per route", height=max(300, 30 * len(flows) + 90))


# ---------------------------------------------------------------------------
# 2D plan
# ---------------------------------------------------------------------------
def _flow_offset(i: int, n: int, step: float = 0.32) -> float:
    return (i - (n - 1) / 2.0) * step


def _arrow_points(xs: list[float], ys: list[float], every: float = 18.0
                  ) -> tuple[list[float], list[float], list[float]]:
    """Arrow-head positions and angles along a polyline (one per ~`every` m, at least one per edge > 4 m)."""
    ax, ay, ang = [], [], []
    for i in range(len(xs) - 1):
        dx, dy = xs[i + 1] - xs[i], ys[i + 1] - ys[i]
        L = math.hypot(dx, dy)
        if L < 4.0:
            continue
        n = max(1, int(L // every))
        for k in range(n):
            t = (k + 0.5) / n
            ax.append(xs[i] + dx * t)
            ay.append(ys[i] + dy * t)
            ang.append(math.degrees(math.atan2(dx, dy)))
    return ax, ay, ang


def _flow_traces(flows: list[FlowPath], floor_index: Optional[int], ox: float = 0.0, oy: float = 0.0,
                 width: float = 3.0) -> tuple[list[go.Scatter], list[dict]]:
    traces: list[go.Scatter] = []
    ann: list[dict] = []
    n = len(flows)
    for i, fp in enumerate(flows):
        off = _flow_offset(i, n)
        first = True
        for s in fp.segments:
            if floor_index is not None and s.floor != floor_index:
                continue
            xs = [ox + x + off for x in s.xs]
            ys = [oy + y + off for y in s.ys]
            traces.append(go.Scatter(x=xs, y=ys, mode="lines", line=dict(color=fp.color, width=width),
                                     name=fp.name, legendgroup="flow-" + fp.key, showlegend=first,
                                     hoverinfo="text", text=f"<b>{fp.name}</b><br>{fp.description}<br>"
                                                            f"{fp.horizontal_m:,.0f} m · {fp.time_min:.1f} min"))
            ax, ay, ang = _arrow_points(xs, ys)
            if ax:
                traces.append(go.Scatter(x=ax, y=ay, mode="markers", showlegend=False, legendgroup="flow-" + fp.key,
                                         marker=dict(symbol="arrow", size=11, angle=ang, color=fp.color,
                                                     line=dict(color="white", width=0.6)), hoverinfo="skip"))
            first = False
        for h in fp.hops:
            if floor_index is not None and floor_index not in (h.from_floor, h.to_floor):
                continue
            here_up = (floor_index == h.from_floor and h.to_floor > h.from_floor) or \
                      (floor_index == h.to_floor and h.from_floor > h.to_floor)
            other = h.to_floor if floor_index == h.from_floor else h.from_floor
            verb = "to" if floor_index == h.from_floor else "from"
            traces.append(go.Scatter(x=[ox + h.x + off], y=[oy + h.y + off], mode="markers",
                                     marker=dict(symbol="triangle-up" if here_up else "triangle-down", size=13,
                                                 color=fp.color, line=dict(color="white", width=1)),
                                     legendgroup="flow-" + fp.key, showlegend=False, hoverinfo="text",
                                     text=f"{fp.name}: {h.lift} {verb} {floor_label(other)}"))
    return traces, ann


def floor_plan(res: Result, floor_index: int, flows: Optional[Iterable[str]] = None, show_rooms: bool = True,
               room_labels: bool = True, gas_layer: bool = False, height: int = 620) -> go.Figure:
    """2D plan of one floor: departments with their rooms and doors, corridors, bridge links, cores with
    lift/stair symbols, entrances, movement routes, scale bar, north arrow and overall dimensions."""
    floor = next(f for f in res.floors if f.index == floor_index)
    by_key = {d.key: d for d in res.departments}
    placements = [p for p in res.placements if p.floor == floor.index]
    traces: list = []
    ann: list[dict] = []
    seen: set[str] = set()

    free = free_rects(placements, floor.width, floor.depth, _corridor(floor), floor.court, floor.wings, floor.cores)
    if free:
        traces.append(_fill(free, FREE_COLOR, "Unallocated (circulation / structure / spare)", "free", True,
                            line="#e5e8e8", hover="Unallocated: circulation, structure, spare"))
    corr = list(floor.corridors) + list(floor.links)
    if corr:
        traces.append(_fill(corr, CORRIDOR_COLOR, "Corridors & bridge links", "corridor", True, line="#c9ced1",
                            hover=f"Main corridor {_corridor(floor):.2f} m clear"))

    rooms = [r for r in res.rooms if r.floor == floor.index] if show_rooms else []
    for p in placements:
        d = by_key[p.dept_key]
        col = group_color(d.group)
        first = d.group not in seen
        seen.add(d.group)
        if rooms:
            mine = [r for r in rooms if r.dept_key == d.key]
            sup = [r.rect for r in mine if r.kind == "support"]
            rms = [r.rect for r in mine if r.kind != "support"]
            if sup:
                traces.append(_fill(sup, _mix(col, 0.78), d.group, d.group, False, line=_mix(col, 0.5), width=0.6))
            if rms:
                traces.append(_fill(rms, _mix(col, 0.45), d.group, d.group, first, line="white", width=1.2))
            traces.append(_fill(p.rects, "rgba(0,0,0,0)", d.group, d.group, False, line=_shade(col, 0.75), width=2.2))
        else:
            traces.append(_fill(p.rects, col, d.group, d.group, first, line="white", width=1.0))
        if p.rects:
            big = max(p.rects, key=lambda r: r.area)
            if big.w > 5:
                top = big.y + big.d - 0.4
                ann.append(dict(x=big.x + 0.5, y=top, xanchor="left", yanchor="top", showarrow=False,
                                text=f"<b>{d.name}</b> · {p.area:,.0f} m²" + (" (part)" if p.split else ""),
                                font=dict(size=10, color=_shade(col, 0.55)), bgcolor="rgba(255,255,255,0.78)",
                                borderpad=1))
    if rooms:
        # hover markers per room + labels on rooms big enough
        hx, hy, ht = [], [], []
        for r in rooms:
            if r.kind == "support":
                continue
            hx.append(r.rect.cx)
            hy.append(r.rect.cy)
            gas = ""
            if r.gases:
                gas = "<br>Gas outlets: " + ", ".join(f"{res.gases.gases.get(g, {}).get('short', g)} {n}"
                                                      for g, n in r.gases.items()) if res.gases else ""
            ht.append(f"<b>{r.room}</b><br>{by_key[r.dept_key].name}<br>{r.area:,.1f} m²{gas}")
            if room_labels and r.rect.w >= 3.6 and r.rect.d >= 3.0:
                ann.append(dict(x=r.rect.cx, y=r.rect.cy, showarrow=False, text=short_room_name(r.room)[:18],
                                font=dict(size=7.5, color="#333"), textangle=0 if r.rect.w >= r.rect.d else -90))
        traces.append(go.Scatter(x=hx, y=hy, mode="markers", marker=dict(size=6, opacity=0), hoverinfo="text",
                                 text=ht, showlegend=False))
        dx, dy = [], []
        for r in rooms:
            if r.door:
                x0, y0, x1, y1 = r.door
                dx += [x0, x1, None]
                dy += [y0, y1, None]
        if dx:
            traces.append(go.Scatter(x=dx, y=dy, mode="lines", line=dict(color="#263238", width=3.2),
                                     name="Doors", legendgroup="doors", showlegend=True, hoverinfo="skip"))

    # cores: lift shafts get an X, stair cores get treads
    lift_r = [c.rect for c in floor.cores if c.has_lifts]
    stair_r = [c.rect for c in floor.cores if not c.has_lifts]
    if floor.cores:
        cx_, cy_ = _poly([c.rect for c in floor.cores])
        traces.append(go.Scatter(x=cx_, y=cy_, fill="toself", mode="lines",
                                 fillcolor=CORE_COLOR, line=dict(color="#37474f", width=1), name="Cores (lifts / stairs)",
                                 legendgroup="cores", hoverinfo="skip"))
        mx, my = [], []
        for r in lift_r:
            mx += [r.x, r.x + r.w, None, r.x, r.x + r.w, None]
            my += [r.y, r.y + r.d, None, r.y + r.d, r.y, None]
        for r in stair_r:
            n = max(3, int(r.w / 0.9))
            for k in range(1, n):
                x = r.x + r.w * k / n
                mx += [x, x, None]
                my += [r.y + 0.2, r.y + r.d - 0.2, None]
        traces.append(go.Scatter(x=mx, y=my, mode="lines", line=dict(color="#cfd8dc", width=0.8), showlegend=False,
                                 hoverinfo="skip", legendgroup="cores"))
        traces.append(go.Scatter(x=[c.rect.cx for c in floor.cores], y=[c.rect.cy for c in floor.cores],
                                 mode="markers+text", marker=dict(size=6, opacity=0),
                                 text=["LIFTS" if c.has_lifts else "STAIR" for c in floor.cores],
                                 textfont=dict(size=8, color="white"), hoverinfo="text", showlegend=False,
                                 hovertext=[f"<b>{c.name}</b><br>{c.area:,.0f} m²<br>{c.contents}" for c in floor.cores]))

    # medical gases
    if gas_layer and res.gases:
        traces += _gas_plan_traces(res, floor)

    # routes
    sel = set(flows) if flows is not None else set()
    chosen = [fp for fp in res.flows if fp.key in sel]
    ft, fa = _flow_traces(chosen, floor.index)
    traces += ft
    ann += fa

    # entrances (ground floor)
    if floor.index == 0 and res.site:
        for e in res.site.entrances:
            ann.append(dict(x=e.x, y=e.y, ax=e.x + e.dx * 11, ay=e.y + e.dy * 11, xref="x", yref="y", axref="x",
                            ayref="y", showarrow=True, arrowhead=2, arrowsize=1.4, arrowwidth=2.5,
                            arrowcolor="#c62828", text=f"<b>{e.name.split(' (')[0]}</b>", font=dict(size=10,
                                                                                                    color="#c62828"),
                            bgcolor="rgba(255,255,255,0.85)"))

    fig = go.Figure(traces)
    W, D = floor.width, floor.bounding_depth
    # overall dimensions
    shapes = [dict(type="line", x0=0, x1=W, y0=-6, y1=-6, line=dict(color="#555", width=1)),
              dict(type="line", x0=0, x1=0, y0=-7, y1=-5, line=dict(color="#555", width=1)),
              dict(type="line", x0=W, x1=W, y0=-7, y1=-5, line=dict(color="#555", width=1)),
              dict(type="line", x0=W + 6, x1=W + 6, y0=0, y1=D, line=dict(color="#555", width=1)),
              dict(type="line", x0=W + 5, x1=W + 7, y0=0, y1=0, line=dict(color="#555", width=1)),
              dict(type="line", x0=W + 5, x1=W + 7, y0=D, y1=D, line=dict(color="#555", width=1))]
    ann.append(dict(x=W / 2, y=-6, text=f"{W:,.1f} m", showarrow=False, yshift=-9, font=dict(size=10)))
    ann.append(dict(x=W + 6, y=D / 2, text=f"{D:,.1f} m", showarrow=False, textangle=-90, xshift=10,
                    font=dict(size=10)))
    # scale bar 0-10-20 m
    for k in range(4):
        shapes.append(dict(type="rect", x0=k * 5, x1=(k + 1) * 5, y0=-13, y1=-12,
                           fillcolor="#333" if k % 2 == 0 else "white", line=dict(color="#333", width=1)))
    for v in (0, 10, 20):
        ann.append(dict(x=v, y=-13, text=f"{v}", showarrow=False, yshift=-8, font=dict(size=9)))
    ann.append(dict(x=22, y=-12.5, text="m", showarrow=False, xanchor="left", font=dict(size=9)))
    # north arrow (site north assumed up the drawing; street at the bottom)
    ann.append(dict(x=W + 4, y=D + 9, ax=W + 4, ay=D + 2, xref="x", yref="y", axref="x", ayref="y",
                    showarrow=True, arrowhead=2, arrowwidth=2, text="", arrowcolor="#333"))
    ann.append(dict(x=W + 4, y=D + 10.5, text="<b>N</b>", showarrow=False, font=dict(size=12)))
    ann.append(dict(x=W / 2, y=-1.2, text="STREET SIDE (front)", showarrow=False, yanchor="top",
                    font=dict(size=9, color="#78909c")))
    fig.update_layout(shapes=shapes, annotations=ann, hoverlabel=dict(bgcolor="white"))
    fig.update_xaxes(range=[-14, W + 14], showgrid=True, gridcolor="#f2f2f2", dtick=10, zeroline=False,
                     title="m", constrain="domain")
    fig.update_yaxes(range=[-16, D + 13], showgrid=True, gridcolor="#f2f2f2", dtick=10, zeroline=False,
                     scaleanchor="x", scaleratio=1, title="m", constrain="domain")
    title = (f"{floor.name} — {floor.area:,.0f} m² · used {floor.utilization:.0%} · "
             f"free {max(floor.free_area, 0):,.0f} m²")
    fig = _base_layout(fig, title, height=height)
    fig.update_layout(legend=dict(orientation="h", y=-0.06, font=dict(size=10)))
    return fig


def _gas_plan_traces(res: Result, floor: Floor) -> list:
    g = res.gases
    assert g is not None
    out: list = []
    corr = _corridor(floor)
    from .layout import corridor_centre_y, wing_of_y
    rows = [r for r in g.rows if r.floor == floor.index]
    # zone valve boxes on the corridor wall at each department's main rectangle
    zx, zy, zt = [], [], []
    by_wing: dict[int, list[float]] = {}
    for row in rows:
        ps = [p for p in res.placements if p.dept_key == row.dept_key and p.floor == floor.index and p.rects]
        if not ps:
            continue
        r = max(ps[0].rects, key=lambda r: r.area)
        k = wing_of_y(r.cy, floor.depth, floor.court, floor.wings)
        cy = corridor_centre_y(k, floor.depth, corr, floor.court)
        y = cy - corr / 2 if r.cy < cy else cy + corr / 2
        x = r.x + min(2.0, r.w / 4)
        zx.append(x)
        zy.append(y)
        by_wing.setdefault(k, []).append(x)
        zt.append(f"<b>Zone valve box + area alarm</b><br>{row.department}<br>"
                  + "<br>".join(f"{g.gases[k2]['short']}: {n} outlets · {row.design_flow_lpm.get(k2, 0):,.0f} L/min"
                                for k2, n in row.outlets.items()))
    # pipe mains along the corridor from the riser to the furthest zone valve
    risers = {w: (x, y) for w, x, y in g.riser_points}
    mx, my = [], []
    for k, xs in by_wing.items():
        rx = risers.get(k, (floor.width / 2, 0))[0]
        cy = corridor_centre_y(k, floor.depth, corr, floor.court) + corr * 0.3
        mx += [min(xs + [rx]), max(xs + [rx]), None]
        my += [cy, cy, None]
        for x, y in zip(zx, zy):
            if abs(wing_of_y(y, floor.depth, floor.court, floor.wings) - k) == 0:
                mx += [x, x, None]
                my += [cy, y, None]
    if mx:
        out.append(go.Scatter(x=mx, y=my, mode="lines", line=dict(color=g.gases.get("O2", {}).get("colour", "#2e7d32"),
                                                                      width=2.5, dash="dot"),
                              name="Gas mains (schematic)", hoverinfo="skip"))
    if zx:
        out.append(go.Scatter(x=zx, y=zy, mode="markers", marker=dict(symbol="square", size=11, color="#ffeb3b",
                                                                       line=dict(color="#333", width=1.2)),
                              name="Zone valve box + area alarm", hoverinfo="text", text=zt))
    # outlets per room
    rx_, ry_, rs, rt = [], [], [], []
    for r in res.rooms:
        if r.floor != floor.index or not r.gases:
            continue
        n = sum(r.gases.values())
        rx_.append(r.rect.cx)
        ry_.append(r.rect.y + r.rect.d * 0.3)
        rs.append(6 + min(n, 14))
        rt.append(f"<b>{r.room}</b><br>" + ", ".join(f"{g.gases[k]['short']} {v}" for k, v in r.gases.items()))
    if rx_:
        out.append(go.Scatter(x=rx_, y=ry_, mode="markers", marker=dict(size=rs, color="#2e7d32", opacity=0.75,
                                                                        line=dict(color="white", width=1)),
                              name="Rooms with gas outlets (size = outlets)", hoverinfo="text", text=rt))
    if g.riser_points:
        out.append(go.Scatter(x=[p[1] for p in g.riser_points], y=[p[2] for p in g.riser_points], mode="markers",
                              marker=dict(symbol="star", size=15, color="#ad1457", line=dict(color="white", width=1)),
                              name="Gas riser (in lift core)", hoverinfo="text",
                              text=[f"Medical gas riser — wing {w + 1}" for w, _, _ in g.riser_points]))
    return out


def all_floors_grid(res: Result, cols: int = 2) -> go.Figure:
    """Grid of every floor (department blocks only, same scale)."""
    floors = sorted(res.floors, key=lambda f: -f.index)
    rows = math.ceil(len(floors) / cols)
    fig = make_subplots(rows=rows, cols=cols, subplot_titles=[f"{f.name} ({f.utilization:.0%} used)" for f in floors],
                        horizontal_spacing=0.04, vertical_spacing=0.08 / max(rows / 3, 1))
    by_key = {d.key: d for d in res.departments}
    seen: set[str] = set()
    for i, f in enumerate(floors):
        r, c = i // cols + 1, i % cols + 1
        if f.corridors:
            fig.add_trace(_fill(list(f.corridors) + list(f.links), CORRIDOR_COLOR, "Corridors", "corridor",
                                "corridor" not in seen, line="#ccc"), row=r, col=c)
            seen.add("corridor")
        groups: dict[str, list[Rect]] = {}
        for p in res.placements:
            if p.floor == f.index:
                groups.setdefault(by_key[p.dept_key].group, []).extend(p.rects)
        for g, rects in groups.items():
            fig.add_trace(_fill(rects, group_color(g), g, g, g not in seen), row=r, col=c)
            seen.add(g)
        if f.cores:
            fig.add_trace(_fill([cb.rect for cb in f.cores], CORE_COLOR, "Cores", "cores", "cores" not in seen),
                          row=r, col=c)
            seen.add("cores")
        fig.update_xaxes(range=[-1, f.width + 1], row=r, col=c, gridcolor="#f3f3f3")
        fig.update_yaxes(range=[-1, f.bounding_depth + 1], row=r, col=c, gridcolor="#f3f3f3",
                         scaleanchor=f"x{'' if i == 0 else i + 1}", scaleratio=1)
    per_row = max(180, 900 * (res.massing.bounding_depth / max(res.massing.plate_length, 1)) + 80)
    return _base_layout(fig, "All floors", height=int(min(per_row, 420) * rows + 120))


# ---------------------------------------------------------------------------
# Section: vertical movement through the lifts
# ---------------------------------------------------------------------------
def section_flows(res: Result, flows: Optional[Iterable[str]] = None, height: int = 560) -> go.Figure:
    """Schematic long section: floors as bands with their departments, lift cores as shafts and the
    selected routes drawn along the floors and up/down the lifts."""
    sel = set(flows) if flows is not None else {f.key for f in res.flows}
    chosen = [fp for fp in res.flows if fp.key in sel]
    by_key = {d.key: d for d in res.departments}
    W = res.massing.plate_length
    fig = go.Figure()
    shapes: list[dict] = []
    ann: list[dict] = []
    for f in res.floors:
        z0, z1 = f.elevation, f.elevation + f.height
        shapes.append(dict(type="rect", x0=0, x1=W, y0=z0, y1=z1, line=dict(color="#90a4ae", width=1),
                           fillcolor="#eceff1" if f.index < 0 else "#fafafa", layer="below"))
        names = []
        for p in res.placements:
            if p.floor == f.index and p.dept_key in by_key:
                n = by_key[p.dept_key].name
                if n not in names:
                    names.append(n)
        txt = ", ".join(names)
        ann.append(dict(x=-2, y=(z0 + z1) / 2, xanchor="right", text=f"<b>{floor_label(f.index)}</b>",
                        showarrow=False, font=dict(size=12)))
        ann.append(dict(x=1, y=z1 - 0.3, xanchor="left", yanchor="top", showarrow=False,
                        text=(txt[:150] + "…") if len(txt) > 150 else txt, font=dict(size=9, color="#546e7a")))
    lifts_x = sorted({c.rect.cx for f in res.floors[:1] for c in f.cores if c.has_lifts})
    zmin = min(f.elevation for f in res.floors)
    zmax = max(f.elevation + f.height for f in res.floors)
    for x in lifts_x:
        shapes.append(dict(type="rect", x0=x - 1.5, x1=x + 1.5, y0=zmin, y1=zmax, fillcolor="rgba(95,99,104,0.25)",
                           line=dict(color=CORE_COLOR, width=1), layer="below"))
        ann.append(dict(x=x, y=zmax + 0.6, text="lift core", showarrow=False, font=dict(size=9, color=CORE_COLOR)))
    ground = 0.0
    shapes.append(dict(type="line", x0=-6, x1=W + 6, y0=ground, y1=ground, line=dict(color="#6d4c41", width=2)))
    elev = {f.index: f.elevation for f in res.floors}
    n = len(chosen)
    for i, fp in enumerate(chosen):
        off = _flow_offset(i, n, 0.28)
        xs: list[Optional[float]] = []
        ys: list[Optional[float]] = []
        for s in fp.segments:
            z = elev.get(s.floor, 0.0) + 1.0 + i * 0.22
            xs += list(s.xs) + [None]
            ys += [z] * len(s.xs) + [None]
        for h in fp.hops:
            z0 = elev.get(h.from_floor, 0.0) + 1.0 + i * 0.22
            z1 = elev.get(h.to_floor, 0.0) + 1.0 + i * 0.22
            xs += [h.x + off, h.x + off, None]
            ys += [z0, z1, None]
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line=dict(color=fp.color, width=3), name=fp.name,
                                 hoverinfo="text", text=f"<b>{fp.name}</b><br>{' → '.join(fp.nodes)}<br>"
                                                        f"{fp.horizontal_m:,.0f} m · {fp.lift_rides} lift ride(s) · "
                                                        f"{fp.time_min:.1f} min"))
        hx, hy, ha = [], [], []
        for h in fp.hops:
            z0 = elev.get(h.from_floor, 0.0) + 1.0 + i * 0.22
            z1 = elev.get(h.to_floor, 0.0) + 1.0 + i * 0.22
            hx.append(h.x + off)
            hy.append((z0 + z1) / 2)
            ha.append(0 if z1 > z0 else 180)
        if hx:
            fig.add_trace(go.Scatter(x=hx, y=hy, mode="markers", marker=dict(symbol="arrow", angle=ha, size=12,
                                                                             color=fp.color),
                                     showlegend=False, hoverinfo="skip"))
    fig.update_layout(shapes=shapes, annotations=ann)
    fig.update_xaxes(range=[-10, W + 8], title="position along the building (m)", showgrid=False, zeroline=False)
    fig.update_yaxes(range=[zmin - 1, zmax + 2], title="level (m)", showgrid=True, gridcolor="#f0f0f0",
                     zeroline=False)
    return _base_layout(fig, "Section — vertical movement through the lifts", height=height)


# ---------------------------------------------------------------------------
# Site plan (2D)
# ---------------------------------------------------------------------------
def site_plan(res: Result, height: int = 620) -> go.Figure:
    """Site: boundary, road ring, parking, landscape, service yard, building, entrances and the LOX compound
    with its code setback circles."""
    s = res.site
    assert s is not None
    fig = go.Figure()
    for kind in ("landscape", "road", "parking", "yard"):
        zs = [z.rect for z in s.zones if z.kind == kind]
        if zs:
            fig.add_trace(_fill(zs, SITE_COLORS[kind], {"road": "Access road", "parking": "Surface parking",
                                                        "landscape": "Landscape", "yard": "Service yard"}[kind],
                                kind, True, line="#9e9e9e", width=0.6,
                                hover="<br>".join(f"{z.name}: {z.rect.area:,.0f} m²" for z in s.zones
                                                  if z.kind == kind)))
    # building with departments of the ground floor
    gf = res.floor(0)
    by_key = {d.key: d for d in res.departments}
    if gf is not None:
        groups: dict[str, list[Rect]] = {}
        for p in res.placements:
            if p.floor == 0:
                groups.setdefault(by_key[p.dept_key].group, []).extend(
                    Rect(x=r.x + s.origin_x, y=r.y + s.origin_y, w=r.w, d=r.d) for r in p.rects)
        for g, rects in groups.items():
            fig.add_trace(_fill(rects, _mix(group_color(g), 0.3), g, g, False, line="white", width=0.6,
                                hover=f"{g} (ground floor)"))
        fig.add_trace(_fill([Rect(x=c.rect.x + s.origin_x, y=c.rect.y + s.origin_y, w=c.rect.w, d=c.rect.d)
                             for c in gf.cores], CORE_COLOR, "Cores", "cores", False))
    b = next(z.rect for z in s.zones if z.kind == "building")
    fig.add_trace(_fill([b], "rgba(0,0,0,0)", "Building footprint", "building", True, line="#263238", width=2.5))
    ann: list[dict] = []
    for e in s.entrances:
        x, y = e.x + s.origin_x, e.y + s.origin_y
        ann.append(dict(x=x, y=y, ax=x + e.dx * 14, ay=y + e.dy * 14, xref="x", yref="y", axref="x", ayref="y",
                        showarrow=True, arrowhead=2, arrowsize=1.4, arrowwidth=2.5, arrowcolor="#c62828",
                        text=e.name.split(" (")[0], font=dict(size=10, color="#c62828"),
                        bgcolor="rgba(255,255,255,0.85)"))
    shapes: list[dict] = [dict(type="rect", x0=0, y0=0, x1=s.width, y1=s.depth,
                               line=dict(color="#2e7d32", width=2, dash="dash"))]
    if s.lox_tank is not None:
        t = s.lox_tank
        fig.add_trace(_fill([t], "#81d4fa", "LOX tank compound", "lox", True, line="#01579b", width=2,
                            hover="Liquid-oxygen tank compound<br>" + "<br>".join(
                                f"{c.feature}: {c.provided_m:,.1f} m (code ≥ {c.required_m:g} m) "
                                f"{'✓' if c.ok else '✗'}" for c in s.lox_checks)))
        for rr, col in ((15.0, "rgba(229,57,53,0.7)"), (3.0, "rgba(1,87,155,0.8)")):
            shapes.append(dict(type="circle", x0=t.x - rr, x1=t.x + t.w + rr, y0=t.y - rr, y1=t.y + t.d + rr,
                               line=dict(color=col, width=1, dash="dot")))
        ann.append(dict(x=t.cx, y=t.y - 15, text="15 m (gatherings)", showarrow=False, yshift=-8,
                        font=dict(size=9, color="#c62828")))
    ann.append(dict(x=s.width / 2, y=-3, text="<b>STREET</b>", showarrow=False, font=dict(size=11, color="#555")))
    ann.append(dict(x=s.width + 5, y=s.depth - 2, ax=s.width + 5, ay=s.depth - 10, xref="x", yref="y", axref="x",
                    ayref="y", showarrow=True, arrowhead=2, arrowwidth=2, text=""))
    ann.append(dict(x=s.width + 5, y=s.depth, text="<b>N</b>", showarrow=False))
    fig.update_layout(shapes=shapes, annotations=ann)
    fig.update_xaxes(range=[-6, s.width + 10], showgrid=True, gridcolor="#f2f2f2", dtick=20, zeroline=False,
                     constrain="domain")
    fig.update_yaxes(range=[-8, s.depth + 5], scaleanchor="x", scaleratio=1, showgrid=True, gridcolor="#f2f2f2",
                     dtick=20, zeroline=False, constrain="domain")
    return _base_layout(fig, f"Site plan — land {res.inputs.land_area_m2:,.0f} m² (square assumed)", height=height)


# ---------------------------------------------------------------------------
# 3D
# ---------------------------------------------------------------------------
def _box(x: float, y: float, z: float, w: float, d: float, h: float):
    xs = [x, x + w, x + w, x, x, x + w, x + w, x]
    ys = [y, y, y + d, y + d, y, y, y + d, y + d]
    zs = [z, z, z, z, z + h, z + h, z + h, z + h]
    i = [0, 0, 4, 4, 0, 0, 1, 1, 2, 2, 3, 3]
    j = [1, 2, 5, 6, 1, 5, 2, 6, 3, 7, 0, 4]
    k = [2, 3, 6, 7, 5, 4, 6, 5, 7, 6, 4, 7]
    return xs, ys, zs, i, j, k


class _MeshBuilder:
    def __init__(self) -> None:
        self.x: list[float] = []
        self.y: list[float] = []
        self.z: list[float] = []
        self.i: list[int] = []
        self.j: list[int] = []
        self.k: list[int] = []
        self.text: list[str] = []

    def add(self, x: float, y: float, z: float, w: float, d: float, h: float, text: str) -> None:
        xs, ys, zs, ii, jj, kk = _box(x, y, z, w, d, h)
        n = len(self.x)
        self.x += xs
        self.y += ys
        self.z += zs
        self.i += [n + v for v in ii]
        self.j += [n + v for v in jj]
        self.k += [n + v for v in kk]
        self.text += [text] * 8

    def trace(self, name: str, color: str, opacity: float, showlegend: bool = True,
              legendgroup: Optional[str] = None) -> go.Mesh3d:
        return go.Mesh3d(x=self.x, y=self.y, z=self.z, i=self.i, j=self.j, k=self.k, color=color, opacity=opacity,
                         name=name, showlegend=showlegend, flatshading=True, text=self.text, hoverinfo="text",
                         legendgroup=legendgroup or name, lighting=dict(ambient=0.6, diffuse=0.8, specular=0.05))


def _edges(rects: Iterable[tuple[float, float, float, float, float, float]]
           ) -> tuple[list[Optional[float]], list[Optional[float]], list[Optional[float]]]:
    xs: list[Optional[float]] = []
    ys: list[Optional[float]] = []
    zs: list[Optional[float]] = []
    for x, y, z, w, d, h in rects:
        for zz in (z, z + h):
            xs += [x, x + w, x + w, x, x, None]
            ys += [y, y, y + d, y + d, y, None]
            zs += [zz] * 5 + [None]
        for cx, cy in ((x, y), (x + w, y), (x + w, y + d), (x, y + d)):
            xs += [cx, cx, None]
            ys += [cy, cy, None]
            zs += [z, z + h, None]
    return xs, ys, zs


CAMERAS = {
    "iso": dict(eye=dict(x=1.2, y=-1.3, z=0.85), up=dict(x=0, y=0, z=1)),
    "front": dict(eye=dict(x=0.0, y=-1.8, z=0.3), up=dict(x=0, y=0, z=1)),
    "back": dict(eye=dict(x=0.15, y=1.8, z=0.45), up=dict(x=0, y=0, z=1)),
    "top": dict(eye=dict(x=0.0, y=-0.001, z=1.9), up=dict(x=0, y=1, z=0)),
}


def massing_3d(res: Result, focus_floor: Optional[int] = None, visible_floors: Optional[Iterable[int]] = None,
               explode: float = 0.0, show_site: bool = True, flows: Optional[Iterable[str]] = None,
               show_labels: bool = True, show_gas: bool = False, camera: str = "iso", height: int = 680,
               thumbnail: bool = False) -> go.Figure:
    """Interactive 3D model.

    * every department rectangle is a coloured block at its floor; floors above the focus floor are hidden
      and the others are ghosted when *focus_floor* is set;
    * cores are dark (lift cores marked), corridors are slabs, the basement is semi-transparent below ground;
    * floor labels and the overall height dimension; site zones, entrances and the LOX compound;
    * optional movement routes and gas risers.
    """
    s = res.site
    ox, oy = (s.origin_x, s.origin_y) if s else (0.0, 0.0)
    vis = set(visible_floors) if visible_floors is not None else {f.index for f in res.floors}
    if focus_floor is not None:
        vis = {i for i in vis if i <= focus_floor}
    by_key = {d.key: d for d in res.departments}
    m = res.massing
    gap = 0.18
    fig = go.Figure()

    def zf(f: Floor) -> float:
        return f.elevation + (f.index - min(x.index for x in res.floors)) * explode

    meshes: dict[str, _MeshBuilder] = {}
    ghost = _MeshBuilder()
    cores = _MeshBuilder()
    lifts = _MeshBuilder()
    slabs = _MeshBuilder()
    edges: list[tuple[float, float, float, float, float, float]] = []
    for f in res.floors:
        if f.index not in vis:
            continue
        z = zf(f)
        h = f.height - gap
        focused = focus_floor is None or f.index == focus_floor
        for p in res.placements:
            if p.floor != f.index:
                continue
            d = by_key[p.dept_key]
            txt = f"<b>{d.name}</b><br>{f.name}: {p.area:,.0f} m²" + (" (part)" if p.split else "")
            for r in p.rects:
                if focused:
                    meshes.setdefault(d.group, _MeshBuilder()).add(ox + r.x, oy + r.y, z, r.w, r.d, h, txt)
                    edges.append((ox + r.x, oy + r.y, z, r.w, r.d, h))
                else:
                    ghost.add(ox + r.x, oy + r.y, z, r.w, r.d, h, txt)
        for cb in f.cores:
            r = cb.rect
            (lifts if cb.has_lifts else cores).add(ox + r.x, oy + r.y, z, r.w, r.d, f.height,
                                                   f"<b>{cb.name}</b><br>{cb.contents}")
        for c in list(f.corridors) + list(f.links):
            slabs.add(ox + c.x, oy + c.y, z, c.w, c.d, 0.25, f"{f.name} corridor")
    base_op = 1.0 if focus_floor is None else 0.95
    for g, mb in meshes.items():
        below = all(z < 0 for z in mb.z[::8]) if mb.z else False
        fig.add_trace(mb.trace(g, group_color(g), 0.45 if below else base_op, showlegend=not thumbnail))
    if ghost.x:
        fig.add_trace(ghost.trace("Other floors", "#b0bec5", 0.12, showlegend=not thumbnail))
    if cores.x:
        fig.add_trace(cores.trace("Stair cores", CORE_COLOR, 0.95, showlegend=not thumbnail))
    if lifts.x:
        fig.add_trace(lifts.trace("Lift cores", "#37474f", 0.95, showlegend=not thumbnail))
    if slabs.x:
        fig.add_trace(slabs.trace("Corridors", "#cfd8dc", 0.9, showlegend=False))
    if edges and not thumbnail:
        ex, ey, ez = _edges(edges)
        fig.add_trace(go.Scatter3d(x=ex, y=ey, z=ez, mode="lines", line=dict(color="rgba(255,255,255,0.55)", width=1),
                                   hoverinfo="skip", showlegend=False))

    top = max((zf(f) + f.height for f in res.floors if f.index in vis), default=10.0)
    zmin = min((zf(f) for f in res.floors if f.index in vis), default=0.0)
    # floor labels + height dimension
    if show_labels and not thumbnail:
        fl = [f for f in res.floors if f.index in vis]
        fig.add_trace(go.Scatter3d(x=[ox - 4] * len(fl), y=[oy] * len(fl), z=[zf(f) + f.height / 2 for f in fl],
                                   mode="text", text=[f"<b>{floor_label(f.index)}</b>" for f in fl],
                                   textfont=dict(size=13, color="#263238"), hoverinfo="skip", showlegend=False))
        hx = ox + m.plate_length + 5
        fig.add_trace(go.Scatter3d(x=[hx, hx], y=[oy, oy], z=[0, m.height], mode="lines+markers+text",
                                   line=dict(color="#c62828", width=4), marker=dict(size=3, color="#c62828"),
                                   text=["", f"  {m.height:.1f} m"], textposition="middle right",
                                   textfont=dict(color="#c62828", size=12), name="Height", showlegend=False,
                                   hoverinfo="text", hovertext=f"Height above ground {m.height:.1f} m"))

    # routes
    sel = set(flows) if flows is not None else set()
    elev = {f.index: zf(f) for f in res.floors}
    chosen = [fp for fp in res.flows if fp.key in sel]
    for i, fp in enumerate(chosen):
        xs: list[Optional[float]] = []
        ys: list[Optional[float]] = []
        zs: list[Optional[float]] = []
        for sgm in fp.segments:
            if sgm.floor not in vis:
                continue
            z = elev[sgm.floor] + 1.2 + i * 0.15
            xs += [ox + x for x in sgm.xs] + [None]
            ys += [oy + y for y in sgm.ys] + [None]
            zs += [z] * len(sgm.xs) + [None]
        for h in fp.hops:
            if h.from_floor in vis and h.to_floor in vis:
                xs += [ox + h.x, ox + h.x, None]
                ys += [oy + h.y, oy + h.y, None]
                zs += [elev[h.from_floor] + 1.2 + i * 0.15, elev[h.to_floor] + 1.2 + i * 0.15, None]
        fig.add_trace(go.Scatter3d(x=xs, y=ys, z=zs, mode="lines", line=dict(color=fp.color, width=7), name=fp.name,
                                   hoverinfo="text", text=fp.name))

    # gas risers
    if show_gas and res.gases and res.gases.riser_points:
        zlo = min(elev.get(res.gases.plant_floor, 0.0), 0.0)
        for w, x, y in res.gases.riser_points:
            fig.add_trace(go.Scatter3d(x=[ox + x, ox + x], y=[oy + y, oy + y], z=[zlo, top], mode="lines",
                                       line=dict(color="#2e7d32", width=9), name="Medical gas riser",
                                       showlegend=w == 0, hoverinfo="text", text=f"Gas riser wing {w + 1}"))

    if show_site and s is not None:
        for kind, z in (("landscape", -0.05), ("road", -0.03), ("parking", -0.02), ("yard", -0.02)):
            mb = _MeshBuilder()
            for zz in s.zones:
                if zz.kind == kind:
                    mb.add(zz.rect.x, zz.rect.y, z - 0.1, zz.rect.w, zz.rect.d, 0.1, zz.name)
            if mb.x:
                fig.add_trace(mb.trace({"landscape": "Landscape", "road": "Access road", "parking": "Parking",
                                        "yard": "Service yard"}[kind], SITE_COLORS[kind], 0.9 if zmin >= 0 else 0.55,
                                       showlegend=not thumbnail))
        fig.add_trace(go.Scatter3d(x=[0, s.width, s.width, 0, 0], y=[0, 0, s.depth, s.depth, 0], z=[0.05] * 5,
                                   mode="lines", line=dict(color="#2e7d32", width=4, dash="dash"),
                                   name="Land boundary", hoverinfo="skip", showlegend=not thumbnail))
        if s.lox_tank is not None:
            t = s.lox_tank
            mb = _MeshBuilder()
            mb.add(t.x + t.w * 0.3, t.y + t.d * 0.3, 0, t.w * 0.4, t.d * 0.4, 9.0, "Liquid-oxygen tank (VIE)")
            fig.add_trace(mb.trace("LOX tank", "#4fc3f7", 1.0, showlegend=not thumbnail))
            fx, fy, fz = _edges([(t.x, t.y, 0, t.w, t.d, 2.0)])
            fig.add_trace(go.Scatter3d(x=fx, y=fy, z=fz, mode="lines", line=dict(color="#01579b", width=2),
                                       hoverinfo="skip", showlegend=False))
        if not thumbnail and s.entrances:
            fig.add_trace(go.Scatter3d(x=[ox + e.x + e.dx * 4 for e in s.entrances],
                                       y=[oy + e.y + e.dy * 4 for e in s.entrances], z=[2.5] * len(s.entrances),
                                       mode="markers+text", marker=dict(size=6, color="#c62828", symbol="diamond"),
                                       text=[e.name.split(" (")[0] for e in s.entrances], textposition="top center",
                                       textfont=dict(size=10, color="#c62828"), name="Entrances", hoverinfo="text"))
    span_x = s.width if (s and show_site) else m.plate_length + 12
    span_y = s.depth if (s and show_site) else m.bounding_depth + 12
    span = max(span_x, span_y)
    fig.update_layout(scene=dict(
        xaxis=dict(title="x (m)", visible=not thumbnail, showbackground=False),
        yaxis=dict(title="y (m)", visible=not thumbnail, showbackground=False),
        zaxis=dict(title="z (m)", visible=not thumbnail, showbackground=False),
        aspectmode="manual", aspectratio=dict(x=span_x / span, y=span_y / span,
                                              z=max(top - min(zmin, 0), 5) / span * 1.5),
        camera=CAMERAS.get(camera, CAMERAS["iso"])),
        font=FONT, height=height, margin=dict(l=0, r=0, t=10, b=0),
        legend=dict(orientation="v", x=0.995, y=0.99, xanchor="right", yanchor="top", font=dict(size=10),
                    bgcolor="rgba(255,255,255,0.75)", itemsizing="constant"), paper_bgcolor="white",
        showlegend=not thumbnail)
    return fig


def massing_axonometric(res: Result, height: int = 700) -> go.Figure:
    """Static 3D-looking massing drawn with 2D shapes (isometric projection, painter's algorithm).

    Used for the PDF when the WebGL renderer is not available to kaleido.
    """
    c30, s30 = math.cos(math.radians(30)), math.sin(math.radians(30))

    def pt(x: float, y: float, z: float) -> tuple[float, float]:
        return (x - y) * c30, (x + y) * s30 + z

    def path(points: list[tuple[float, float, float]]) -> str:
        pts = [pt(*p) for p in points]
        return "M " + " L ".join(f"{a:.2f},{b:.2f}" for a, b in pts) + " Z"

    by_key = {d.key: d for d in res.departments}
    shapes: list[dict] = []
    xs: list[float] = []
    ys: list[float] = []
    ann: list[dict] = []
    for f in sorted(res.floors, key=lambda f: f.index):
        if f.index < 0:
            continue
        boxes = []
        for p in res.placements:
            if p.floor == f.index:
                col = group_color(by_key[p.dept_key].group)
                boxes += [(r, col) for r in p.rects]
        boxes += [(cb.rect, CORE_COLOR) for cb in f.cores]
        boxes.sort(key=lambda b: -(b[0].x + b[0].w / 2 + b[0].y + b[0].d / 2))
        z0, z1 = f.elevation, f.elevation + f.height - 0.3
        for r, col in boxes:
            x0, x1, y0, y1 = r.x, r.x + r.w, r.y, r.y + r.d
            faces = [([(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)], 0.8),
                     ([(x0, y0, z0), (x0, y1, z0), (x0, y1, z1), (x0, y0, z1)], 0.65),
                     ([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], 1.0)]
            for pts, k in faces:
                shapes.append(dict(type="path", path=path(pts), fillcolor=_shade(col, k),
                                   line=dict(color="rgba(40,40,40,0.35)", width=0.4)))
            for x, y, z in ((x0, y0, z0), (x1, y1, z1), (x1, y0, z0), (x0, y1, z1)):
                a, b = pt(x, y, z)
                xs.append(a)
                ys.append(b)
        a, b = pt(-3, 0, f.elevation + f.height / 2)
        ann.append(dict(x=a, y=b, text=f"<b>{floor_label(f.index)}</b>", showarrow=False, xanchor="right"))
    fig = go.Figure(go.Scatter(x=xs or [0], y=ys or [0], mode="markers", marker=dict(size=0.1, opacity=0),
                               hoverinfo="skip", showlegend=False))
    seen = []
    for d in res.departments:
        if d.group not in seen:
            seen.append(d.group)
            fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers",
                                     marker=dict(size=10, color=group_color(d.group), symbol="square"), name=d.group))
    fig.update_layout(shapes=shapes, annotations=ann)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False, scaleanchor="x", scaleratio=1)
    return _base_layout(fig, "3D massing (axonometric)", height=height)


# ---------------------------------------------------------------------------
# Medical gases
# ---------------------------------------------------------------------------
def gas_outlets_by_floor(res: Result) -> go.Figure:
    """Stacked bars: terminal units per floor and gas."""
    g = res.gases
    assert g is not None
    floors = sorted(g.by_floor_outlets)
    fig = go.Figure()
    for k, info in g.gases.items():
        vals = [g.by_floor_outlets[f].get(k, 0) for f in floors]
        if any(vals):
            fig.add_bar(x=[floor_label(f) for f in floors], y=vals, name=info["short"], marker_color=info["colour"],
                        hovertemplate=f"{info['name']}<br>%{{x}}: %{{y}} outlets<extra></extra>")
    fig.update_layout(barmode="stack")
    fig.update_yaxes(title="terminal units", gridcolor="#eee")
    return _base_layout(fig, "Terminal units per floor", height=380)


def gas_riser_diagram(res: Result, height: int = 520) -> go.Figure:
    """Riser schematic: one vertical pipe per gas from the plant level to the top floor served, with the
    outlets and zone valves taken off at each floor."""
    g = res.gases
    assert g is not None
    gases = [k for k in g.gases if g.totals_outlets.get(k)]
    floors = sorted({f.index for f in res.floors})
    fig = go.Figure()
    ann: list[dict] = []
    for i, k in enumerate(gases):
        info = g.gases[k]
        served = [f for f in floors if g.by_floor_outlets.get(f, {}).get(k)]
        # oxygen comes in at ground level from the LOX tank; the other gases from the plant room
        src = 0 if k == "O2" else g.plant_floor
        lo = min(served + [src])
        hi = max(served + [src])
        fig.add_trace(go.Scatter(x=[i, i], y=[lo, hi], mode="lines", line=dict(color=info["colour"], width=6),
                                 name=info["name"], hoverinfo="text", text=info["name"]))
        fig.add_trace(go.Scatter(x=[i] * len(served), y=served, mode="markers+text",
                                 marker=dict(size=14, color="white", line=dict(color=info["colour"], width=3)),
                                 text=[str(g.by_floor_outlets[f][k]) for f in served], textposition="middle right",
                                 textfont=dict(size=10), showlegend=False, hoverinfo="text",
                                 hovertext=[f"{info['short']} {floor_label(f)}: {g.by_floor_outlets[f][k]} outlets, "
                                            f"{g.by_floor_flow_lpm.get(f, {}).get(k, 0):,.0f} L/min" for f in served]))
    zv = {f: sum(1 for r in g.rows if r.floor == f) for f in floors}
    for f in floors:
        ann.append(dict(x=-0.8, y=f, text=f"<b>{floor_label(f)}</b>", showarrow=False, xanchor="right"))
        if zv.get(f):
            ann.append(dict(x=len(gases) - 0.2, y=f, text=f"{zv[f]} zone valve box(es) + area alarm(s)",
                            showarrow=False, xanchor="left", font=dict(size=10, color="#555")))
    ann.append(dict(x=len(gases) - 0.2, y=g.plant_floor - (0.3 if zv.get(g.plant_floor) else 0), text=f"Compressors / vacuum plant: {floor_label(g.plant_floor)} · O₂ from the LOX tank at ground level",
                    showarrow=False, xanchor="left", font=dict(size=10, color="#ad1457")))
    fig.update_layout(annotations=ann)
    fig.update_xaxes(range=[-1.6, len(gases) + 3.2], tickvals=list(range(len(gases))),
                     ticktext=[g.gases[k]["short"] for k in gases], showgrid=False, zeroline=False)
    fig.update_yaxes(range=[min(floors + [g.plant_floor]) - 0.7, max(floors) + 0.6], showticklabels=False,
                     showgrid=True, gridcolor="#eee", dtick=1, zeroline=False)
    return _base_layout(fig, "Medical gas riser diagram (numbers = outlets per floor)", height=height)
