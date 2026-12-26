"""Tables, formatted Excel workbook, PDF report and JSON project files."""
from __future__ import annotations

import io
import json
import logging
import threading
from datetime import date
from typing import Any, Optional

import pandas as pd

from .models import Result, Settings, Standards
from .rooms import short_room_name

log = logging.getLogger(__name__)

APP_NAME = "Hospital space planner"
DISCLAIMER = ("Preliminary planning tool — results must be reviewed by a qualified healthcare architect and "
              "verified against the current Egyptian code and MoH requirements.")
GAS_BANNER = ("Medical gases: outlets per bed / room from the reference table (Medical planning slides 4 and 7); "
              "oxygen flows from Table 13 (slide 6), worked per unit and added (slide 5); oxygen use per month and "
              "LOX tank setbacks from the Egyptian code. Air, vacuum and AGSS flows and the plant sizes are planning "
              "defaults (not in the slides). A medical gas engineer must confirm everything before design.")
PROJECT_FILE_VERSION = 2


def floor_name(i: int) -> str:
    """GF / F1 / B1."""
    return "GF" if i == 0 else (f"B{-i}" if i < 0 else f"F{i}")


def project_title(res: Result) -> str:
    return res.settings.project_name.strip() or "Hospital project"


# ---------------------------------------------------------------------------
# Tables (shared by the UI and the exports)
# ---------------------------------------------------------------------------
def inputs_table(res: Result) -> pd.DataFrame:
    """The four inputs and the project choices."""
    i, s = res.inputs, res.settings
    names = {d.key: d.name for d in res.departments}
    rows = [("Total available land area", i.land_area_m2, "m²"), ("Allowed building percentage", i.coverage_pct, "%"),
            ("Height limit", i.height_limit_m, "m"), ("Number of patients (daily census)", i.patients, "patients/day"),
            ("Project type", s.project_type, ""),
            ("Departments switched off", ", ".join(k.replace("_", " ") for k, v in s.departments_enabled.items()
                                                   if not v) or "none", ""),
            ("Departments in the basement", ", ".join(names.get(k, k) for k in s.basement_departments) or "none", "")]
    return pd.DataFrame(rows, columns=["Item", "Value", "Unit"])


def kpi_table(res: Result) -> pd.DataFrame:
    """Key results."""
    m = res.massing
    g = res.gases
    rows = [("Status", res.status, ""), ("Total beds", res.beds.total_beds, "beds"),
            ("Gross floor area (GFA)", round(m.gfa), "m²"), ("Built floor area (incl. parking basement)",
                                                            round(m.built_area_total), "m²"),
            ("Footprint", round(m.footprint), "m²"), ("Max footprint (land × coverage)", round(m.max_footprint), "m²"),
            ("Floors above ground", m.floors_above, ""), ("Basement levels", m.basement_levels, ""),
            ("Height above ground", round(m.height, 2), "m"), ("Max floors (height limit)", m.max_floors, ""),
            ("GFA per bed", round(res.gfa_per_bed, 1), "m²/bed"), ("Coverage used", round(m.coverage_used_pct, 1), "%"),
            ("FAR", round(m.far, 2), ""),
            ("Plate", f"{m.wings} wing(s) × {m.plate_length:,.1f} m long × {m.plate_depth:,.1f} m deep", ""),
            ("Departments", len(res.departments), ""), ("Rooms drawn", sum(1 for r in res.rooms if r.kind == "room"), ""),
            ("Lifts / escape stairs", f"{res.cores.lifts.total} / {res.cores.stairs}", ""),
            ("Parking required", res.parking.required_spaces, "spaces")]
    if g:
        rows.append(("Medical gas outlets (all gases)", sum(g.totals_outlets.values()), "terminal units"))
        rows.append(("Oxygen use per month (code)", f"{g.o2_monthly_m3[0]:,.0f} – {g.o2_monthly_m3[1]:,.0f}", "m³"))
    return pd.DataFrame(rows, columns=["Item", "Value", "Unit"])


def department_table(res: Result) -> pd.DataFrame:
    """Department table: name, floors, driver, units, net, gross, width × depth, % of GFA, beds."""
    total = sum(d.gross_area for d in res.departments) + res.gfa_parts.get("cores", 0.0)
    rows = []
    for d in res.departments:
        ps = [p for p in res.placements if p.dept_key == d.key]
        rects = [r for p in ps for r in p.rects]
        main = max(rects, key=lambda r: r.area) if rects else None
        wd = f"{main.w:,.1f} × {main.d:,.1f}" if main else ""
        if len(rects) > 1:
            wd += f" (+{len(rects) - 1} piece{'s' if len(rects) > 2 else ''})"
        rows.append({
            "Department": d.name, "Group": d.group,
            "Floor(s)": ", ".join(floor_name(p.floor) for p in ps) + (" (split)" if any(p.split for p in ps) else ""),
            "Driver": d.driver, "Units": d.units, "Net m²": round(d.net_area, 1), "Gross m²": round(d.gross_area, 1),
            "W × D (m)": wd, "% of GFA": round(100 * d.gross_area / total, 1) if total else 0,
            "Beds": d.beds or None})
    return pd.DataFrame(rows)


