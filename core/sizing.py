"""Patients -> beds -> units -> rooms -> department net and gross areas.

Every planning number comes from the Standards object. Integer counts that are
part of a rule's *structure* (for example "at least one isolation room") are
read from the standards too wherever the YAML gives them.
"""
from __future__ import annotations

import math
from typing import Callable, Optional

from .models import BedResult, Department, Inputs, NursingUnit, RoomLine, Settings, Standards

C = "egyptian_code."
A = "planning_assumptions."
EPS = 1e-9

# ---------------------------------------------------------------------------
# Department catalogue (names, colour groups, functional zones, stacking rule)
# ---------------------------------------------------------------------------
DEPT_INFO: dict[str, dict[str, str]] = {
    "emergency": {"name": "Emergency", "group": "Emergency", "zone": "clinical_normal", "placement": "ground"},
    "radiology": {"name": "Radiology / imaging", "group": "Radiology", "zone": "clinical_high", "placement": "ground"},
    "lobby_public": {"name": "Main entrance & lobby", "group": "Lobby & public", "zone": "support", "placement": "ground"},
    "outpatients": {"name": "Outpatients (OPD)", "group": "Outpatients", "zone": "clinical_normal", "placement": "ground"},
    "pharmacy": {"name": "Pharmacy", "group": "Pharmacy", "zone": "clinical_normal", "placement": "ground"},
    "medical_records": {"name": "Admission & medical records", "group": "Admin & records", "zone": "support", "placement": "ground"},
    "kitchen": {"name": "Kitchen", "group": "Services", "zone": "support", "placement": "service"},
    "laundry": {"name": "Laundry", "group": "Services", "zone": "support", "placement": "service"},
    "stores": {"name": "Stores", "group": "Services", "zone": "support", "placement": "service"},
    "maintenance": {"name": "Maintenance", "group": "Services", "zone": "support", "placement": "service"},
    "morgue": {"name": "Morgue", "group": "Morgue", "zone": "support", "placement": "morgue"},
    "operating_theatres": {"name": "Operating theatres + PACU", "group": "Operating theatres", "zone": "clinical_high", "placement": "clinical_core"},
    "cssd": {"name": "CSSD", "group": "CSSD", "zone": "clinical_normal", "placement": "clinical_core"},
    "icu": {"name": "ICU", "group": "ICU", "zone": "clinical_high", "placement": "clinical_core"},
    "cath_lab": {"name": "Cardiac cath lab", "group": "Cath lab", "zone": "clinical_high", "placement": "clinical_core"},
    "laboratory": {"name": "Laboratory", "group": "Laboratory", "zone": "clinical_normal", "placement": "lab"},
    "labour_delivery": {"name": "Labour & delivery", "group": "Maternity", "zone": "clinical_high", "placement": "maternity"},
    "nicu": {"name": "NICU", "group": "NICU", "zone": "clinical_high", "placement": "maternity"},
    "administration": {"name": "Administration", "group": "Admin & records", "zone": "support", "placement": "flex"},
    "staff_facilities": {"name": "Staff facilities", "group": "Staff facilities", "zone": "support", "placement": "flex"},
    "mep_plant": {"name": "MEP plant", "group": "MEP plant", "zone": "support", "placement": "plant"},
}

WARD_KINDS: dict[str, dict[str, str]] = {
    "general": {"name": "General ward", "group": "In-patient wards", "zone": "clinical_normal", "placement": "ward"},
    "burns": {"name": "Burns unit", "group": "Burns unit", "zone": "clinical_normal", "placement": "ward"},
    "paediatric": {"name": "Paediatric ward", "group": "Paediatrics", "zone": "clinical_normal", "placement": "ward"},
    "maternity": {"name": "Maternity ward", "group": "Maternity", "zone": "clinical_normal", "placement": "maternity"},
}

OTHER_PER_BED = ("laboratory", "pharmacy", "cssd", "laundry", "stores", "administration",
                 "medical_records", "staff_facilities", "lobby_public", "maintenance")

TOGGLE_OF_DEPT = {"kitchen": "kitchen", "laundry": "laundry", "morgue": "morgue",
                  "cath_lab": "cath_lab", "labour_delivery": "maternity_nicu", "nicu": "maternity_nicu"}


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------
def ceil_safe(x: float) -> int:
    """Ceiling that ignores floating-point noise (e.g. 6.000000001 -> 6)."""
    return int(math.ceil(x - EPS))


