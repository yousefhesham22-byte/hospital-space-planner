"""Shared Streamlit helpers: session state, cached calculation, sidebar, messages, footer.

All planning logic lives in ``core``; this module only wires it to the UI.
"""
from __future__ import annotations

import json
from typing import Any, Optional

import streamlit as st

from core.export import DISCLAIMER, project_from_json, project_to_json
from core.models import (PROJECT_NEW, PROJECT_UPGRADE, TOGGLEABLE_DEPARTMENTS, Result, Settings, Standards,
                         ValidationMessage, ValidationReport)
from core.pipeline import example_inputs, prepare_standards, run_project

INPUT_KEYS = ("land_area_m2", "coverage_pct", "height_limit_m", "patients")
INPUT_META = {
    "land_area_m2": dict(label="Land area (m²)", step=500.0, fmt="%.0f", min=0.0,
                         help="Net site area you can build on, in m². Typical for a general hospital: "
                              "5,000 – 100,000 m²."),
    "coverage_pct": dict(label="Allowed building percentage (%)", step=1.0, fmt="%.1f", min=0.0,
                         help="Maximum ground coverage = building footprint ÷ land × 100. Typical: 30 – 60 %."),
    "height_limit_m": dict(label="Height limit (m)", step=1.0, fmt="%.1f", min=0.0,
                           help="Maximum building height above ground. Typical: 15 – 60 m."),
    "patients": dict(label="Patients per day (in-patient census)", step=5.0, fmt="%.0f", min=0.0,
                     help="Average number of in-patients occupying beds at the same time (not outpatient "
                          "visits). Beds = patients ÷ target occupancy. Supported: 10 – 3,000."),
}

#: Department checklist: (label, toggle key or None = always included, basement key or None = not allowed)
DEPT_ROWS: dict[str, list[tuple[str, Optional[str], Optional[str]]]] = {
    "Clinical": [("Emergency", None, None), ("Radiology / imaging", None, None),
                 ("Outpatients (OPD)", None, None), ("Dental clinics (in OPD)", "dental", None),
                 ("Operating theatres + PACU", None, None), ("ICU", None, None), ("Cardiac cath lab", "cath_lab", None),
                 ("Laboratory", None, None), ("Pharmacy", None, None)],
    "In-patient": [("General wards", None, None), ("Maternity, L&D and NICU", "maternity_nicu", None),
                   ("Paediatric ward", "paediatrics", None), ("Burns unit", "burns", None)],
    "Support & services": [("Main entrance & lobby", None, None), ("Admission & records", None, None),
                           ("Administration", None, None), ("CSSD (sterile supply)", None, "cssd"),
                           ("Kitchen", "kitchen", "kitchen"), ("Laundry", "laundry", "laundry"),
                           ("Stores", None, "stores"), ("Maintenance", None, "maintenance"),
                           ("Morgue", "morgue", "morgue"), ("Staff facilities", None, "staff_facilities"),
                           ("MEP plant", None, "mep_plant")],
}
STATUS_BADGE = {"Feasible": ("Feasible", "green", ":material/check_circle:"),
                "Feasible with warnings": ("Feasible with warnings", "orange", ":material/warning:"),
                "Not feasible": ("Not feasible", "red", ":material/cancel:"),
                "Invalid inputs": ("Invalid inputs", "red", ":material/error:")}


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
def _widget_defaults(inputs: dict[str, Any], s: Settings) -> dict[str, Any]:
    out: dict[str, Any] = {f"w_{k}": (float(inputs[k]) if inputs.get(k) is not None else None) for k in INPUT_KEYS}
    out["w_name"] = s.project_name
    out["w_type"] = s.project_type
    out["w_gas_opt"] = s.gas_optional_outlets
    for rows in DEPT_ROWS.values():
        for _, tog, bsm in rows:
            if tog:
                out[f"inc_{tog}"] = bool(s.departments_enabled.get(tog, True))
            if bsm:
                out[f"bsm_{bsm}"] = bsm in s.basement_departments
    return out


def init_state() -> None:
    """Create every session-state key once."""
    ss = st.session_state
    if "inputs" not in ss:
        ss.inputs = example_inputs()
        ss.settings = Settings().model_dump()
        for k, v in _widget_defaults(ss.inputs, Settings()).items():
            ss[k] = v


def settings() -> Settings:
    """Committed settings."""
    return Settings(**st.session_state.settings)