def bed_table(res: Result) -> pd.DataFrame:
    """Bed numbers."""
    b = res.beds
    units = b.nursing_units
    rows = [("In-patient (general)", b.general), ("Burns", b.burns), ("ICU", b.icu),
            ("Maternity / post-natal", b.maternity), ("Paediatric", b.paediatric), ("Total beds", b.total_beds),
            ("NICU cots (extra)", b.nicu_cots), ("Isolation rooms (all departments)", b.isolation_rooms),
            ("Nursing units", len(units)), ("ICU units", len(b.icu_units)),
            ("Beds per nursing unit", ", ".join(str(u.beds) for u in units)),
            ("Beds per ICU unit", ", ".join(str(u.beds) for u in b.icu_units))]
    return pd.DataFrame(rows, columns=["Item", "Value"])


def units_table(res: Result) -> pd.DataFrame:
    """Nursing and ICU units with floors."""
    rows = []
    key_of = {d.name: d.key for d in res.departments}
    for u in res.beds.nursing_units + res.beds.icu_units:
        k = key_of.get(u.name, "icu" if u.kind == "icu" else "")
        rows.append({"Unit": u.name, "Type": u.kind, "Beds": u.beds,
                     "Floor(s)": ", ".join(floor_name(f) for f in res.dept_floors(k)) if k else ""})
    return pd.DataFrame(rows)


def room_table(res: Result, std: Optional[Standards] = None) -> pd.DataFrame:
    """Room schedule of every department (with the code reference of each room area)."""
    rows = []
    for d in res.departments:
        for r in d.rooms:
            ref = std.item(r.source).reference() if (std and r.source and r.source in std.items) else (r.source or "")
            rows.append({"Department": d.name, "Room": r.room, "Count": r.count, "m² each": round(r.area_each, 2),
                         "Total m²": round(r.total, 1), "Basis": r.basis, "Source": ref, "Notes": r.notes})
    return pd.DataFrame(rows)


def room_layout_table(res: Result) -> pd.DataFrame:
    """Every room as drawn on the plans: floor, department, size and gas outlets."""
    names = {d.key: d.name for d in res.departments}
    short = res.gases.gases if res.gases else {}
    rows = []
    for r in sorted(res.rooms, key=lambda r: (-r.floor, names.get(r.dept_key, ""), -r.area)):
        rows.append({"Floor": floor_name(r.floor), "Department": names.get(r.dept_key, r.dept_key), "Room": r.room,
                     "Area m²": round(r.area, 1), "W × D (m)": f"{r.rect.w:,.1f} × {r.rect.d:,.1f}",
                     "Gas outlets": ", ".join(f"{short.get(g, {}).get('short', g)} {n}" for g, n in r.gases.items()),
                     "x (m)": round(r.rect.x, 1), "y (m)": round(r.rect.y, 1)})
    return pd.DataFrame(rows)


def floor_table(res: Result) -> pd.DataFrame:
    """Per-floor area balance."""
    by_key = {d.key: d.name for d in res.departments}
    return pd.DataFrame([{
        "Level": floor_name(f.index), "Floor": f.name, "Elevation m": round(f.elevation, 2),
        "Floor area m²": round(f.area), "Departments m²": round(f.dept_area), "Cores m²": round(f.core_area),
        "Circulation m²": round(f.circulation_area), "Free m²": round(f.free_area),
        "Utilization %": round(100 * f.utilization, 1),
        "Departments": ", ".join(by_key[k] for k in f.departments)} for f in sorted(res.floors, key=lambda f: -f.index)])


def floor_departments_table(res: Result, floor_index: int) -> pd.DataFrame:
    """Departments on one floor (for the per-floor pages)."""
    by_key = {d.key: d for d in res.departments}
    rows = []
    for p in res.placements:
        if p.floor != floor_index:
            continue
        d = by_key[p.dept_key]
        n_rooms = sum(1 for r in res.rooms if r.dept_key == d.key and r.floor == floor_index and r.kind == "room")
        outs = 0
        if res.gases:
            outs = sum(sum(r.outlets.values()) for r in res.gases.rows if r.dept_key == d.key and r.floor == floor_index)
        rows.append({"Department": d.name + (" (part)" if p.split else ""), "Area on floor m²": round(p.area),
                     "Rooms": n_rooms, "Gas outlets": outs or None, "Driver": d.driver})
    return pd.DataFrame(rows)


def core_table(res: Result) -> pd.DataFrame:
    """Cores & circulation."""
    c = res.cores
    L = c.lifts
    rows = [("Bed lifts", L.bed, L.bed_rule), ("Visitor lifts", L.visitor, "1 per 100 beds (assumption), min 1"),
            ("Service / dirty lift", L.service, "code: dedicated dirty lift preferred"),
            ("Firefighters' lift", L.firefighter, "separate shaft (code)"),
            ("Traffic study required", "yes" if L.traffic_study_required else "no", ""),
            ("Escape stairs", c.stairs, f"{c.stairs_per_wing} per wing × {c.wings} wing(s); spacing "
                                        f"{c.stair_spacing:,.1f} m"),
            ("Stair enclosure", f"{c.stair_enclosure[0]:.2f} × {c.stair_enclosure[1]:.2f} m", "landing + flights (code)"),
            ("Lift shafts m²/floor", round(c.lift_shaft_area, 1), ""),
            ("Lift lobbies m²/floor", round(c.lift_lobby_area, 1), ""),
            ("Stairs m²/floor", round(c.stair_area, 1), ""), ("Risers m²/floor", round(c.riser_area, 1), ""),
            ("Core area per floor m²", round(c.per_floor_area, 1), f"{c.n_cores} cores")]
    return pd.DataFrame(rows, columns=["Item", "Value", "Basis"])