def floor_safe(x: float) -> int:
    """Floor that ignores floating-point noise (e.g. 5.9999999999 -> 6)."""
    return int(math.floor(x + EPS))


def round_half_up(x: float) -> int:
    """Round half away from zero (Python's round() uses banker's rounding)."""
    return int(math.floor(x + 0.5 + EPS))


def largest_remainder(total: int, shares: dict[str, float]) -> dict[str, int]:
    """Split *total* by *shares* so integer parts add up exactly to *total*.

    Shares are normalised first. Ties are broken by the order of *shares*
    so the result is deterministic.
    """
    s = sum(shares.values())
    if total <= 0 or s <= 0:
        return {k: 0 for k in shares}
    exact = {k: total * v / s for k, v in shares.items()}
    base = {k: int(math.floor(v + EPS)) for k, v in exact.items()}
    left = total - sum(base.values())
    order = sorted(shares.keys(), key=lambda k: (-(exact[k] - base[k]), list(shares).index(k)))
    for k in order[:left]:
        base[k] += 1
    return base


def distribute_evenly(total: int, n: int) -> list[int]:
    """Split *total* into *n* integers that differ by at most one (largest first)."""
    if n <= 0:
        return []
    q, r = divmod(total, n)
    return [q + 1 if i < r else q for i in range(n)]


def interpolate_table(table: dict[float, float], x: float) -> tuple[float, str]:
    """Linear interpolation in a {x: y} table.

    Below the first point the first value is used; above the last point the
    last segment is extrapolated. Returns (value, note).
    """
    pts = sorted(table.items())
    if x <= pts[0][0]:
        return pts[0][1], "below table range: minimum table value used"
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0), f"interpolated between {x0:g} and {x1:g} meals/day"
    (x0, y0), (x1, y1) = pts[-2], pts[-1]
    return y1 + (y1 - y0) * (x - x1) / (x1 - x0), "above table range: last segment extrapolated"


# ---------------------------------------------------------------------------
# Beds
# ---------------------------------------------------------------------------
def total_beds(patients: float, std: Standards) -> int:
    """total_beds = ceil(patients / target_occupancy)."""
    return ceil_safe(patients / std.f(A + "target_occupancy"))


def bed_shares(std: Standards, settings: Settings) -> dict[str, float]:
    """Bed-mix shares with switched-off categories removed (rest renormalised)."""
    shares = {
        "general": std.f(A + "bed_mix.general_inpatient"),
        "icu": std.f(A + "bed_mix.icu"),
        "maternity": std.f(A + "bed_mix.maternity_postnatal"),
        "paediatric": std.f(A + "bed_mix.paediatric"),
    }
    if not settings.enabled("maternity_nicu"):
        shares["maternity"] = 0.0
    if not settings.enabled("paediatrics"):
        shares["paediatric"] = 0.0
    s = sum(shares.values())
    return {k: (v / s if s > 0 else 0.0) for k, v in shares.items()}


def size_beds(patients: float, std: Standards, settings: Settings) -> BedResult:
    """Total beds, bed-mix split (largest remainder), NICU cots and units."""
    total = total_beds(patients, std)
    shares = bed_shares(std, settings)
    split = largest_remainder(total, shares)
    general = split["general"]
    burns = 0
    if settings.enabled("burns") and general > 0:
        burns = min(general, round_half_up(general * std.f(A + "burns_beds_share_of_general")))
        general -= burns
    cots = ceil_safe(split["maternity"] * std.f(A + "nicu_cots_per_maternity_bed")) if split["maternity"] else 0
    res = BedResult(
        patients=patients, total_beds=total, general=general, icu=split["icu"],
        maternity=split["maternity"], paediatric=split["paediatric"], burns=burns,
        nicu_cots=cots, shares_used=shares,
    )
    res.nursing_units = nursing_units(res, std)
    res.icu_units = icu_units(res.icu, std)
    return res


def nursing_units(beds: BedResult, std: Standards) -> list[NursingUnit]:
    """ceil(ward_beds / max_beds_per_unit) units per ward type, beds spread evenly."""
    max_b = std.i(C + "nursing_unit.max_beds_per_unit")
    out: list[NursingUnit] = []
    for kind, n in (("general", beds.general), ("burns", beds.burns),
                    ("paediatric", beds.paediatric), ("maternity", beds.maternity)):
        if n <= 0:
            continue
        units = ceil_safe(n / max_b)
        for i, b in enumerate(distribute_evenly(n, units), start=1):
            out.append(NursingUnit(name=f"{WARD_KINDS[kind]['name']} {i}", kind=kind, beds=b))
    return out