def _read_widgets() -> tuple[dict[str, Any], Settings]:
    ss = st.session_state
    inputs = {k: ss.get(f"w_{k}") for k in INPUT_KEYS}
    enabled = {k: True for k in TOGGLEABLE_DEPARTMENTS}
    basement: list[str] = []
    for rows in DEPT_ROWS.values():
        for _, tog, bsm in rows:
            inc = bool(ss.get(f"inc_{tog}", True)) if tog else True
            if tog:
                enabled[tog] = inc
            if bsm and inc and ss.get(f"bsm_{bsm}", False):
                basement.append(bsm)
    s = Settings(project_type=ss.get("w_type", PROJECT_NEW), departments_enabled=enabled,
                 basement_departments=basement, project_name=str(ss.get("w_name") or "").strip(),
                 gas_optional_outlets=bool(ss.get("w_gas_opt", False)))
    return inputs, s


def commit() -> None:
    """Calculate: copy the sidebar widgets into the committed project."""
    inputs, s = _read_widgets()
    st.session_state.inputs = inputs
    st.session_state.settings = s.model_dump()


def load_example() -> None:
    """Callback: put the worked example into the sidebar and calculate it."""
    ss = st.session_state
    for k, v in _widget_defaults(example_inputs(), Settings(project_name=ss.get("w_name", ""))).items():
        ss[k] = v
    commit()


def load_project() -> None:
    """Callback: read an uploaded project file into the sidebar and calculate it."""
    ss = st.session_state
    f = ss.get("project_upload")
    if f is None:
        return
    try:
        data = project_from_json(f.getvalue())
    except ValueError as exc:
        ss.load_error = str(exc)
        return
    ss.load_error = ""
    for k, v in _widget_defaults(data["inputs"], data["settings"]).items():
        ss[k] = v
    commit()


# ---------------------------------------------------------------------------
# Cached calculation
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False, max_entries=32)
def _compute(inputs_json: str, settings_json: str) -> tuple[Optional[Result], ValidationReport]:
    return run_project(json.loads(inputs_json), Settings.model_validate_json(settings_json))


def result() -> tuple[Optional[Result], ValidationReport]:
    """Result of the committed project (never raises); None when the inputs cannot work."""
    ss = st.session_state
    try:
        res, rep = _compute(json.dumps(ss.inputs, sort_keys=True, default=str), settings().model_dump_json())
        return (None if rep.errors else res), rep
    except Exception as exc:  # never show a raw traceback
        rep = ValidationReport()
        rep.messages.append(ValidationMessage(level="error", code="internal", message="The calculation failed.",
                                              why=f"{type(exc).__name__}: {exc}",
                                              fix="Check the inputs, or load the example."))
        return None, rep


@st.cache_data(show_spinner=False, max_entries=4)
def _std(settings_json: str) -> Standards:
    return prepare_standards(Settings.model_validate_json(settings_json))


def standards() -> Standards:
    """Standards used by the committed project (project type applied)."""
    return _std(settings().model_dump_json())


# ---------------------------------------------------------------------------
# Small UI pieces
# ---------------------------------------------------------------------------
def source_text(std: Standards, paths: list[str]) -> str:
    """Plain-text sources for tooltips."""
    out = []
    for p in paths:
        if p in std.items:
            it = std.item(p)
            out.append(f"[{it.badge}] {p.split('.', 1)[1]} = {it.value} — {it.reference()}")
    return "\n\n".join(out)


def metric(col: Any, label: str, value: str, res: Result, key: Optional[str] = None, extra_help: str = "") -> None:
    """Metric card whose help tooltip shows the formula and the sources."""
    help_txt = extra_help
    if key and key in res.trace:
        t = res.trace[key]
        help_txt = f"**Formula:** {t.formula}\n\n" + source_text(standards(), t.sources) + (
            f"\n\n{extra_help}" if extra_help else "")
    col.metric(label, value, help=help_txt or None, border=True)


def status_badge(status: str) -> None:
    """Status as a coloured badge with text and icon (not colour alone)."""
    txt, color, icon = STATUS_BADGE.get(status, STATUS_BADGE["Invalid inputs"])
    st.badge(txt, icon=icon, color=color)


def message(m: ValidationMessage) -> None:
    """One validation message as a native alert."""
    body = f"**{m.message}**"
    if m.why:
        body += f"  \nWhy: {m.why}"
    if m.fix:
        body += f"  \nWhat to change: {m.fix}"
    {"error": st.error, "warning": st.warning, "suggestion": st.info, "ok": st.success}[m.level](
        body, icon={"error": ":material/error:", "warning": ":material/warning:", "suggestion": ":material/lightbulb:",
                    "ok": ":material/check:"}[m.level])


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
def _dept_checklist() -> None:
    ss = st.session_state
    st.caption("Include = the department is in the program (locked ones are always needed). "
               "Basement = put it below ground (only back-of-house departments).")
    for group, rows in DEPT_ROWS.items():
        st.markdown(f"**{group}**")
        h1, h2, h3 = st.columns([6, 2, 3], vertical_alignment="bottom")
        h2.caption("Include")
        h3.caption("Basement")
        for label, tog, bsm in rows:
            c1, c2, c3 = st.columns([6, 2, 3], vertical_alignment="center")
            c1.markdown(label)
            if tog:
                c2.checkbox(f"Include {label}", key=f"inc_{tog}", label_visibility="collapsed")
            else:
                c2.checkbox(f"Include {label} (always included)", value=True, disabled=True,
                            key=f"lock_{label}", label_visibility="collapsed")
            if bsm:
                off = bool(tog) and not ss.get(f"inc_{tog}", True)
                c3.checkbox(f"{label} in basement", key=f"bsm_{bsm}", label_visibility="collapsed", disabled=off)