def parking_table(res: Result) -> pd.DataFrame:
    """Parking & site areas."""
    p = res.parking
    rows = [("Parking required", p.required_spaces, "spaces (not in hospital code — check local requirements)"),
            ("Surface capacity", p.surface_capacity, "spaces"), ("Surface parking provided", p.surface_spaces, "spaces"),
            ("Basement parking (shortfall)", p.basement_spaces, "spaces"),
            ("Basement parking area", round(p.basement_area), "m²"),
            ("Basement parking levels", p.basement_levels, ""), ("Ambulance bays", p.ambulance_bays, "bays"),
            ("Landscape area", round(p.landscape_area), "m²"),
            ("Open site after footprint & landscape", round(p.open_site_area), "m²")]
    if res.site:
        for z in res.site.zones:
            rows.append((f"Site plan — {z.name}", round(z.rect.area), "m²"))
    return pd.DataFrame(rows, columns=["Item", "Value", "Unit"])


def entrances_table(res: Result) -> pd.DataFrame:
    """Building entrances."""
    if not res.site:
        return pd.DataFrame()
    names = {d.key: d.name for d in res.departments}
    side = {(0, -1): "front (street)", (0, 1): "back", (-1, 0): "left end", (1, 0): "right end"}
    return pd.DataFrame([{"Entrance": e.name, "Serves": names.get(e.dept_key or "", "—"),
                          "Facade": side.get((round(e.dx), round(e.dy)), ""), "x (m)": round(e.x, 1),
                          "y (m)": round(e.y, 1)} for e in res.site.entrances])


def lox_table(res: Result) -> pd.DataFrame:
    """LOX tank setbacks: code requirement vs distance on the site plan."""
    if not res.site:
        return pd.DataFrame()
    return pd.DataFrame([{"Distance from LOX tank to": c.feature, "Required m (code)": c.required_m,
                          "On site plan m": c.provided_m, "OK": "yes" if c.ok else "NO", "Source": c.source}
                         for c in res.site.lox_checks])


def flows_table(res: Result) -> pd.DataFrame:
    """Movement routes."""
    return pd.DataFrame([{"Route": f.name, "Path": " → ".join(f.nodes), "Walk m": round(f.horizontal_m),
                          "Lift rides": f.lift_rides, "Floors": f.floors_travelled, "Time min": round(f.time_min, 1),
                          "Lift": f.hops[0].lift if f.hops else "—", "Note": f.description} for f in res.flows])


def distances_table(res: Result) -> pd.DataFrame:
    """Travel between key departments."""
    return pd.DataFrame([{"From": d.origin, "To": d.destination, "Walk m": d.horizontal_m, "Floors": d.floors,
                          "Time min": d.time_min, "Code limit": d.limit or "—",
                          "OK": "" if d.ok is None else ("yes" if d.ok else "NO")} for d in res.distances])


def gas_summary_table(res: Result) -> pd.DataFrame:
    """Outlets and design flow per gas."""
    g = res.gases
    if not g:
        return pd.DataFrame()
    return pd.DataFrame([{"Gas": info["name"], "Symbol": info["short"], "Terminal units": g.totals_outlets.get(k, 0),
                          "Design flow L/min": round(g.totals_flow_lpm.get(k, 0.0))}
                         for k, info in g.gases.items() if g.totals_outlets.get(k)])


def gas_outlets_table(res: Result) -> pd.DataFrame:
    """Terminal units and design flow per department and floor."""
    g = res.gases
    if not g:
        return pd.DataFrame()
    keys = [k for k in g.gases if g.totals_outlets.get(k)]
    rows = []
    for r in sorted(g.rows, key=lambda r: (-r.floor, r.department)):
        row: dict[str, Any] = {"Floor": floor_name(r.floor), "Department": r.department, "Area type": r.area_type}
        for k in keys:
            row[f"{g.gases[k]['short']} outlets"] = r.outlets.get(k) or None
        for k in keys:
            row[f"{g.gases[k]['short']} L/min"] = r.design_flow_lpm.get(k) or None
        rows.append(row)
    return pd.DataFrame(rows)


def gas_o2_calc_table(res: Result) -> pd.DataFrame:
    """How the oxygen flow of each department and floor was worked out (Table 13, per unit)."""
    g = res.gases
    if not g:
        return pd.DataFrame()
    return pd.DataFrame([{"Floor": floor_name(r.floor), "Department": r.department, "Beds / rooms": r.positions,
                          "O₂ flow L/min": r.design_flow_lpm.get("O2"), "Calculation": " · ".join(r.o2_calc)}
                         for r in sorted(g.rows, key=lambda r: (-r.floor, r.department))])


def gas_reference_table() -> pd.DataFrame:
    """Reference outlets per bed / room (slide 7)."""
    from .gases import load_gas_config, reference_rows
    return pd.DataFrame(reference_rows(load_gas_config()))


