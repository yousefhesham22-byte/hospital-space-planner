"""Footprint, floors, height, vertical cores and parking.

``solve_building`` runs the iterative massing: cores depend on the plate
length (stairs) and on what is on which floor (bed lifts), the GFA depends on
the cores, and the stacking depends on the floor capacity. The loop grows the
footprint from the smallest possible value until the program fits within the
height limit, or the maximum footprint is reached (infeasible).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional

from .layout import core_blocks, layout_floor
from .models import (BedResult, CoreBlock, CoreResult, Department, Floor, Inputs, LiftResult, MassingResult,
                     ParkingResult, Placement, Settings, Standards)
from .sizing import ceil_safe, floor_safe, mep_department
from .stacking import StackResult, stack_departments

C = "egyptian_code."
A = "planning_assumptions."

#: A footprint that would need more storeys than this is treated as too small (stops runaway stacking).
MAX_TRIAL_LEVELS = 200


# ---------------------------------------------------------------------------
# Site & height limits
# ---------------------------------------------------------------------------
def max_footprint(inputs: Inputs) -> float:
    """max_footprint = land × coverage%."""
    return inputs.land_area_m2 * inputs.coverage_pct / 100.0


def max_floors(height_limit: float, std: Standards) -> int:
    """max_floors = 1 + floor((height_limit − ground_ftf) / typical_ftf); 0 if below one floor."""
    g = std.f(A + "floor_to_floor_ground")
    t = std.f(A + "floor_to_floor_typical")
    if height_limit + 1e-9 < g:
        return 0
    return 1 + floor_safe((height_limit - g) / t)


def building_height(floors: int, std: Standards) -> float:
    """Height = ground ftf + (floors − 1) × typical ftf."""
    if floors <= 0:
        return 0.0
    return round(std.f(A + "floor_to_floor_ground") + (floors - 1) * std.f(A + "floor_to_floor_typical"), 6)


def floors_for_height(height: float, std: Standards) -> int:
    """Alias of max_floors for readability in suggestions."""
    return max_floors(height, std)


def min_height_for_floors(floors: int, std: Standards) -> float:
    """Smallest height limit that allows *floors* storeys."""
    return building_height(floors, std)


def floors_by_formula(gfa: float, ground_area: float, typical_area: float) -> int:
    """floors = 1 + ceil((GFA − ground_floor_area) / typical_floor_area)."""
    if typical_area <= 0:
        return 1
    return 1 + max(0, ceil_safe((gfa - ground_area) / typical_area))


@dataclass
class PlateForm:
    """Floor plate made of parallel wings (one wing = a single rectangle)."""

    length: float
    depth: float
    wings: int
    court: float
    site_side: float
    fits_site: bool

    @property
    def bounding_depth(self) -> float:
        """Overall depth including light courts."""
        return self.wings * self.depth + (self.wings - 1) * self.court


def plate_dimensions(footprint: float, std: Standards, land_area: float) -> PlateForm:
    """Wing depth = min(max ward depth (daylight), √footprint); fewest wings that fit a square site.

    Wings are separated by light courts. If even the most wings that fit side
    by side leave the plate longer than the site, ``fits_site`` is False and
    the plan must be folded on site (areas are unaffected).
    """
    depth = min(std.f(A + "max_building_depth_wards"), math.sqrt(max(footprint, 1e-6)))
    court = std.f(A + "light_court_width")
    side = math.sqrt(max(land_area, 1e-6))
    n_max = max(1, floor_safe((side + court) / (depth + court)))
    for n in range(1, n_max + 1):
        length = footprint / (n * depth)
        if length <= side + 1e-6:
            return PlateForm(length, depth, n, court, side, True)
    return PlateForm(footprint / (n_max * depth), depth, n_max, court, side, False)


# ---------------------------------------------------------------------------
# Vertical circulation (Egyptian code)
# ---------------------------------------------------------------------------
def _bed_lift_thresholds(std: Standards) -> tuple[int, int, int, int, int]:
    """Read the bed-lift rule numbers from the code rule text.

    Returns (min_if_inpatients_above, range_low, range_high, range_min, traffic_threshold).
    """
    rules = std.v(C + "lifts.bed_lifts_rule")["rules"]
    above_min, lo, hi, rng_min, traffic = 0, 0, 0, 0, 0
    for r in rules:
        cond = str(r["condition"])
        m_rng = re.search(r"(\d+)\s*-\s*(\d+)", cond)
        m_more = re.search(r"more than\s+(\d+)", cond)
        if m_rng:
            lo, hi, rng_min = int(m_rng.group(1)), int(m_rng.group(2)), int(r["bed_lifts_min"])
        elif m_more:
            traffic = int(m_more.group(1))
        elif isinstance(r["bed_lifts_min"], (int, float)):
            above_min = int(r["bed_lifts_min"])
    return above_min, lo, hi, rng_min, traffic


def bed_lifts_required(total_beds: int, beds_above_entrance: int, ors_upper: bool,
                       std: Standards) -> tuple[int, bool, str]:
    """Bed lifts per P2 cl. 2/4/3. Returns (count, traffic_study_required, explanation)."""
    above_min, lo, hi, rng_min, traffic = _bed_lift_thresholds(std)
    n, why, study = 0, [], False
    if beds_above_entrance > 0:
        n = max(n, above_min)
        why.append(f"in-patient rooms above the entrance floor → ≥{above_min}")
    if lo <= total_beds <= hi or total_beds > hi:
        n = max(n, rng_min)
        why.append(f"{total_beds} beds (rule {lo}–{hi}) → ≥{rng_min}")
    if beds_above_entrance > traffic:
        study = True
        per100 = std.f(A + "bed_lifts_per_100_beds_over_350")
        n = max(n, ceil_safe(total_beds * per100 / 100.0))
        why.append(f">{traffic} in-patients above entrance → traffic study required; "
                   f"planning default {per100:g} bed lift / 100 beds (assumption)")
    if ors_upper and n > 0:
        n += 1
        why.append("ORs on an upper floor → +1 bed lift")
    elif ors_upper:
        n = max(n, 1)
        why.append("ORs on an upper floor → bed lift needed")
    return n, study, "; ".join(why) if why else "no in-patients above the entrance floor"


def lift_requirements(total_beds: int, beds_above_entrance: int, ors_upper: bool, levels: int,
                      std: Standards) -> LiftResult:
    """All lifts: bed, visitor, service/dirty, firefighters'."""
    if levels <= 1:
        return LiftResult(bed_rule="single level: no lifts required")
    bed, study, rule = bed_lifts_required(total_beds, beds_above_entrance, ors_upper, std)
    visitor = max(1, ceil_safe(total_beds * std.f(A + "visitor_lifts_per_100_beds") / 100.0))
    res = LiftResult(bed=bed, visitor=visitor, service=1, firefighter=1, traffic_study_required=study,
                     bed_rule=rule)
    need = std.i(C + "lifts.lifts_over_2_storeys_min") if levels > 2 else std.i(C + "lifts.lifts_2_storey_min")
    if res.total < need:
        res.visitor += need - res.total
    res.notes.append("1 service/dirty lift (code: dedicated dirty lift preferred)")
    res.notes.append("1 firefighters' lift in its own shaft (code)")
    return res