def icu_units(icu_beds: int, std: Standards) -> list[NursingUnit]:
    """ceil(icu_beds / icu.max_beds_per_unit) ICU units, beds spread evenly."""
    if icu_beds <= 0:
        return []
    n = ceil_safe(icu_beds / std.i(C + "icu.max_beds_per_unit"))
    return [NursingUnit(name=f"ICU unit {i}", kind="icu", beds=b)
            for i, b in enumerate(distribute_evenly(icu_beds, n), start=1)]


# ---------------------------------------------------------------------------
# Room schedules
# ---------------------------------------------------------------------------
class _Rooms:
    """Collects room lines for one department."""

    def __init__(self, dept: str, std: Standards) -> None:
        self.dept = dept
        self.std = std
        self.lines: list[RoomLine] = []
        self.sources: list[str] = []

    def add(self, room: str, count: int, area_each: float, source: Optional[str] = None,
            notes: str = "", basis: Optional[str] = None) -> None:
        if count <= 0:
            return
        if basis is None:
            basis = "assumption"
            if source and source in self.std.items and self.std.item(source).is_code:
                basis = "code"
        self.lines.append(RoomLine(department=self.dept, room=room, count=int(count),
                                   area_each=float(area_each), total=float(count) * float(area_each),
                                   basis=basis, source=source, notes=notes))
        if source and source not in self.sources:
            self.sources.append(source)

    def note(self, room: str, count: int, source: Optional[str], notes: str) -> None:
        """A required element with no floor area of its own (e.g. hand basins)."""
        self.lines.append(RoomLine(department=self.dept, room=room, count=int(count), area_each=0.0,
                                   total=0.0, basis="code" if source and self.std.item(source).is_code else "assumption",
                                   source=source, notes=notes))

    @property
    def net(self) -> float:
        return sum(r.total for r in self.lines)


def nursing_unit_rooms(name: str, beds: int, std: Standards, kind: str = "general") -> _Rooms:
    """Room schedule of one nursing unit following the Egyptian code."""
    r = _Rooms(name, std)
    single = std.f(C + "nursing_unit.single_room_min_area")
    bath = std.f(C + "nursing_unit.bathroom_min_area")
    per_bed = std.f(C + "nursing_unit.shared_room_area_per_bed")
    max_room = std.i(C + "nursing_unit.max_beds_per_ward_room")
    iso_min = std.i(C + "nursing_unit.isolation_rooms_per_unit_min")
    acc = std.i(C + "nursing_unit.accessible_rooms_per_unit")
    ante = std.f(A + "isolation_anteroom_area")

    singles = round_half_up(beds * std.f(A + "single_room_share"))
    singles = min(beds, max(singles, iso_min + acc))
    iso = min(iso_min, singles)
    acc_single = min(acc, singles - iso)
    std_single = singles - iso - acc_single
    shared_beds = beds - singles
    shared_rooms = ceil_safe(shared_beds / max_room) if shared_beds > 0 else 0

    r.add("Single room + bathroom", std_single, single + bath, C + "nursing_unit.single_room_min_area",
          f"{single:g} m² room + {bath:g} m² bathroom")
    r.add("Accessible single room + bathroom", acc_single, single + bath, C + "nursing_unit.accessible_rooms_per_unit",
          "designated accessible room (code: 1 of each type)")
    r.add("Isolation room + bathroom", iso, single + bath, C + "nursing_unit.isolation_rooms_per_unit_min",
          "single room with ante-room")
    r.add("Isolation ante-room", iso, ante, A + "isolation_anteroom_area")
    for n_beds, n_rooms in _group_counts(distribute_evenly(shared_beds, shared_rooms)):
        r.add(f"{n_beds}-bed room + bathroom", n_rooms, n_beds * per_bed + bath,
              C + "nursing_unit.shared_room_area_per_bed",
              f"{n_beds} × {per_bed:g} m²/bed + {bath:g} m² bathroom (max {max_room} beds/room)")
    if shared_rooms > 0 and acc > 0:
        r.note("Accessible shared room (designated)", acc, C + "nursing_unit.accessible_rooms_per_unit",
               "one of the shared rooms above is fitted out as accessible")
    r.add("Examination / treatment room", 1, std.f(C + "nursing_unit.exam_treatment_room_min_area"),
          C + "nursing_unit.exam_treatment_room_min_area")
    r.add("Nurse station", 1, std.f(A + "nurse_station_area"), A + "nurse_station_area")
    r.add("Support spaces (pantry, utility, linen, equipment, cleaner, store)", 1,
          beds * std.f(C + "nursing_unit.support_spaces_min_per_bed"),
          C + "nursing_unit.support_spaces_min_per_bed", f"{beds} beds × min m²/bed")
    if kind == "burns":
        r.add("Burns dressing room", 1, std.f(C + "burns_unit.dressing_room_min_area"),
              C + "burns_unit.dressing_room_min_area")
        r.add("Burns bathroom", 1, std.f(C + "burns_unit.burns_bathroom_min_area"),
              C + "burns_unit.burns_bathroom_min_area")
    return r