def gas_plant_table(res: Result) -> pd.DataFrame:
    """Sources, plant, valves and alarms."""
    g = res.gases
    if not g:
        return pd.DataFrame()
    rows = [{"Gas": g.gases.get(p.gas, {}).get("short", p.gas), "Item": p.item, "Value": p.value, "Basis": p.basis}
            for p in g.plant]
    rows += [{"Gas": "all", "Item": "Zone valve boxes", "Value": str(g.zone_valves),
              "Basis": "1 per department per floor + 1 per operating / C-section room"},
             {"Gas": "all", "Item": "Area alarms", "Value": str(g.area_alarms), "Basis": "1 per zone (department/floor)"},
             {"Gas": "all", "Item": "Master alarms", "Value": str(g.master_alarms),
              "Basis": "plant room + continuously staffed point"},
             {"Gas": "all", "Item": "Risers", "Value": str(len(g.riser_points)),
              "Basis": "1 per wing, in the lift core riser"},
             {"Gas": "all", "Item": "Plant location", "Value": floor_name(g.plant_floor),
              "Basis": "with the MEP plant rooms; LOX tank outside on the site"}]
    return pd.DataFrame(rows)


def validation_table(res: Result) -> pd.DataFrame:
    """Validation messages except plain OKs."""
    return pd.DataFrame([{"Level": m.level, "Message": m.message, "Why": m.why, "What to change": m.fix}
                         for m in res.validation.messages if m.level != "ok"])


def all_tables(res: Result, std: Standards) -> dict[str, pd.DataFrame]:
    """Every table, keyed by sheet name (order = sheet order after the Summary)."""
    return {"Departments": department_table(res), "Floors": floor_table(res), "Beds": bed_table(res),
            "Units": units_table(res), "Room schedule": room_table(res, std), "Rooms on plans": room_layout_table(res),
            "Cores": core_table(res), "Parking & site": parking_table(res), "Entrances": entrances_table(res),
            "Routes": flows_table(res), "Travel distances": distances_table(res),
            "Gas summary": gas_summary_table(res), "Gas outlets": gas_outlets_table(res),
            "Gas O2 flow": gas_o2_calc_table(res), "Gas reference": gas_reference_table(),
            "Gas plant": gas_plant_table(res), "LOX setbacks": lox_table(res), "Messages": validation_table(res)}


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------
HEAD_FILL = "1F4E79"
BAND_FILL = "F2F6FA"
TOTAL_COLS = {"Departments": ["Net m²", "Gross m²", "% of GFA", "Beds"], "Floors": ["Floor area m²",
                                                                                   "Departments m²", "Cores m²",
                                                                                   "Circulation m²", "Free m²"],
              "Room schedule": ["Count", "Total m²"], "Units": ["Beds"], "Gas summary": ["Terminal units",
                                                                                        "Design flow L/min"]}