def stair_count(plate_length: float, std: Standards) -> int:
    """Escape stairs = max(2, ceil(length / 35) + 1) so no point is > 35 m between stairs."""
    spacing = std.f(C + "stairs.max_distance_between_escape_stairs")
    return max(2, ceil_safe(plate_length / spacing) + 1)


def stair_enclosure(std: Standards) -> tuple[float, float]:
    """Stair enclosure (width, length) from code landing, riser and tread values.

    Two flights per storey for the tallest storey; length = 2 landings + flight run.
    """
    landing_w, landing_d = std.v(C + "stairs.escape_stair_landing")
    riser_max = max(std.v(C + "stairs.riser_range"))
    tread_max = max(std.v(C + "stairs.tread_range"))
    ftf = max(std.f(A + "floor_to_floor_ground"), std.f(A + "floor_to_floor_typical"))
    risers = ceil_safe(ftf / riser_max)
    per_flight = ceil_safe(risers / 2)
    run = (per_flight - 1) * tread_max
    return float(landing_w), 2 * float(landing_d) + run


def compute_cores(plate_length: float, levels: int, total_beds: int, beds_above: int, ors_upper: bool,
                  std: Standards, wings: int = 1) -> CoreResult:
    """Core area per floor = lift shafts + lobbies + stairs + risers.

    Each wing gets its own escape stairs (spacing rule on the wing length);
    lifts are shared between the wings' main cores; the firefighters' lift
    sits in a separate core.
    """
    lifts = lift_requirements(total_beds, beds_above, ors_upper, levels, std)
    a = std.f(A + "lift_shaft_allowance")
    bw, bd = std.v(C + "lifts.bed_lift_cabin")
    vw, vd = std.v(C + "lifts.visitor_lift_cabin_min")
    lw, ld = std.v(C + "lifts.bed_lift_lobby")
    big = lifts.bed + lifts.service + lifts.firefighter
    shaft = big * (bw + a) * (bd + a) + lifts.visitor * (vw + a) * (vd + a)
    lobby = big * lw * ld + lifts.visitor * (vw + a) * std.f(A + "visitor_lift_lobby_depth")
    per_wing = stair_count(plate_length, std) if levels > 1 else 0
    stairs = per_wing * wings
    sw, sl = stair_enclosure(std)
    stair_each = sw * sl
    cores_per_wing = max(per_wing, 1)
    riser_each = std.f(A + "riser_shaft_area_per_core")
    n_cores = cores_per_wing * wings
    riser = riser_each * n_cores
    per_floor = shaft + lobby + stairs * stair_each + riser
    base = stair_each * (1 if per_wing else 0) + riser_each
    by_wing = [[base for _ in range(cores_per_wing)] for _ in range(wings)]
    ff_area = lifts.firefighter * ((bw + a) * (bd + a) + lw * ld)
    main = cores_per_wing // 2
    shared = shaft + lobby
    if cores_per_wing > 1 and lifts.firefighter:
        by_wing[0][0] += ff_area
        shared -= ff_area
    for wk in range(wings):
        by_wing[wk][main] += shared / wings
    spacing = plate_length / (per_wing - 1) if per_wing > 1 else 0.0
    return CoreResult(lifts=lifts, stairs=stairs, stair_width=std.f(C + "stairs.escape_stair_min_width"),
                      stair_enclosure=(sw, sl), stair_area_each=stair_each, lift_shaft_area=shaft,
                      lift_lobby_area=lobby, stair_area=stairs * stair_each, riser_area=riser,
                      per_floor_area=per_floor, n_cores=n_cores, core_areas_by_wing=by_wing,
                      plate_length=plate_length, stair_spacing=spacing, wings=wings, stairs_per_wing=per_wing)


