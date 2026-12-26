"""Run one project: the single entry point of the calculation pipeline.

validation -> beds -> departments -> massing / stacking / layout -> rooms ->
site plan & entrances -> movement routes & distances -> medical gases ->
parking -> warnings -> feasibility suggestions.

Every Egyptian-code value comes from ``config/standards.yaml`` unchanged;
values the code does not give are planning assumptions from the config files.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Optional

from .flows import Router, compute_distances, compute_flows, load_flow_config
from .gases import compute_gases, load_gas_config, lox_compound_size
from .layout import link_rects
from .massing import parking, solve_building
from .models import (PROJECT_UPGRADE, Inputs, Result, Settings, Standards, TraceItem, ValidationReport)
from .rooms import layout_rooms
from .site import plan_site
from .sizing import kitchen_meals, size_beds, size_departments, total_isolation_rooms
from .standards import effective_standards, load_standards
from .validation import (feasibility_errors, result_warnings, status_of, suggestions, to_inputs,
                         validate_assumptions, validate_inputs)

A = "planning_assumptions."
C = "egyptian_code."


@lru_cache(maxsize=1)
def base_standards() -> Standards:
    """standards.yaml + supplementary assumptions, loaded once."""
    return load_standards()


@lru_cache(maxsize=1)
def flow_config() -> dict[str, Any]:
    """Routes of config/flows.yaml, loaded once."""
    return load_flow_config()


@lru_cache(maxsize=1)
def gas_config() -> dict[str, Any]:
    """config/medical_gases.yaml, loaded once."""
    return load_gas_config()


def prepare_standards(settings: Settings, base: Optional[Standards] = None) -> Standards:
    """Standards for the project type (Part 3 values for an upgrade of an existing hospital)."""
    std = effective_standards(base or base_standards(), settings.project_type)
    std.project_type = settings.project_type
    return std


def clean_settings(settings: Settings, std: Standards) -> Settings:
    """Keep only basement choices that the planning rules allow."""
    allowed = set(std.v(A + "basement_allowed_departments"))
    keep = [k for k in settings.basement_departments if k in allowed]
    return settings if keep == settings.basement_departments else settings.model_copy(
        update={"basement_departments": keep})


def _core(inputs: Inputs, settings: Settings, std: Standards):
    beds = size_beds(inputs.patients, std, settings)
    depts = size_departments(inputs, std, settings, beds)
    sol = solve_building(inputs, std, settings, beds, depts)
    return beds, sol


def is_feasible(inputs: Inputs, settings: Settings, std: Standards) -> bool:
    """Fast feasibility check (sizing + massing only)."""
    _, sol = _core(inputs, clean_settings(settings, std), std)
    m = sol.massing
    return m.fits_ground and m.fits_height and m.gfa <= m.max_footprint * m.max_floors + 1e-6


def run_project(raw_inputs: dict[str, Any], settings: Optional[Settings] = None,
                with_suggestions: bool = True, base: Optional[Standards] = None
                ) -> tuple[Optional[Result], ValidationReport]:
    """Full calculation. Returns (result or None if inputs are invalid, validation report)."""
    std = prepare_standards(settings or Settings(), base)
    settings = clean_settings(settings or Settings(), std)
    report = validate_inputs(raw_inputs, std)
    report.extend(validate_assumptions(std))
    if report.errors:
        return None, report
    inputs = to_inputs(raw_inputs)
    beds, sol = _core(inputs, settings, std)
    park = parking(inputs.land_area_m2, sol.massing.footprint, beds.total_beds, std)
    beds.isolation_rooms = total_isolation_rooms(sol.departments)
    link_w = std.f(A + "link_corridor_width")
    for f in sol.floors:
        corr = f.corridors[0].d if f.corridors else 2.4
        f.links = link_rects(f.cores, f.depth, corr, f.court, f.wings, link_w)
    res = Result(inputs=inputs, settings=settings, status="Feasible", validation=report, beds=beds,
                 departments=sol.departments, cores=sol.cores, massing=sol.massing, parking=park,
                 floors=sol.floors, placements=sol.placements, gfa_parts=sol.gfa_parts,
                 kitchen_meals=kitchen_meals(inputs.patients, beds.total_beds, std))
    gcfg = gas_config()
    res.rooms = layout_rooms(res.departments, res.placements, res.floors)
    res.site = plan_site(inputs, res.massing, park, res.floors, res.placements, res.departments, std,
                         lox_compound_size(gcfg))
    router = Router(res.floors, res.placements, res.departments, res.site.entrances, std)
    fcfg = flow_config()
    res.flows = compute_flows(router, fcfg)
    res.distances = compute_distances(router, fcfg, std)
    res.gases = compute_gases(res.departments, res.placements, res.floors, res.rooms, beds.total_beds, std, gcfg,
                              optional=settings.gas_optional_outlets,
                              icu_units=[u.beds for u in beds.icu_units])
    report.extend(result_warnings(res, std))
    feas = feasibility_errors(res)
    report.extend(feas)
    if feas.errors and with_suggestions:
        report.extend(suggestions(inputs, settings, lambda i, s: is_feasible(i, s, std), std, res))
    res.validation = report
    res.status = status_of(report)  # type: ignore[assignment]
    res.trace = build_trace(res, std)
    return res, report


def build_trace(res: Result, std: Standards) -> dict[str, TraceItem]:
    """Formula + source for the key numbers (help icons in the UI, notes in the report)."""
    m, b = res.massing, res.beds
    occ = std.f(A + "target_occupancy")
    g, t = std.f(A + "floor_to_floor_ground"), std.f(A + "floor_to_floor_typical")
    parts = res.gfa_parts
    return {
        "total_beds": TraceItem(label="Total beds", value=b.total_beds, unit="beds",
                                formula=f"ceil(patients {b.patients:g} ÷ occupancy {occ:g})",
                                sources=[A + "target_occupancy"]),
        "gfa": TraceItem(label="GFA", value=m.gfa, unit="m²",
                         formula=(f"(Σ dept gross {parts['departments_gross']:,.0f} + MEP {parts['mep_plant']:,.0f} + "
                                  f"cores {parts['cores']:,.0f}) × building grossing "
                                  f"{std.f(A + 'building_grossing_factor'):g}"),
                         sources=[A + "departmental_grossing_factor", A + "building_grossing_factor",
                                  A + "mep_plant_share_of_gfa"]),
        "footprint": TraceItem(label="Footprint", value=m.footprint, unit="m²",
                               formula=(f"smallest footprint ≤ land × coverage = {m.max_footprint:,.0f} m² that fits the "
                                        f"ground floor and keeps floors ≤ {m.max_floors}"),
                               sources=[A + "max_building_depth_wards"]),
        "floors": TraceItem(label="Floors", value=m.floors_above, unit="floors",
                            formula=(f"from stacking (formula 1 + ceil((GFA − GF)/typical) = {m.floors_by_formula}); "
                                     f"max floors = 1 + floor((H − {g:g}) / {t:g}) = {m.max_floors}"),
                            sources=[A + "floor_to_floor_ground", A + "floor_to_floor_typical"]),
        "height": TraceItem(label="Height", value=m.height, unit="m",
                            formula=f"{g:g} + ({m.floors_above} − 1) × {t:g}",
                            sources=[A + "floor_to_floor_ground", A + "floor_to_floor_typical"]),
        "gfa_per_bed": TraceItem(label="GFA per bed", value=res.gfa_per_bed, unit="m²/bed",
                                 formula=f"GFA {m.gfa:,.0f} ÷ {b.total_beds} beds; benchmark "
                                         f"{std.v(A + 'gfa_per_bed_benchmark_range')}",
                                 sources=[A + "gfa_per_bed_benchmark_range"]),
        "coverage_used": TraceItem(label="Coverage used", value=m.coverage_used_pct, unit="%",
                                   formula=f"footprint {m.footprint:,.0f} ÷ land {res.inputs.land_area_m2:,.0f}"),
        "far": TraceItem(label="FAR", value=m.far, unit="",
                         formula=f"above-ground built area {m.built_area_above:,.0f} ÷ land {res.inputs.land_area_m2:,.0f}"),
        "parking": TraceItem(label="Parking", value=res.parking.required_spaces, unit="spaces",
                             formula=f"ceil(beds × {std.f(A + 'parking_spaces_per_bed'):g}) — not in hospital code",
                             sources=[A + "parking_spaces_per_bed", A + "parking_area_per_space"]),
        "lifts": TraceItem(label="Lifts", value=res.cores.lifts.total, unit="lifts",
                           formula=res.cores.lifts.bed_rule, sources=[C + "lifts.bed_lifts_rule"]),
        "stairs": TraceItem(label="Escape stairs", value=res.cores.stairs, unit="stairs",
                            formula=f"max(2, ceil({m.plate_length:,.1f} / "
                                    f"{std.f(C + 'stairs.max_distance_between_escape_stairs'):g}) + 1) per wing",
                            sources=[C + "stairs.max_distance_between_escape_stairs"]),
    }


def example_inputs() -> dict[str, float]:
    """The worked example of the brief (land 20,000 m², 40 %, 30 m, 150 patients)."""
    return {"land_area_m2": 20000.0, "coverage_pct": 40.0, "height_limit_m": 30.0, "patients": 150.0}


def settings_for(project_type: str = "New hospital", **kw: Any) -> Settings:
    """Helper to build Settings for a project type."""
    return Settings(project_type=PROJECT_UPGRADE if project_type == PROJECT_UPGRADE else "New hospital", **kw)