def to_excel(res: Result, std: Standards) -> bytes:
    """Formatted workbook: Summary first, then one styled sheet per table."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    thin = Side(style="thin", color="B7C3CF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor=HEAD_FILL)
    band = PatternFill("solid", fgColor=BAND_FILL)
    wrap = Alignment(wrap_text=True, vertical="top")

    def setup_print(ws: Any, title: str) -> None:
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_options.gridLines = False
        ws.oddHeader.left.text = f"{project_title(res)} — {title}"
        ws.oddFooter.left.text = DISCLAIMER[:120]
        ws.oddFooter.right.text = "Page &P of &N"

    def write_df(ws: Any, df: pd.DataFrame, r0: int, totals: Optional[list[str]] = None) -> int:
        cols = list(df.columns)
        for j, c in enumerate(cols, 1):
            cell = ws.cell(row=r0, column=j, value=c)
            cell.font, cell.fill, cell.border = head_font, head_fill, border
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        for i, (_, row) in enumerate(df.iterrows(), 1):
            for j, c in enumerate(cols, 1):
                v = row[c]
                if isinstance(v, float) and pd.isna(v):
                    v = None
                cell = ws.cell(row=r0 + i, column=j, value=v)
                cell.border = border
                cell.alignment = wrap if isinstance(v, str) and len(v) > 30 else Alignment(vertical="top")
                if isinstance(v, float):
                    cell.number_format = "#,##0.0" if abs(v) < 1000 else "#,##0"
                elif isinstance(v, int) and not isinstance(v, bool):
                    cell.number_format = "#,##0"
                if i % 2 == 0:
                    cell.fill = band
        last = r0 + len(df)
        if totals and len(df):
            tr = last + 1
            ws.cell(row=tr, column=1, value="Total").font = Font(bold=True)
            for j, c in enumerate(cols, 1):
                cell = ws.cell(row=tr, column=j)
                cell.border = Border(top=Side(style="medium", color=HEAD_FILL))
                if c in totals:
                    L = get_column_letter(j)
                    cell.value = f"=SUM({L}{r0 + 1}:{L}{last})"
                    cell.number_format = "#,##0"
                    cell.font = Font(bold=True)
            last = tr
        return last

    def widths(ws: Any, df: pd.DataFrame, start_col: int = 1) -> None:
        for j, c in enumerate(df.columns, start_col):
            vals = [len(str(c))] + [len(str(v)) for v in df[c].tolist() if v is not None]
            ws.column_dimensions[get_column_letter(j)].width = min(max(10, max(vals) + 2), 55)

    # --- Summary sheet --------------------------------------------------------
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = project_title(res)
    ws["A1"].font = Font(bold=True, size=16, color=HEAD_FILL)
    ws["A2"] = f"{APP_NAME} · {res.settings.project_type} · generated {date.today().isoformat()}"
    ws["A2"].font = Font(italic=True, color="555555")
    ws["A3"] = f"Status: {res.status}"
    ws["A3"].font = Font(bold=True, color="1B5E20" if res.status == "Feasible" else "9C2A00")
    r = 5
    for title, df in (("Inputs", inputs_table(res)), ("Key results", kpi_table(res)), ("Beds", bed_table(res)),
                      ("Medical gases", gas_summary_table(res))):
        if df.empty:
            continue
        ws.cell(row=r, column=1, value=title).font = Font(bold=True, size=12, color=HEAD_FILL)
        r = write_df(ws, df, r + 1) + 2
    ws.cell(row=r, column=1, value=DISCLAIMER).font = Font(italic=True, color="9C2A00")
    ws.cell(row=r + 1, column=1, value=GAS_BANNER).font = Font(italic=True, color="555555", size=9)
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 34
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 18
    setup_print(ws, "Summary")

    # --- Other sheets -----------------------------------------------------------
    for name, df in all_tables(res, std).items():
        if df is None or df.empty:
            continue
        sh = wb.create_sheet(name[:31].replace("/", "-"))
        sh["A1"] = name
        sh["A1"].font = Font(bold=True, size=13, color=HEAD_FILL)
        last = write_df(sh, df, 3, TOTAL_COLS.get(name))
        sh.freeze_panes = "B4" if len(df.columns) > 3 else "A4"
        sh.auto_filter.ref = f"A3:{get_column_letter(len(df.columns))}{3 + len(df)}"
        widths(sh, df)
        sh.row_dimensions[3].height = 30
        setup_print(sh, name)
        sh.print_title_rows = "3:3"
        _ = last
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Static images (kaleido) with a timeout so a broken renderer never blocks
# ---------------------------------------------------------------------------
_KALEIDO_READY = False


def _configure_kaleido() -> None:
    """Make kaleido work when the install path has non-ASCII characters (e.g. Arabic folder names).

    kaleido 0.2.1 cannot load plotly.min.js from such a path, so the file is
    copied once to an ASCII temp folder and kaleido is pointed at the copy.
    """
    global _KALEIDO_READY
    if _KALEIDO_READY:
        return
    _KALEIDO_READY = True
    try:
        import os
        import shutil
        import tempfile

        import plotly
        import plotly.io as pio

        scope = pio.kaleido.scope
        if scope is None:
            return
        scope.mathjax = False
        src = os.path.join(os.path.dirname(plotly.__file__), "package_data", "plotly.min.js")
        if src.isascii() or not os.path.exists(src):
            return
        candidates = [tempfile.gettempdir(), os.environ.get("PUBLIC", ""), os.environ.get("SystemDrive", "C:") + os.sep]
        for base in candidates:
            if not base or not base.isascii():
                continue
            try:
                dst_dir = os.path.join(base, "hospital_planner_kaleido")
                os.makedirs(dst_dir, exist_ok=True)
                dst = os.path.join(dst_dir, f"plotly-{plotly.__version__}.min.js")
                if not os.path.exists(dst):
                    shutil.copyfile(src, dst)
                scope.plotlyjs = dst
                return
            except OSError:
                continue
        scope.plotlyjs = "https://cdn.plot.ly/plotly-2.35.2.min.js"  # last resort (needs internet)
    except Exception as exc:  # noqa: BLE001
        log.warning("kaleido configuration failed: %s", exc)


def figure_png(fig: Any, width: int = 1000, height: int = 600, timeout: float = 60.0, scale: float = 1.0
               ) -> Optional[bytes]:
    """Render a Plotly figure to PNG with kaleido; None if it fails or times out."""
    _configure_kaleido()
    out: dict[str, Any] = {}

    def work() -> None:
        try:
            out["png"] = fig.to_image(format="png", width=width, height=height, scale=scale)
        except Exception as exc:  # noqa: BLE001 - renderer errors vary by platform
            out["err"] = exc

    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(timeout)
    if "png" in out:
        return out["png"]
    log.warning("static image export failed: %s", out.get("err", "timeout"))
    return None


def plan_size(res: Result, floor_index: int, width: int = 1600) -> tuple[int, int]:
    f = res.floor(floor_index)
    assert f is not None
    ratio = (f.bounding_depth + 29) / (f.width + 28)
    return width, int(min(max(420, width * ratio + 150), 1300))


def report_images(res: Result) -> dict[str, Optional[bytes]]:
    """All static images for the PDF (3D uses the axonometric drawing; kaleido has no WebGL here)."""
    from . import viz

    imgs: dict[str, Optional[bytes]] = {"area_by_floor": figure_png(viz.area_by_floor(res), 1000, 420)}
    if imgs["area_by_floor"] is None:  # renderer unavailable: do not wait on every figure
        return imgs
    all_flows = [f.key for f in res.flows]
    for f in res.floors:
        w, h = plan_size(res, f.index)
        imgs[f"plan_{f.index + 100:03d}"] = figure_png(viz.floor_plan(res, f.index, flows=all_flows, height=h), w, h,
                                                        scale=1.4)
    imgs["section"] = figure_png(viz.section_flows(res, all_flows, height=620), 1500, 620, scale=1.3)
    imgs["massing"] = figure_png(viz.massing_axonometric(res, height=760), 1200, 760)
    if res.site:
        imgs["site"] = figure_png(viz.site_plan(res, height=900), 1200, 900, scale=1.3)
    if res.gases and res.gases.rows:
        imgs["gas_floor"] = figure_png(viz.gas_outlets_by_floor(res), 1000, 380)
        imgs["gas_riser"] = figure_png(viz.gas_riser_diagram(res, height=520), 1200, 520, scale=1.3)
    return imgs


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def _esc(x: Any) -> str:
    return (str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("✓", "OK").replace("✗", "NO").replace("≥", "&gt;=").replace("≤", "&lt;=")
            .replace("→", "-&gt;").replace("—", "-").replace("–", "-").replace("×", "x").replace("²", "2")
            .replace("³", "3").replace("₂", "2").replace("Σ", "sum ").replace("÷", "/").replace("−", "-")
            .replace("…", "..."))


def _fmt(v: Any) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float):
        if abs(v) >= 1000:
            return f"{v:,.0f}"
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    if isinstance(v, int) and not isinstance(v, bool):
        return f"{v:,}"
    return str(v)


def to_pdf(res: Result, std: Standards, images: dict[str, Optional[bytes]]) -> bytes:
    """PDF report for the receiving engineer.

    1 cover · 2 summary · 3 beds & units · 4 departments · 5 floors (plan + table per floor) ·
    6 movement (section, routes, distances) · 7 3D · 8 site & LOX · 9 medical gases ·
    10 cores & parking · 11 room appendix · 12 notes.
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Image, KeepTogether, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    buf = io.BytesIO()
    page = landscape(A4)
    title = project_title(res)
    doc = SimpleDocTemplate(buf, pagesize=page, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=16 * mm,
                            bottomMargin=14 * mm, title=f"{title} — space planning report", author=APP_NAME)
    ss = getSampleStyleSheet()
    navy = colors.HexColor("#" + HEAD_FILL)
    small = ParagraphStyle("small", parent=ss["BodyText"], fontSize=7.2, leading=8.8)
    body = ParagraphStyle("body", parent=ss["BodyText"], fontSize=9, leading=11.5)
    warn = ParagraphStyle("warn", parent=body, textColor=colors.HexColor("#9c2a00"))
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], textColor=navy, fontSize=17, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=navy, fontSize=13, spaceBefore=4, spaceAfter=4)
    h3 = ParagraphStyle("h3", parent=ss["Heading3"], textColor=navy, fontSize=10.5, spaceBefore=2, spaceAfter=2)
    big = ParagraphStyle("big", parent=ss["Title"], textColor=navy, fontSize=26, leading=32)
    avail_w = page[0] - 24 * mm
    avail_h = page[1] - 30 * mm
    story: list[Any] = []

    def table(df: pd.DataFrame, col_w: Optional[list[float]] = None, max_rows: int = 600) -> None:
        if df is None or df.empty:
            story.append(Paragraph("(none)", small))
            return
        df = df.head(max_rows)
        data = [[Paragraph(f"<b>{_esc(c)}</b>", ParagraphStyle("th", parent=small, textColor=colors.white))
                 for c in df.columns]]
        for _, row in df.iterrows():
            data.append([Paragraph(_esc(_fmt(v)), small) for v in row.tolist()])
        n = len(df.columns)
        widths = [avail_w * w for w in col_w] if col_w else [avail_w / n] * n
        t = LongTable(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy),
                               ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#b0b7bf")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#" + BAND_FILL)])]))
        story.append(t)
        story.append(Spacer(1, 3 * mm))

    def image(key: str, max_w: float, max_h: float) -> None:
        png = images.get(key)
        if not png:
            story.append(Paragraph(f"(drawing '{key}' not available — the static image renderer failed)", small))
            return
        from reportlab.lib.utils import ImageReader
        iw, ih = ImageReader(io.BytesIO(png)).getSize()
        k = min(max_w / iw, max_h / ih)
        story.append(Image(io.BytesIO(png), width=iw * k, height=ih * k))
        story.append(Spacer(1, 2 * mm))

    def kv_grid(rows: list[tuple[str, str]], cols: int = 2) -> None:
        cells = [[Paragraph(f"<font color='#555555'>{_esc(k)}</font><br/><b>{_esc(v)}</b>", body) for k, v in
                  rows[i:i + cols]] for i in range(0, len(rows), cols)]
        if cells and len(cells[-1]) < cols:
            cells[-1] += [""] * (cols - len(cells[-1]))
        t = Table(cells, colWidths=[avail_w / cols] * cols)
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#b0b7bf")),
                               ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d5dbe1")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        story.append(t)
        story.append(Spacer(1, 3 * mm))

    m, b, i_ = res.massing, res.beds, res.inputs
    # 1 cover
    story.append(Spacer(1, 30 * mm))
    story.append(Paragraph(_esc(title), big))
    story.append(Paragraph("Hospital space-planning report (pre-design)", h2))
    story.append(Spacer(1, 6 * mm))
    kv_grid([("Land area", f"{i_.land_area_m2:,.0f} m²"), ("Allowed building percentage", f"{i_.coverage_pct:g} %"),
             ("Height limit", f"{i_.height_limit_m:g} m"), ("Patients per day (census)", f"{i_.patients:g}"),
             ("Project type", res.settings.project_type), ("Status", res.status),
             ("Date", date.today().isoformat()), ("Prepared with", APP_NAME)], cols=4)
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph(
        "Contents: 1 summary · 2 beds & units · 3 departments · 4 floor plans with rooms, doors, entrances and "
        "movement routes · 5 vertical movement (section), routes and travel distances · 6 3D massing · 7 site & LOX "
        "tank · 8 medical gases · 9 cores & parking · 10 room schedule · 11 notes.", body))
    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph(_esc(DISCLAIMER), warn))
    story.append(PageBreak())

    # 2 summary
    story.append(Paragraph("1. Summary", h1))
    kv = [("Total beds", f"{b.total_beds}" + (f" + {b.nicu_cots} NICU cots" if b.nicu_cots else "")),
          ("GFA", f"{m.gfa:,.0f} m²"), ("Footprint", f"{m.footprint:,.0f} m² of max {m.max_footprint:,.0f}"),
          ("Floors", f"{m.floors_above} above ground" + (f" + {m.basement_levels} basement" if m.basement_levels
                                                          else "")),
          ("Height", f"{m.height:.1f} m (limit {i_.height_limit_m:g} m)"), ("GFA per bed", f"{res.gfa_per_bed:,.0f} m²"),
          ("Coverage used", f"{m.coverage_used_pct:.1f} %"), ("FAR", f"{m.far:.2f}"),
          ("Plate", f"{m.wings} wing(s) × {m.plate_length:,.1f} × {m.plate_depth:,.1f} m"),
          ("Lifts / stairs", f"{res.cores.lifts.total} / {res.cores.stairs}"),
          ("Parking", f"{res.parking.required_spaces} spaces ({res.parking.basement_spaces} in basement)"),
          ("Status", res.status)]
    if res.gases:
        kv.append(("Medical gas outlets", f"{sum(res.gases.totals_outlets.values()):,}"))
        kv.append(("Oxygen per month (code)", f"{res.gases.o2_monthly_m3[0]:,.0f}–{res.gases.o2_monthly_m3[1]:,.0f} m³"))
    kv_grid(kv, cols=4)
    image("area_by_floor", avail_w * 0.75, avail_h * 0.42)
    vt = validation_table(res)
    if not vt.empty:
        story.append(Paragraph("Messages", h3))
        table(vt, [0.08, 0.42, 0.25, 0.25])
    story.append(PageBreak())

    # 3 beds
    story.append(Paragraph("2. Beds and nursing units", h1))
    table(bed_table(res), [0.5, 0.5])
    table(units_table(res), [0.4, 0.15, 0.15, 0.3])
    story.append(PageBreak())

    # 4 departments
    story.append(Paragraph("3. Departments", h1))
    table(department_table(res), [0.14, 0.1, 0.09, 0.27, 0.06, 0.07, 0.07, 0.1, 0.05, 0.05])
    story.append(Paragraph("Floor area balance", h3))
    table(floor_table(res), [0.05, 0.1, 0.06, 0.07, 0.08, 0.06, 0.07, 0.06, 0.06, 0.39])
    story.append(PageBreak())

    # 5 per floor
    story.append(Paragraph("4. Floor plans", h1))
    story.append(Paragraph(
        "Each plan shows the departments (outline) with their rooms (shaded), department support and circulation "
        "(lighter), doors to the main corridor (dark marks), cores (LIFTS = lift core with an X per shaft symbol, "
        "STAIR = stair core), bridge links across the light courts, entrances (red arrows on the ground floor) and "
        "the movement routes (coloured lines with arrows; triangles = lift up / down). Street at the bottom.", body))
    for f in sorted(res.floors, key=lambda f: f.index):
        story.append(PageBreak())
        story.append(Paragraph(f"{_esc(f.name)} ({floor_name(f.index)}) — {f.area:,.0f} m², used "
                               f"{f.utilization:.0%}", h2))
        image(f"plan_{f.index + 100:03d}", avail_w, avail_h * 0.74)
        story.append(KeepTogether([]))
        table(floor_departments_table(res, f.index), [0.3, 0.12, 0.08, 0.1, 0.4])
    story.append(PageBreak())

    # 6 movement
    story.append(Paragraph("5. Movement: vertical section, routes and travel distances", h1))
    image("section", avail_w, avail_h * 0.55)
    table(flows_table(res), [0.13, 0.33, 0.06, 0.06, 0.05, 0.06, 0.08, 0.23])
    story.append(Paragraph("Travel between key departments (bed lift, stretcher speed)", h3))
    table(distances_table(res), [0.2, 0.2, 0.08, 0.06, 0.08, 0.3, 0.08])
    story.append(PageBreak())

    # 7 3D
    story.append(Paragraph("6. 3D massing", h1))
    image("massing", avail_w, avail_h * 0.9)
    story.append(PageBreak())

    # 8 site
    story.append(Paragraph("7. Site plan, entrances and liquid-oxygen tank", h1))
    image("site", avail_w * 0.62, avail_h * 0.8)
    table(entrances_table(res), [0.35, 0.25, 0.2, 0.1, 0.1])
    story.append(Paragraph("LOX tank setbacks (Egyptian code)", h3))
    table(lox_table(res), [0.3, 0.13, 0.13, 0.08, 0.36])
    story.append(PageBreak())

    # 9 gases
    if res.gases:
        g = res.gases
        story.append(Paragraph("8. Medical gases (pre-design)", h1))
        story.append(Paragraph(_esc(GAS_BANNER), warn))
        story.append(Spacer(1, 2 * mm))
        table(gas_summary_table(res), [0.4, 0.15, 0.2, 0.25])
        table(gas_plant_table(res), [0.07, 0.3, 0.25, 0.38])
        image("gas_riser", avail_w, avail_h * 0.5)
        image("gas_floor", avail_w * 0.7, avail_h * 0.35)
        story.append(Paragraph("Terminal units and design flow per department and floor", h3))
        go_ = gas_outlets_table(res)
        table(go_, [0.05, 0.16, 0.07] + [0.72 / max(len(go_.columns) - 3, 1)] * (len(go_.columns) - 3))
        story.append(Paragraph("Oxygen flow — Table 13 applied to each unit (slides 5–6)", h3))
        table(gas_o2_calc_table(res), [0.05, 0.16, 0.07, 0.08, 0.64])
        story.append(Paragraph("Reference: outlets per bed / room (slide 7; optional = circled on the slide)", h3))
        table(gas_reference_table())
        for n in g.notes:
            story.append(Paragraph("• " + _esc(n), small))
        story.append(PageBreak())

    # 10 cores & parking
    story.append(Paragraph("9. Cores, circulation and parking", h1))
    table(core_table(res), [0.3, 0.2, 0.5])
    table(parking_table(res), [0.4, 0.2, 0.4])
    story.append(PageBreak())

    # 11 rooms
    story.append(Paragraph("10. Room schedule (areas from the Egyptian code)", h1))
    table(room_table(res, std), [0.13, 0.22, 0.05, 0.06, 0.07, 0.09, 0.2, 0.18])
    story.append(PageBreak())

    # 12 notes
    story.append(Paragraph("11. Notes and basis", h1))
    for line in references_text(std):
        story.append(Paragraph("• " + _esc(line), body))
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(_esc(DISCLAIMER), warn))

    def decorate(canvas: Any, d: Any) -> None:
        canvas.saveState()
        n = canvas.getPageNumber()
        if n > 1:
            canvas.setFillColor(navy)
            canvas.rect(0, page[1] - 9 * mm, page[0], 9 * mm, stroke=0, fill=1)
            canvas.setFillColor(colors.white)
            canvas.setFont("Helvetica-Bold", 9)
            canvas.drawString(12 * mm, page[1] - 6 * mm, _esc(title).replace("&amp;", "&"))
            canvas.setFont("Helvetica", 8)
            canvas.drawRightString(page[0] - 12 * mm, page[1] - 6 * mm,
                                   f"Space-planning report · {date.today().isoformat()}")
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.setFont("Helvetica", 6.8)
        canvas.drawString(12 * mm, 7 * mm, _esc(DISCLAIMER).replace("&amp;", "&")[:170])
        canvas.drawRightString(page[0] - 12 * mm, 7 * mm, f"Page {n}")
        canvas.restoreState()

    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return buf.getvalue()