# ---------------------------------------------------------------------------
# Parking
# ---------------------------------------------------------------------------
def parking(land: float, footprint: float, total_beds: int, std: Standards) -> ParkingResult:
    """Surface parking where it fits; the shortfall is reported as basement parking."""
    required = ceil_safe(total_beds * std.f(A + "parking_spaces_per_bed"))
    per_space = std.f(A + "parking_area_per_space")
    landscape = land * std.f(A + "landscape_share_of_site")
    open_area = land - footprint - landscape
    capacity = max(0, floor_safe(max(open_area, 0.0) / per_space))
    surface = min(required, capacity)
    shortfall = required - surface
    b_area = shortfall * per_space
    b_levels = ceil_safe(b_area / footprint) if (shortfall > 0 and footprint > 0) else 0
    return ParkingResult(required_spaces=required, surface_capacity=capacity, surface_spaces=surface,
                         basement_spaces=shortfall, basement_area=b_area, basement_levels=b_levels,
                         ambulance_bays=std.i(A + "ambulance_bays_min"), landscape_area=landscape,
                         open_site_area=open_area, surface_parking_area=surface * per_space)


# ---------------------------------------------------------------------------
# Iterative building solve
# ---------------------------------------------------------------------------
@dataclass
class BuildingSolution:
    """Everything the massing loop produces."""

    massing: MassingResult
    cores: CoreResult
    floors: list[Floor]
    placements: list[Placement]
    departments: list[Department]  # incl. MEP plant
    gfa_parts: dict[str, float]
    ground_overflow: float


@dataclass
class _Trial:
    cores: CoreResult
    cap: float
    gfa: float
    mep: Department
    stack: StackResult
    plate: PlateForm


def _levels_info(stack: StackResult, depts: dict[str, Department]) -> tuple[int, bool]:
    """(in-patient beds above the entrance floor, ORs on an upper floor)."""
    beds_above = 0.0
    ors_upper = False
    for p in stack.placements:
        d = depts[p.dept_key]
        if p.floor != 0 and d.beds and d.key != "nicu":
            beds_above += d.beds * p.area / d.gross_area
        if p.dept_key == "operating_theatres" and p.floor > 0:
            ors_upper = True
    return int(round(beds_above)), ors_upper


def floor_capacity(fp: float, plate: PlateForm, core_area: float, std: Standards) -> float:
    """Department area that fits on one floor: min(fp ÷ building grossing, strip area) − cores."""
    bgf = std.f(A + "building_grossing_factor")
    corridor = std.f(C + "circulation.main_patient_corridor")
    strips = plate.wings * plate.length * max(plate.depth - corridor, 0.0)
    return min(fp / bgf, strips) - core_area


