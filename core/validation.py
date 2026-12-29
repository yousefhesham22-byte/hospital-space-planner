"""Input and feasibility checks -> errors / warnings / suggestions.

Every message carries a plain-language *why* and *what to change*.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Optional

from .models import Inputs, Result, Settings, Standards, ValidationMessage, ValidationReport

A = "planning_assumptions."
INPUT_FIELDS: dict[str, tuple[str, str]] = {
    "land_area_m2": ("Total available land area", "m²"),
    "coverage_pct": ("Allowed building percentage", "%"),
    "height_limit_m": ("Height limit", "m"),
    "patients": ("Number of patients", "patients/day"),
}


def _num(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return None if math.isnan(float(raw)) or math.isinf(float(raw)) else float(raw)
    try:
        txt = str(raw).strip().replace(",", "")
        if not txt:
            return None
        v = float(txt)
        return None if math.isnan(v) or math.isinf(v) else v
    except ValueError:
        return None


def validate_inputs(raw: dict[str, Any], std: Standards) -> ValidationReport:
    """Input errors that block the calculation (missing, non-numeric, ≤ 0, out of range)."""
    rep = ValidationReport()
    for key, (label, unit) in INPUT_FIELDS.items():
        val = raw.get(key)
        if val is None or (isinstance(val, str) and not val.strip()):
            rep.messages.append(ValidationMessage(level="error", code="missing", field=key,
                                                  message=f"{label} is missing.",
                                                  why="All four inputs are required.",
                                                  fix=f"Enter {label.lower()} in {unit}."))
            continue
        v = _num(val)
        if v is None:
            rep.messages.append(ValidationMessage(level="error", code="non_numeric", field=key,
                                                  message=f"{label} must be a number (got '{val}').",
                                                  why="The calculation needs a numeric value.",
                                                  fix=f"Type a number in {unit}, without text."))
            continue
        if v <= 0:
            rep.messages.append(ValidationMessage(level="error", code="not_positive", field=key,
                                                  message=f"{label} must be greater than zero.",
                                                  why="A zero or negative value has no physical meaning.",
                                                  fix=f"Enter a positive value in {unit}."))
            continue
        rep.messages.extend(_range_checks(key, v, std))
    return rep


def _range_checks(key: str, v: float, std: Standards) -> list[ValidationMessage]:
    out: list[ValidationMessage] = []
    label, unit = INPUT_FIELDS[key]
    if key == "coverage_pct" and not (1.0 <= v <= 100.0):
        out.append(ValidationMessage(level="error", code="coverage_range", field=key,
                                     message=f"Coverage {v:g}% is outside 1–100%.",
                                     why="Coverage is the footprint as a share of the land.",
                                     fix="Enter a percentage between 1 and 100."))
    elif key == "height_limit_m":
        g = std.f(A + "floor_to_floor_ground")
        if v + 1e-9 < g:
            out.append(ValidationMessage(level="error", code="height_below_ground", field=key,
                                         message=f"Height limit {v:g} m is lower than one ground floor ({g:g} m).",
                                         why="Not even the ground floor fits under this height.",
                                         fix=f"Use a height of at least {g:g} m."))
    elif key == "patients":
        lo = std.f(A + "validation_limits.patients_min")
        hi = std.f(A + "validation_limits.patients_max")
        if not (lo <= v <= hi):
            out.append(ValidationMessage(level="error", code="patients_range", field=key,
                                         message=f"{v:g} patients/day is outside the supported range {lo:g}–{hi:g}.",
                                         why="The planning ratios are meant for general hospitals in this range.",
                                         fix=f"Enter between {lo:g} and {hi:g} patients/day."))
    if not out:
        out.append(ValidationMessage(level="ok", code="input_ok", field=key, message=f"{label}: {v:,.6g} {unit}"))
    return out


def to_inputs(raw: dict[str, Any]) -> Inputs:
    """Convert validated raw values to an Inputs model."""
    return Inputs(**{k: _num(raw.get(k)) for k in INPUT_FIELDS})


def validate_assumptions(std: Standards) -> ValidationReport:
    """Sanity checks on the assumptions read from the config files."""
    rep = ValidationReport()
    mix = sum(std.f(A + f"bed_mix.{k}") for k in ("general_inpatient", "icu", "maternity_postnatal", "paediatric"))
    if abs(mix - 1.0) > 1e-3:
        rep.messages.append(ValidationMessage(level="error", code="bed_mix_sum",
                                              message=f"Bed-mix shares add up to {mix:.3f}, not 1.000.",
                                              why="The bed mix splits the total beds; shares must total 100%.",
                                              fix="Adjust the bed-mix shares in config/standards.yaml."))
    occ = std.f(A + "target_occupancy")
    if not (0.0 < occ <= 1.0):
        rep.messages.append(ValidationMessage(level="error", code="occupancy_range",
                                              message=f"Target occupancy {occ:g} must be between 0 and 1.",
                                              why="Beds = patients ÷ occupancy.", fix="Use e.g. 0.80–0.85."))
    for k in ("departmental_grossing_factor", "building_grossing_factor"):
        if std.f(A + k) < 1.0:
            rep.messages.append(ValidationMessage(level="error", code=f"{k}_low",
                                                  message=f"{k.replace('_', ' ').capitalize()} must be ≥ 1.",
                                                  why="Grossing factors add circulation to net areas.",
                                                  fix="Use a value of 1.0 or more."))
    share = std.f(A + "mep_plant_share_of_gfa")
    if not (0.0 <= share < 0.9):
        rep.messages.append(ValidationMessage(level="error", code="mep_share", message="MEP plant share must be 0–0.9.",
                                              why="It is a share of the GFA.", fix="Use e.g. 0.10."))
    for k in ("floor_to_floor_typical", "floor_to_floor_ground", "max_building_depth_wards", "parking_area_per_space"):
        if std.f(A + k) <= 0:
            rep.messages.append(ValidationMessage(level="error", code=f"{k}_nonpositive",
                                                  message=f"{k.replace('_', ' ')} must be > 0.",
                                                  why="A positive dimension is needed.", fix="Enter a positive value."))
    return rep


def result_warnings(res: Result, std: Standards) -> ValidationReport:
    """Non-blocking warnings on a computed result."""
    rep = ValidationReport()
    tall = std.f(A + "validation_limits.tall_building_floors")
    m = res.massing
    if m.floors_above > tall:
        rep.messages.append(ValidationMessage(level="warning", code="tall",
                                              message=f"Very tall hospital: {m.floors_above} floors (> {tall:g}).",
                                              why="Tall hospitals need more lifts, longer evacuation and cost more.",
                                              fix="Increase the coverage or the land area to lower the building."))
    lo, hi = std.v(A + "gfa_per_bed_benchmark_range")
    gpb = res.gfa_per_bed
    if not (lo <= gpb <= hi):
        rep.messages.append(ValidationMessage(level="warning", code="gfa_per_bed",
                                              message=f"GFA per bed {gpb:,.0f} m² is outside the benchmark {lo}–{hi} m².",
                                              why="The program may be too generous or too tight for a general hospital.",
                                              fix="Review grossing factors and m²/bed assumptions."))
    p = res.parking
    if p.basement_spaces > 0 or p.open_site_area < 0:
        rep.messages.append(ValidationMessage(level="warning", code="no_surface_room",
                                              message=f"Not enough open land for surface parking: {p.basement_spaces} "
                                                      f"of {p.required_spaces} spaces go to a basement "
                                                      f"({p.basement_area:,.0f} m²).",
                                              why="Land − footprint − landscape is too small for all parking.",
                                              fix="Reduce coverage used, add land, or accept basement parking."))
    if p.open_site_area < 0:
        rep.messages.append(ValidationMessage(level="warning", code="no_landscape",
                                              message="The footprint leaves no room for the landscape share.",
                                              why="Footprint + landscape exceed the land.",
                                              fix="Lower the coverage or add land."))
    icu_min = std.f(A + "validation_limits.icu_min_beds_warning")
    if 0 < res.beds.icu < icu_min or res.beds.icu == 0:
        rep.messages.append(ValidationMessage(level="warning", code="small_icu",
                                              message=f"ICU has only {res.beds.icu} beds (< {icu_min:g}).",
                                              why="Very small ICUs are hard to staff and run efficiently.",
                                              fix="Increase the ICU share of the bed mix or the number of patients."))
    if not m.fits_site_shape:
        rep.messages.append(ValidationMessage(level="warning", code="fold_bar",
                                              message=f"Plate of {m.wings} wing(s) {m.plate_length:,.0f} m long × "
                                                      f"{m.bounding_depth:,.0f} m deep does not fit an equivalent "
                                                      f"square site ({m.site_side:,.0f} m).",
                                              why="Wings stay ≤ the daylight depth and need light courts between them.",
                                              fix="Fold the wings into an L/U/courtyard form on site, or lower the "
                                                  "coverage; areas do not change."))
    if res.cores.lifts.traffic_study_required:
        rep.messages.append(ValidationMessage(level="warning", code="traffic_study",
                                              message="Lift traffic study required (> 350 in-patients above entrance).",
                                              why="The code gives no bed-lift number above 350 beds.",
                                              fix="A planning default of 1 bed lift per 100 beds is used — commission a study."))
    return rep


def feasibility_errors(res: Result) -> ValidationReport:
    """Blocking feasibility errors from the full calculation."""
    rep = ValidationReport()
    m = res.massing
    capacity = m.max_footprint * m.max_floors
    if not m.fits_ground:
        what = ("With only one storey allowed, the whole program" if m.max_floors <= 1
                else "Ground-floor departments")
        rep.messages.append(ValidationMessage(level="error", code="ground_not_fit",
                                              message=f"{what} need about {m.ground_floor_need:,.0f} m² of footprint "
                                                      f"but the maximum footprint is {m.max_footprint:,.0f} m².",
                                              why="Emergency, radiology, OPD, lobby, pharmacy, records (and the services "
                                                  "not placed in the basement) must all be on the ground floor.",
                                              fix="Increase land or coverage, or put back-of-house departments in the basement (sidebar)."))
    if not m.fits_height or m.gfa > capacity + 1e-6:
        gap = m.gfa - capacity
        pct = 100.0 * gap / capacity if capacity > 0 else float("inf")
        if gap > 0:
            msg = (f"Required GFA {m.gfa:,.0f} m² exceeds the site capacity {capacity:,.0f} m² "
                   f"(max footprint {m.max_footprint:,.0f} m² × {m.max_floors} floors): gap {gap:,.0f} m² ({pct:,.0f}%).")
        else:
            msg = (f"The stacking needs {m.floors_above} floors but the height limit allows {m.max_floors} "
                   f"(whole units and adjacency rules need more room than the raw area suggests).")
        rep.messages.append(ValidationMessage(level="error", code="gfa_exceeds", message=msg,
                                              why="The program does not fit within the coverage and height limits.",
                                              fix="See the suggestions below."))
    return rep


def suggestions(raw_inputs: Inputs, settings: Settings, is_feasible: Callable[[Inputs, Settings], bool],
                std: Standards, res: Result) -> ValidationReport:
    """Ways to make an infeasible site work, each verified with the full calculation."""
    from .massing import building_height
    rep = ValidationReport()
    m = res.massing
    cov = raw_inputs.coverage_pct / 100.0
    # minimum land for current coverage and height
    need_fp = max(m.ground_floor_need, m.gfa / max(m.max_floors, 1))
    land = max(need_fp / cov, raw_inputs.land_area_m2)
    land_ok = None
    for _ in range(80):
        trial = raw_inputs.model_copy(update={"land_area_m2": math.ceil(land / 100.0) * 100.0})
        if is_feasible(trial, settings):
            land_ok = trial.land_area_m2
            break
        land *= 1.05
    if land_ok:
        rep.messages.append(ValidationMessage(level="suggestion", code="min_land",
                                              message=f"Minimum land ≈ {land_ok:,.0f} m² at {raw_inputs.coverage_pct:g}% "
                                                      f"coverage and {raw_inputs.height_limit_m:g} m height.",
                                              fix="Find a larger site."))
    # minimum height for current land and coverage
    h_ok = None
    if m.fits_ground or settings.use_basement or m.max_floors <= 1:
        for floors in range(max(m.max_floors, 1) + 1, 61):
            h = building_height(floors, std)
            trial = raw_inputs.model_copy(update={"height_limit_m": math.ceil(h * 10) / 10})
            if is_feasible(trial, settings):
                h_ok = trial.height_limit_m
                break
    if h_ok:
        rep.messages.append(ValidationMessage(level="suggestion", code="min_height",
                                              message=f"Minimum height ≈ {h_ok:,.1f} m for the current land and coverage.",
                                              fix="Ask for a higher height allowance."))
    else:
        rep.messages.append(ValidationMessage(level="suggestion", code="min_height",
                                              message="Raising the height alone does not solve it: the ground-floor "
                                                      "departments do not fit the maximum footprint.",
                                              fix="Increase land or coverage, or use a basement."))
    # maximum patients for this site
    lo_p = std.f(A + "validation_limits.patients_min")
    lo, hi, best = int(lo_p), int(raw_inputs.patients), None
    if is_feasible(raw_inputs.model_copy(update={"patients": float(lo)}), settings):
        while lo <= hi:
            mid = (lo + hi) // 2
            if is_feasible(raw_inputs.model_copy(update={"patients": float(mid)}), settings):
                best, lo = mid, mid + 1
            else:
                hi = mid - 1
    rep.messages.append(ValidationMessage(level="suggestion", code="max_patients",
                                          message=(f"This site can serve at most about {best} patients/day."
                                                   if best else "This site cannot serve even the minimum "
                                                                f"{lo_p:g} patients/day."),
                                          fix="Reduce the number of patients or phase the project."))
    # basement
    allowed = [k for k in std.v(A + "basement_allowed_departments") if k in {d.key for d in res.departments}]
    if set(allowed) - set(settings.basement_departments):
        ok = is_feasible(raw_inputs, settings.model_copy(update={"basement_departments": allowed}))
        dn = {d.key: d.name for d in res.departments}
        names = ", ".join(dn.get(k, k) for k in allowed)
        rep.messages.append(ValidationMessage(level="suggestion", code="basement",
                                              message=(f"Putting the back-of-house departments ({names}) in the "
                                                       "basement WOULD solve it." if ok else
                                                       "A basement for the back-of-house departments would NOT "
                                                       "solve it on its own."),
                                              fix="Tick 'Basement' for those departments in the sidebar." if ok else
                                              "Combine a basement with more land, coverage or height."))
    return rep


def status_of(rep: ValidationReport) -> str:
    """Overall status from a report."""
    if rep.errors:
        return "Not feasible"
    if rep.warnings:
        return "Feasible with warnings"
    return "Feasible"