def references_text(std: Standards) -> list[str]:
    """Basis of the numbers: Egyptian code parts and the planning assumptions."""
    meta = std.meta
    return [
        f"Egyptian code: {meta.get('code_name_ar', '')} — {meta.get('code_name_en', '')}. "
        f"Issuer: {meta.get('issuer', '')}. Legal basis: {meta.get('legal_basis', '')}.",
        "P1 = Part 1 (code 360 – 603/1): new general / central / private hospitals. P2 = Part 2: specialised "
        "hospitals, safe environment, engineering networks & service spaces. P3 = Part 3: relaxed minimums for "
        "upgrading EXISTING hospitals only.",
        "Every room area, unit size, lift and stair rule, corridor width, the L&D → theatre travel limit, the "
        "oxygen-volume formula and the LOX tank setbacks are Egyptian-code values (config/standards.yaml) and are "
        "used unchanged; the room schedule lists the clause of each room.",
        "Values the code does not give (occupancy, bed mix, grossing factors, floor heights, parking, plate depth, "
        "travel speeds, site setbacks) are planning assumptions from config/supplementary_assumptions.yaml; medical "
        "gas terminal units, flows and plant follow the HTM 02-01 method (config/medical_gases.yaml). Both are "
        "marked 'not verified' and must be confirmed.",
        "Escape stairs: the code limit of 35 m between stairs must also be checked against the Egyptian fire code.",
        "Plans are schematic block-and-room layouts for programming, not architectural or construction drawings.",
    ]