def _try_footprint(fp: float, inputs: Inputs, std: Standards, settings: Settings, beds: BedResult,
                   depts: list[Department], n_max: int) -> Optional[_Trial]:
    """Converge cores ↔ GFA ↔ stacking for one footprint."""
    bgf = std.f(A + "building_grossing_factor")
    share = std.f(A + "mep_plant_share_of_gfa")
    plate = plate_dimensions(fp, std, inputs.land_area_m2)
    by_key = {d.key: d for d in depts}
    sum_gross = sum(d.gross_area for d in depts)
    floors_g, base_g = max(2, min(n_max, 4)), (1 if settings.use_basement else 0)
    beds_above, ors_upper = beds.ward_beds + beds.icu, True
    trial: Optional[_Trial] = None
    seen: set[tuple[int, int, int, bool]] = set()
    for _ in range(12):
        levels = floors_g + base_g
        cores = compute_cores(plate.length, levels, beds.total_beds, beds_above, ors_upper, std, plate.wings)
        cap = floor_capacity(fp, plate, cores.per_floor_area, std)
        if cap <= 1.0:
            return None
        gfa = (sum_gross + cores.per_floor_area * levels) * bgf / (1.0 - share)
        mep = mep_department(share * gfa / bgf, std)
        if (sum_gross + mep.gross_area) / cap > MAX_TRIAL_LEVELS:  # cores leave almost no usable floor
            return None
        stack = stack_departments(depts + [mep], cap, set(settings.basement_departments), single_storey=(n_max == 1))
        ba, ou = _levels_info(stack, {**by_key, "mep_plant": mep})
        trial = _Trial(cores, cap, gfa, mep, stack, plate)
        if (stack.floors_above, stack.basement_levels, ba, ou) == (floors_g, base_g, beds_above, ors_upper):
            break
        state = (stack.floors_above, stack.basement_levels, ba, ou)
        if state in seen:  # oscillation: keep the larger building
            floors_g = max(floors_g, stack.floors_above)
            base_g = max(base_g, stack.basement_levels)
            beds_above, ors_upper = max(beds_above, ba), ors_upper or ou
            continue
        seen.add(state)
        floors_g, base_g, beds_above, ors_upper = state
    return trial


def ground_floor_need(ground_demand: float, core_area: float, std: Standards) -> float:
    """Footprint needed on the ground floor: (Σ GF department gross + core) × building grossing."""
    return (ground_demand + core_area) * std.f(A + "building_grossing_factor")


def solve_building(inputs: Inputs, std: Standards, settings: Settings, beds: BedResult,
                   depts: list[Department]) -> BuildingSolution:
    """Find the smallest footprint ≤ max footprint that fits the program within the height limit."""
    fp_max = max_footprint(inputs)
    n_max = max(max_floors(inputs.height_limit_m, std), 1)
    bgf = std.f(A + "building_grossing_factor")
    share = std.f(A + "mep_plant_share_of_gfa")
    step = std.f(A + "validation_limits.footprint_search_step")
    sum_gross = sum(d.gross_area for d in depts)
    # Lower bound that does not depend on the coverage (cores are left out: they only add area),
    # so the same program always finds the same footprint whenever the coverage is not binding.
    from .stacking import ground_demand
    gf_need = ground_floor_need(ground_demand(depts, set(settings.basement_departments), n_max == 1), 0.0, std)
    gfa_est = sum_gross * bgf / (1 - share)
    fp = max(gf_need, gfa_est / n_max, 100.0)
    fp = min(fp, fp_max) if fp_max > 0 else fp

    def fits(t: Optional[_Trial]) -> bool:
        return t is not None and t.stack.ground_overflow <= 1e-6 and t.stack.floors_above <= n_max

    steps = 0
    best: Optional[tuple[float, _Trial]] = None
    last_fail: Optional[float] = None
    while True:
        steps += 1
        trial = _try_footprint(fp, inputs, std, settings, beds, depts, n_max)
        if trial is not None:
            best = (fp, trial)
            if fits(trial):
                break
        last_fail = fp
        if fp >= fp_max - 1e-6 or steps > 600:
            break
        fp = min(fp_max, fp * (1.0 + step))
    # refine between the last footprint that failed and the first that fits (bisection)
    if best is not None and fits(best[1]) and last_fail is not None and last_fail < best[0]:
        lo, hi = last_fail, best[0]
        for _ in range(8):
            mid = (lo + hi) / 2.0
            steps += 1
            trial = _try_footprint(mid, inputs, std, settings, beds, depts, n_max)
            if fits(trial):
                hi, best = mid, (mid, trial)
            else:
                lo = mid
    if best is None:  # site too small for even the cores: show the program on a larger plate
        fp = max(fp_max, 100.0)
        while best is None and fp < 1e8:
            fp *= 2
            trial = _try_footprint(fp, inputs, std, settings, beds, depts, n_max)
            if trial is not None:
                best = (fp, trial)
    assert best is not None
    return _assemble(inputs, std, settings, best[0], best[1], depts, n_max, fp_max, steps)