def sidebar(res: Optional[Result], rep: ValidationReport) -> None:
    """Inputs, department checklist, Calculate, status and downloads."""
    ss = st.session_state
    with st.sidebar:
        st.markdown("### :material/local_hospital: Hospital space planner")
        st.text_input("Project name", key="w_name", placeholder="e.g. Al-Amal General Hospital")
        st.markdown("**Required inputs**")
        for k in INPUT_KEYS:
            m = INPUT_META[k]
            st.number_input(m["label"], key=f"w_{k}", min_value=m["min"], step=m["step"], format=m["fmt"],
                            help=m["help"])
        st.selectbox("Project type", [PROJECT_NEW, PROJECT_UPGRADE], key="w_type",
                     help="'Upgrade of existing hospital' uses the relaxed minimums of code Part 3 where they exist.")
        with st.expander("Departments", icon=":material/checklist:", expanded=False):
            _dept_checklist()
        st.checkbox("Optional gas outlets", key="w_gas_opt",
                    help="Add the outlets circled as optional in the gas reference (slide 7): AGSS in endoscopy, "
                         "cath lab and radiology, medical air at in-patient and dialysis beds.")
        b1, b2 = st.columns(2)
        b1.button("Calculate", type="primary", icon=":material/calculate:", on_click=commit, width="stretch")
        b2.button("Example", icon=":material/restart_alt:", on_click=load_example, width="stretch",
                  help="Land 20,000 m², 40 %, 30 m, 150 patients")
        draft, s_draft = _read_widgets()
        if draft != ss.inputs or s_draft.model_dump() != ss.settings:
            st.caption(":material/edit: Changes not calculated yet — press Calculate.")
        st.divider()
        status_badge(res.status if res else "Not feasible" if rep.suggestions else "Invalid inputs")
        if res:
            m = res.massing
            st.caption(f"{res.beds.total_beds} beds · GFA {m.gfa:,.0f} m² · {m.floors_above} floors"
                       + (f" + {m.basement_levels} basement" if m.basement_levels else "") + f" · {m.height:.1f} m")
        if rep.errors or rep.warnings:
            st.caption(f"{len(rep.errors)} error(s), {len(rep.warnings)} warning(s) — shown above the tabs")
        st.divider()
        _downloads(res)


def _downloads(res: Optional[Result]) -> None:
    ss = st.session_state
    st.markdown("**Export**")
    if res is not None:
        from functools import partial

        from core.dxf import to_dxf
        from core.export import project_title, report_images, to_excel, to_pdf

        std = standards()
        stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in project_title(res))[:40] or "hospital"

        def pdf_bytes(r: Result, sd: Standards) -> bytes:
            return to_pdf(r, sd, report_images(r))

        st.download_button("PDF report", data=partial(pdf_bytes, res, std), file_name=f"{stem}_report.pdf",
                           mime="application/pdf", icon=":material/picture_as_pdf:", width="stretch",
                           on_click="ignore", help="Cover, summary, beds, departments, every floor plan with rooms "
                                                   "and routes, section, 3D, site, medical gases, room schedule. "
                                                   "Takes a few seconds.")
        st.download_button("Excel workbook", data=partial(to_excel, res, std), file_name=f"{stem}_tables.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           icon=":material/table_view:", width="stretch", on_click="ignore")
        st.download_button("CAD drawing (DXF)", data=partial(to_dxf, res), file_name=f"{stem}_plans.dxf",
                           mime="application/dxf", icon=":material/architecture:", width="stretch",
                           on_click="ignore", help="Opens in AutoCAD / any CAD program. Units: metres. Site plan + "
                                                   "one schematic plan per floor on named layers.")
    st.download_button("Save project (JSON)", data=project_to_json(dict(ss.inputs), settings()),
                       file_name="hospital_project.json", mime="application/json", icon=":material/save:",
                       width="stretch", on_click="ignore")
    st.file_uploader("Open project (JSON)", type=["json"], key="project_upload", on_change=load_project)
    if ss.get("load_error"):
        st.error(f"Could not open the project: {ss.load_error}", icon=":material/error:")


def footer() -> None:
    """Disclaimer footer."""
    st.divider()
    st.caption(":material/medical_information: " + DISCLAIMER)