# ---------------------------------------------------------------------------
# JSON project files
# ---------------------------------------------------------------------------
def project_to_json(inputs: dict[str, Any], settings: Settings) -> str:
    """Serialise the project (the four inputs and the sidebar choices)."""
    payload = {"app": "hospital_planner", "version": PROJECT_FILE_VERSION, "inputs": inputs,
               "settings": settings.model_dump()}
    return json.dumps(payload, indent=2, ensure_ascii=False)


def project_from_json(text: str | bytes) -> dict[str, Any]:
    """Parse and validate a project file. Raises ValueError with a readable message."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"not a valid JSON file: {exc.msg}") from exc
    if not isinstance(data, dict) or data.get("app") != "hospital_planner":
        raise ValueError("this file is not a hospital planner project")
    inputs = data.get("inputs") or {}
    if not isinstance(inputs, dict):
        raise ValueError("inputs must be an object")
    raw = dict(data.get("settings") or {})
    if raw.pop("use_basement", False) and not raw.get("basement_departments"):  # version-1 files
        raw["basement_departments"] = ["kitchen", "laundry", "stores", "maintenance", "mep_plant"]
    raw.pop("start_year", None)
    try:
        settings = Settings(**raw)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"invalid settings: {exc}") from exc
    return {"inputs": inputs, "settings": settings}