def _group_counts(values: list[int]) -> list[tuple[int, int]]:
    """[4,4,3] -> [(4, 2), (3, 1)] (descending by value)."""
    out: dict[int, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return sorted(out.items(), reverse=True)


def icu_rooms(beds: BedResult, std: Standards) -> _Rooms:
    """ICU: 18 m²/bed, one isolation room per unit, 1 nurse station per 12 beds."""
    r = _Rooms("ICU", std)
    area = std.f(C + "icu.area_per_bed")
    iso_min = std.i(C + "icu.isolation_rooms_min")
    per_station = std.i(C + "icu.beds_per_nurse_station")
    iso = sum(min(iso_min, u.beds) for u in beds.icu_units)
    stations = sum(ceil_safe(u.beds / per_station) for u in beds.icu_units)
    r.add("ICU bed space (room or cubicle)", beds.icu - iso, area, C + "icu.area_per_bed")
    r.add("ICU isolation room", iso, area, C + "icu.isolation_rooms_min", "one per ICU unit (counts as one of the unit's beds)")
    r.add("ICU isolation ante-room", iso, std.f(A + "isolation_anteroom_area"), A + "isolation_anteroom_area")
    r.add("ICU nurse station", stations, std.f(A + "nurse_station_area"), C + "icu.beds_per_nurse_station",
          f"1 per {per_station} beds (code), area is an assumption")
    return r


def nicu_rooms(cots: int, std: Standards) -> _Rooms:
    """NICU: 9 m²/cot, 1 isolation room per 10 cots, 1 hand basin per 4 cots."""
    r = _Rooms("NICU", std)
    iso = ceil_safe(cots / std.i(C + "nicu.cots_per_isolation_room")) if cots else 0
    iso = min(iso, cots)
    r.add("NICU cot space", cots - iso, std.f(C + "nicu.area_per_cot"), C + "nicu.area_per_cot")
    r.add("NICU isolation (single-cot) room", iso, std.f(C + "nicu.single_cot_room_min_area"),
          C + "nicu.cots_per_isolation_room", "1 per 10 cots; single-cot room area")
    r.note("Hand basins", ceil_safe(cots / std.i(C + "nicu.cots_per_hand_basin")), C + "nicu.cots_per_hand_basin",
           "1 per 4 cots (count only)")
    r.add("NICU nurse station", 1, std.f(A + "nurse_station_area"), A + "nurse_station_area")
    return r


def or_count(total_beds_: int, std: Standards) -> int:
    """ORs = max(min_ors_general_hospital, round(beds × ors_per_100_beds / 100))."""
    return max(std.i(C + "operating_theatres.min_ors_general_hospital"),
               round_half_up(total_beds_ * std.f(A + "ors_per_100_beds") / 100.0))


def pacu_beds(ors: int, std: Standards) -> int:
    """PACU beds = max(pacu_min_beds, ceil(ORs × pacu_beds_per_or))."""
    return max(std.i(C + "operating_theatres.pacu_min_beds"),
               ceil_safe(ors * std.f(C + "operating_theatres.pacu_beds_per_or")))


def or_rooms(total_beds_: int, std: Standards) -> tuple[_Rooms, dict[str, int]]:
    """Operating theatre suite including holding, induction, PACU and scrub."""
    r = _Rooms("Operating theatres + PACU", std)
    p = C + "operating_theatres."
    ors = or_count(total_beds_, std)
    special = min(ors, round_half_up(ors * std.f(A + "special_or_share")))
    general = ors - special
    pacu = pacu_beds(ors, std)
    sinks = ors * std.i(p + "scrub_sinks_per_or")
    r.add("General operating room", general, std.f(p + "general_or_net_area"), p + "general_or_net_area")
    r.add("Special operating room (ortho / cardiac / neuro)", special, std.f(p + "special_or_net_area"),
          p + "special_or_net_area")
    r.add("Pre-op holding place", ors * std.i(A + "holding_places_per_or"), std.f(p + "holding_area_per_patient"),
          p + "holding_area_per_patient")
    r.add("Induction room", ors * std.i(A + "induction_rooms_per_or"), std.f(p + "induction_room_area"),
          p + "induction_room_area")
    r.add("PACU bed", pacu, std.f(p + "pacu_area_per_bed"), p + "pacu_area_per_bed",
          f"max({std.i(p + 'pacu_min_beds')}, ceil(ORs × {std.f(p + 'pacu_beds_per_or'):g}))")
    r.add("Scrub area (per pair of sinks)", ceil_safe(sinks / 2), std.f(A + "scrub_area_per_sink_pair"),
          A + "scrub_area_per_sink_pair", f"{sinks} scrub sinks = {std.i(p + 'scrub_sinks_per_or')} per OR (code)")
    return r, {"ors": ors, "general": general, "special": special, "pacu": pacu, "sinks": sinks}


def ld_rooms(maternity_beds: int, std: Standards) -> tuple[_Rooms, dict[str, int]]:
    """Labour & delivery suite."""
    r = _Rooms("Labour & delivery", std)
    p = C + "labour_delivery."
    delivery = max(1, ceil_safe(maternity_beds * std.f(A + "delivery_rooms_per_maternity_bed")))
    recovery = max(std.i(p + "recovery_ward_min_beds"), delivery)
    csec = bool(std.v(A + "include_c_section_room"))
    r.add("Delivery room", delivery, std.f(p + "delivery_room_net_area"), p + "delivery_room_net_area")
    r.add("Neonatal resuscitation place", delivery, std.f(p + "neonatal_resus_per_baby"), p + "neonatal_resus_per_baby",
          "one per delivery room")
    r.add("Recovery ward bed", recovery, std.f(A + "ld_recovery_area_per_bed"), A + "ld_recovery_area_per_bed",
          f"max({std.i(p + 'recovery_ward_min_beds')} (code), delivery rooms)")
    if csec:
        r.add("C-section room", 1, std.f(p + "c_section_room_area"), p + "c_section_room_area")
    r.add("Examination room", std.i(p + "exam_rooms_min"), std.f(C + "nursing_unit.exam_treatment_room_min_area"),
          p + "exam_rooms_min")
    r.add("Ultrasound room", std.i(p + "ultrasound_rooms_min"), std.f(C + "radiology.ultrasound_room"),
          p + "ultrasound_rooms_min")
    r.add("L&D nurse station", 1, std.f(A + "nurse_station_area"), A + "nurse_station_area")
    return r, {"delivery": delivery, "recovery": recovery, "c_section": int(csec)}


def er_rooms(total_beds_: int, std: Standards) -> tuple[_Rooms, dict[str, int]]:
    """Emergency department."""
    r = _Rooms("Emergency", std)
    p = C + "emergency."
    bays = ceil_safe(total_beds_ * std.f(A + "er_bays_per_100_beds") / 100.0)
    resus = std.i(p + "resus_room_min_beds")
    iso = std.i(p + "isolation_rooms_min")
    obs = ceil_safe(total_beds_ * std.f(A + "er_observation_beds_per_100") / 100.0)
    wards = list(std.v(p + "observation_wards"))
    proc = std.v(p + "minor_procedure_plaster_room")
    single = std.f(C + "nursing_unit.single_room_min_area") + std.f(C + "nursing_unit.bathroom_min_area")
    r.add("Treatment bay", bays, std.f(A + "er_bay_area"), A + "er_bay_area")
    r.add(f"Resuscitation room ({resus} beds)", 1, resus * std.f(p + "resus_area_per_bed"), p + "resus_area_per_bed",
          f"{resus} beds × {std.f(p + 'resus_area_per_bed'):g} m²/bed")
    r.add("Isolation room + bathroom", iso, single, p + "isolation_rooms_min")
    r.add("Isolation ante-room", iso, std.f(A + "isolation_anteroom_area"), A + "isolation_anteroom_area")
    r.add("Minor procedure / plaster room", 1, float(proc[0]) * float(proc[1]), p + "minor_procedure_plaster_room",
          f"{proc[0]} × {proc[1]} m")
    if obs >= len(wards):
        for w, n in zip(wards, distribute_evenly(obs, len(wards))):
            r.add(f"Observation bed ({w})", n, std.f(C + "nursing_unit.shared_room_area_per_bed"),
                  p + "observation_wards", "area per bed = code shared-room m²/bed")
    else:
        r.add("Observation bed (combined)", obs, std.f(C + "nursing_unit.shared_room_area_per_bed"),
              p + "observation_wards", "small hospital: wards combined (allowed by code)")
    r.add("ER nurse station", 1, std.f(A + "nurse_station_area"), A + "nurse_station_area")
    r.note("Ambulance canopy (external, not in GFA)", 1, p + "ambulance_canopy_required", "required by code")
    r.note("ER corridor clear width", 1, p + "corridor_min_width",
           f"≥ {std.f(p + 'corridor_min_width'):.2f} m — allowed for in the grossing factor")
    return r, {"bays": bays, "observation": obs, "isolation": iso, "resus_beds": resus}


def opd_rooms(total_beds_: int, std: Standards, settings: Settings) -> tuple[_Rooms, dict[str, int]]:
    """Outpatient department."""
    r = _Rooms("Outpatients (OPD)", std)
    p = C + "outpatient."
    exam = ceil_safe(total_beds_ * std.f(A + "opd_exam_rooms_per_100_beds") / 100.0)
    treat = ceil_safe(total_beds_ * std.f(A + "opd_treatment_rooms_per_100") / 100.0)
    dental = max(1, ceil_safe(total_beds_ * std.f(A + "opd_dental_rooms_per_100_beds") / 100.0)) \
        if settings.enabled("dental") else 0
    r.add("Examination room", exam, std.f(p + "exam_room_net_area"), p + "exam_room_net_area")
    r.add("Treatment room", treat, std.f(p + "treatment_room_net_area"), p + "treatment_room_net_area")
    r.add("Dental clinic", dental, std.f(p + "dental_room_net_area"), p + "dental_room_net_area")
    r.add("Plaster room", 1, std.f(p + "plaster_room_area"), p + "plaster_room_area")
    r.add("Plaster annex (plaster sink)", 1, std.f(A + "plaster_annex_area"), A + "plaster_annex_area")
    return r, {"exam": exam, "treatment": treat, "dental": dental}


RADIOLOGY_AREAS: dict[str, tuple[str, Optional[str]]] = {
    "xray": ("xray_room", None),
    "fluoroscopy": ("fluoroscopy_room", None),
    "ct": ("ct_room", "ct_control_room"),
    "mammography": ("mammography_room", None),
    "mri": ("mri_room_incl_control", None),
    "ultrasound": ("ultrasound_room", None),
}


def radiology_room_count(total_beds_: int, rule: dict) -> int:
    """rooms = max(min, floor(beds / per_beds))."""
    return max(int(rule["min"]), floor_safe(total_beds_ / float(rule["per_beds"])))


def radiology_rooms(total_beds_: int, std: Standards) -> tuple[_Rooms, dict[str, int]]:
    """Radiology rooms from the modality rules × code room areas."""
    r = _Rooms("Radiology / imaging", std)
    counts: dict[str, int] = {}
    for mod, (room_key, ctrl_key) in RADIOLOGY_AREAS.items():
        path = A + f"radiology_modalities.{mod}"
        if path not in std.items:
            continue
        n = radiology_room_count(total_beds_, std.v(path))
        counts[mod] = n
        area = std.f(C + f"radiology.{room_key}")
        label = mod.upper() if mod in ("ct", "mri") else mod.replace("xray", "X-ray").capitalize()
        r.add(f"{label} room", n, area, C + f"radiology.{room_key}")
        if ctrl_key:
            r.add(f"{label} control room", n, std.f(C + f"radiology.{ctrl_key}"), C + f"radiology.{ctrl_key}")
        if path not in r.sources:
            r.sources.append(path)
    return r, counts


def morgue_rooms(total_beds_: int, std: Standards) -> tuple[_Rooms, int]:
    """Morgue: preparation, family waiting, body drawers = max(min, beds × rate)."""
    r = _Rooms("Morgue", std)
    p = C + "morgue."
    drawers = max(std.i(p + "min_body_drawers"),
                  ceil_safe(total_beds_ * std.f(A + "morgue_drawers_per_100_beds") / 100.0))
    r.add("Preparation room", 1, std.f(p + "preparation_room"), p + "preparation_room")
    r.add("Family waiting", 1, std.f(p + "family_waiting"), p + "family_waiting")
    r.add("Body drawer", drawers, std.f(A + "morgue_area_per_drawer"), A + "morgue_area_per_drawer",
          f"max({std.i(p + 'min_body_drawers')} (code), beds × rate)")
    return r, drawers


def kitchen_meals(patients: float, beds: int, std: Standards) -> float:
    """meals/day = patients × meals_per_patient + beds × staff_meals_per_bed."""
    return patients * std.f(A + "meals_per_patient_per_day") + beds * std.f(A + "staff_meals_per_bed_per_day")


def kitchen_area(meals: float, std: Standards) -> tuple[float, str]:
    """Kitchen area by linear interpolation of the code table (P2 table 3-3)."""
    return interpolate_table(std.v(C + "kitchen.area_by_meals_per_day"), meals)


# ---------------------------------------------------------------------------
# Department assembly
# ---------------------------------------------------------------------------
def _dept(key: str, info: dict[str, str], rooms: _Rooms, driver: str, std: Standards,
          units: int = 1, beds: int = 0, formula: str = "") -> Department:
    dgf = std.f(A + "departmental_grossing_factor")
    net = rooms.net
    return Department(
        key=key, name=info["name"], group=info["group"], zone=info["zone"], placement=info["placement"],
        driver=driver, units=units, beds=beds, net_area=net, gross_area=net * dgf,
        rooms=rooms.lines, sources=rooms.sources + [A + "departmental_grossing_factor"],
        formula=formula or f"net {net:,.0f} m² × departmental grossing {dgf:g}",
    )


def size_departments(inputs: Inputs, std: Standards, settings: Settings, beds: BedResult) -> list[Department]:
    """All departments with room schedules, net and gross areas (MEP plant excluded)."""
    tb = beds.total_beds
    out: list[Department] = []

    # Ground floor group (order = left-to-right on the plan, front first)
    lobby = _per_bed_rooms("lobby_public", tb, std)
    out.append(_dept("lobby_public", DEPT_INFO["lobby_public"], lobby, f"{tb} beds × m²/bed", std))
    opd, opd_n = opd_rooms(tb, std, settings)
    out.append(_dept("outpatients", DEPT_INFO["outpatients"], opd,
                     f"{opd_n['exam']} exam, {opd_n['treatment']} treatment, {opd_n['dental']} dental rooms",
                     std, units=opd_n["exam"] + opd_n["treatment"] + opd_n["dental"]))
    for k in ("pharmacy", "medical_records"):
        out.append(_dept(k, DEPT_INFO[k], _per_bed_rooms(k, tb, std), f"{tb} beds × m²/bed", std))
    rad, rad_n = radiology_rooms(tb, std)
    out.append(_dept("radiology", DEPT_INFO["radiology"], rad,
                     ", ".join(f"{v} {k}" for k, v in rad_n.items() if v), std, units=sum(rad_n.values())))
    er, er_n = er_rooms(tb, std)
    out.append(_dept("emergency", DEPT_INFO["emergency"], er,
                     f"{er_n['bays']} bays + resus + {er_n['observation']} observation beds", std,
                     units=er_n["bays"]))

    # Clinical core
    ors, ors_n = or_rooms(tb, std)
    out.append(_dept("operating_theatres", DEPT_INFO["operating_theatres"], ors,
                     f"{ors_n['ors']} ORs ({ors_n['general']} general, {ors_n['special']} special), "
                     f"{ors_n['pacu']} PACU beds", std, units=ors_n["ors"]))
    out.append(_dept("cssd", DEPT_INFO["cssd"], _per_bed_rooms("cssd", tb, std), f"{tb} beds × m²/bed", std))
    if beds.icu > 0:
        out.append(_dept("icu", DEPT_INFO["icu"], icu_rooms(beds, std),
                         f"{beds.icu} beds in {len(beds.icu_units)} unit(s) (max "
                         f"{std.i(C + 'icu.max_beds_per_unit')}/unit)", std,
                         units=len(beds.icu_units), beds=beds.icu))
    if settings.enabled("cath_lab"):
        r = _Rooms("Cardiac cath lab", std)
        r.add("Cath lab room", std.i(A + "cath_rooms"), std.f(C + "cardiac_cath.cath_room_net_area"),
              C + "cardiac_cath.cath_room_net_area")
        out.append(_dept("cath_lab", DEPT_INFO["cath_lab"], r, f"{std.i(A + 'cath_rooms')} room(s)", std,
                         units=std.i(A + "cath_rooms")))
    out.append(_dept("laboratory", DEPT_INFO["laboratory"], _per_bed_rooms("laboratory", tb, std),
                     f"{tb} beds × m²/bed", std))

    # Maternity
    if settings.enabled("maternity_nicu") and beds.maternity > 0:
        ld, ld_n = ld_rooms(beds.maternity, std)
        out.append(_dept("labour_delivery", DEPT_INFO["labour_delivery"], ld,
                         f"{ld_n['delivery']} delivery rooms, {ld_n['recovery']} recovery beds", std,
                         units=ld_n["delivery"]))
        if beds.nicu_cots > 0:
            out.append(_dept("nicu", DEPT_INFO["nicu"], nicu_rooms(beds.nicu_cots, std),
                             f"{beds.nicu_cots} cots", std, units=beds.nicu_cots, beds=beds.nicu_cots))

    # Nursing units (one department per unit)
    counters: dict[str, int] = {}
    for u in beds.nursing_units:
        counters[u.kind] = counters.get(u.kind, 0) + 1
        info = WARD_KINDS[u.kind]
        rooms = nursing_unit_rooms(u.name, u.beds, std, kind=u.kind)
        out.append(_dept(f"ward_{u.kind}_{counters[u.kind]}", {**info, "name": u.name}, rooms,
                         f"{u.beds} beds (max {std.i(C + 'nursing_unit.max_beds_per_unit')}/unit)", std,
                         units=1, beds=u.beds))

    # Flex
    for k in ("administration", "staff_facilities"):
        out.append(_dept(k, DEPT_INFO[k], _per_bed_rooms(k, tb, std), f"{tb} beds × m²/bed", std))

    # Services / back of house (kitchen, laundry, stores, maintenance, morgue)
    if settings.enabled("kitchen"):
        meals = kitchen_meals(inputs.patients, tb, std)
        area, note = kitchen_area(meals, std)
        r = _Rooms("Kitchen", std)
        r.add("Kitchen (incl. stores, prep & wash)", 1, area, C + "kitchen.area_by_meals_per_day", note)
        out.append(_dept("kitchen", DEPT_INFO["kitchen"], r, f"{meals:,.0f} meals/day (code table)", std))
    for k in ("laundry", "stores", "maintenance"):
        if k == "laundry" and not settings.enabled("laundry"):
            continue
        out.append(_dept(k, DEPT_INFO[k], _per_bed_rooms(k, tb, std), f"{tb} beds × m²/bed", std))
    if settings.enabled("morgue"):
        mr, drawers = morgue_rooms(tb, std)
        out.append(_dept("morgue", DEPT_INFO["morgue"], mr, f"{drawers} body drawers", std, units=drawers))
    return out


def _per_bed_rooms(key: str, total_beds_: int, std: Standards) -> _Rooms:
    path = A + f"net_m2_per_bed.{key}"
    r = _Rooms(DEPT_INFO[key]["name"], std)
    r.add(f"{DEPT_INFO[key]['name']} (net, functional program)", 1, total_beds_ * std.f(path), path,
          f"{total_beds_} beds × {std.f(path):g} m²/bed (assumption)")
    return r


def mep_department(gross_area: float, std: Standards) -> Department:
    """MEP plant as a department (its area is solved in massing)."""
    r = _Rooms("MEP plant", std)
    r.add("MEP plant rooms", 1, gross_area, A + "mep_plant_share_of_gfa",
          "solved so that MEP = share × GFA (no departmental grossing)")
    info = DEPT_INFO["mep_plant"]
    return Department(key="mep_plant", name=info["name"], group=info["group"], zone=info["zone"],
                      placement=info["placement"], driver=f"{std.f(A + 'mep_plant_share_of_gfa'):.0%} of GFA",
                      net_area=gross_area, gross_area=gross_area, rooms=r.lines,
                      sources=[A + "mep_plant_share_of_gfa"],
                      formula="MEP = share × GFA; GFA = (Σ dept gross + cores) × building grossing / (1 − share)")


def total_isolation_rooms(depts: list[Department]) -> int:
    """Count isolation rooms (nursing units, ICU, ER, NICU)."""
    return sum(r.count for d in depts for r in d.rooms if "isolation" in r.room.lower() and "ante" not in r.room.lower())


def dept_lookup(depts: list[Department]) -> Callable[[str], Optional[Department]]:
    """Return a key -> department function."""
    m = {d.key: d for d in depts}
    return m.get