def _assemble(inputs: Inputs, std: Standards, settings: Settings, fp: float, tr: _Trial,
              depts: list[Department], n_max: int, fp_max: float, steps: int) -> BuildingSolution:
    """Turn the converged stacking into floors, layout and the massing summary."""
    bgf = std.f(A + "building_grossing_factor")
    corridor = std.f(C + "circulation.main_patient_corridor")
    g = std.f(A + "floor_to_floor_ground")
    t = std.f(A + "floor_to_floor_typical")
    b = std.f(A + "floor_to_floor_basement")
    cores, stack, plate, mep = tr.cores, tr.stack, tr.plate, tr.mep
    blocks = core_blocks(cores, plate.length, plate.depth, corridor, plate.court)
    levels = sorted({p.floor for p in stack.placements} | {0})
    floors: list[Floor] = []
    for lv in range(min(levels), max(levels) + 1):
        ps = [p for p in stack.placements if p.floor == lv]
        corrs = layout_floor(ps, plate.length, plate.depth, corridor, plate.court, plate.wings, blocks)
        dept_area = sum(p.area for p in ps)
        circ = (dept_area + cores.per_floor_area) * (bgf - 1.0)
        free = fp - cores.per_floor_area - dept_area - circ
        if lv < 0:
            elev, h, name = lv * b, b, f"Basement {-lv}"
        elif lv == 0:
            elev, h, name = 0.0, g, "Ground floor"
        else:
            elev, h, name = g + (lv - 1) * t, t, f"Floor {lv}"
        floors.append(Floor(index=lv, name=name, elevation=elev, height=h, width=plate.length, depth=plate.depth,
                            area=fp, core_area=cores.per_floor_area, capacity=tr.cap, dept_area=dept_area,
                            circulation_area=circ, free_area=free, utilization=(fp - free) / fp,
                            departments=list(dict.fromkeys(p.dept_key for p in ps)), corridors=corrs,
                            cores=[CoreBlock(**blk.model_dump()) for blk in blocks], wings=plate.wings,
                            court=plate.court))
    n_above, n_base = stack.floors_above, stack.basement_levels
    levels_n = n_above + n_base
    sum_dept = sum(d.gross_area for d in depts)
    cores_total = cores.per_floor_area * levels_n
    circulation = (bgf - 1.0) * (sum_dept + mep.gross_area + cores_total)
    gfa_parts = {"departments_gross": sum_dept, "mep_plant": mep.gross_area, "cores": cores_total,
                 "building_circulation": circulation}
    gfa_sum = sum(gfa_parts.values())
    height = building_height(n_above, std)
    massing = MassingResult(
        max_footprint=fp_max, max_floors=max_floors(inputs.height_limit_m, std), footprint=fp,
        plate_length=plate.length, plate_depth=plate.depth, floors_above=n_above, basement_levels=n_base,
        height=height, built_area_above=n_above * fp, built_area_total=levels_n * fp,
        far=n_above * fp / inputs.land_area_m2, coverage_used_pct=100.0 * fp / inputs.land_area_m2,
        floors_by_formula=floors_by_formula(gfa_sum - n_base * fp, fp, fp),
        gfa=gfa_sum, ground_floor_need=ground_floor_need(stack.ground_demand, cores.per_floor_area, std),
        fits_ground=stack.ground_overflow <= 1e-6 and fp <= fp_max + 1e-6,
        fits_height=n_above <= n_max and height <= inputs.height_limit_m + 1e-9 and fp <= fp_max + 1e-6,
        search_steps=steps, wings=plate.wings, court_width=plate.court if plate.wings > 1 else 0.0,
        bounding_depth=plate.bounding_depth, site_side=plate.site_side, fits_site_shape=plate.fits_site)
    return BuildingSolution(massing=massing, cores=cores, floors=floors, placements=stack.placements,
                            departments=depts + [mep], gfa_parts=gfa_parts, ground_overflow=stack.ground_overflow)
