"""Pydantic data models shared by every core module and the GUI.

Nothing in here performs planning calculations; the models only describe and
validate data (inputs, standards values with their sources, and results).
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Standards
# ---------------------------------------------------------------------------
class Category(str, Enum):
    """Origin of a value in the standards files."""

    CODE = "egyptian_code"
    CODE_EXISTING = "egyptian_code_existing_buildings"
    ASSUMPTION = "planning_assumptions"


CATEGORY_BADGE: dict[Category, str] = {
    Category.CODE: "Egyptian code",
    Category.CODE_EXISTING: "Egyptian code (P3 existing)",
    Category.ASSUMPTION: "Planning assumption",
}

DOC_NAMES: dict[str, str] = {
    "P1": "Egyptian code P1",
    "P2": "Egyptian code P2",
    "P3": "Egyptian code P3",
}


class StdItem(BaseModel):
    """One value from standards.yaml with its source information attached."""

    model_config = ConfigDict(extra="forbid")

    path: str
    category: Category
    value: Any
    unit: Optional[str] = None
    doc: Optional[str] = None
    pdf_page: Optional[int | list[int]] = None
    clause: Optional[str] = None
    verified: bool = False
    notes: Optional[str] = None
    source: Optional[str] = None
    supplementary: bool = False  # True = defined in supplementary_assumptions.yaml

    @property
    def is_code(self) -> bool:
        """True for Egyptian-code values (new or existing-building parts)."""
        return self.category in (Category.CODE, Category.CODE_EXISTING)

    @property
    def badge(self) -> str:
        """Short badge text for the UI."""
        return CATEGORY_BADGE[self.category]

    def reference(self) -> str:
        """Human readable source, e.g. 'Egyptian code P1 p.49 cl. 1/2/3/1'."""
        if self.is_code and self.doc:
            pages = self.pdf_page
            if isinstance(pages, list):
                page_txt = "p." + "–".join(str(p) for p in pages)
            elif pages is not None:
                page_txt = f"p.{pages}"
            else:
                page_txt = ""
            parts = [DOC_NAMES.get(self.doc, self.doc), page_txt]
            if self.clause:
                parts.append(f"cl. {self.clause}")
            return " ".join(p for p in parts if p)
        base = "Planning assumption — the code leaves this to the MoH-approved functional program"
        if self.supplementary:
            base += " (tool default, supplementary_assumptions.yaml)"
        return base


class Standards(BaseModel):
    """All standards values, flattened to dotted paths, plus metadata."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    items: dict[str, StdItem]
    meta: dict[str, Any] = Field(default_factory=dict)
    project_type: str = "New hospital"

    def item(self, path: str) -> StdItem:
        """Return the StdItem at *path* (raises KeyError with a clear message)."""
        try:
            return self.items[path]
        except KeyError as exc:  # pragma: no cover - defensive
            raise KeyError(f"standards value not found: {path}") from exc

    def v(self, path: str) -> Any:
        """Return the value at *path*."""
        return self.item(path).value

    def f(self, path: str) -> float:
        """Return the numeric value at *path* as float."""
        return float(self.item(path).value)

    def i(self, path: str) -> int:
        """Return the numeric value at *path* as int."""
        return int(round(float(self.item(path).value)))


# ---------------------------------------------------------------------------
# Inputs & settings
# ---------------------------------------------------------------------------
PROJECT_NEW = "New hospital"
PROJECT_UPGRADE = "Upgrade of existing hospital"
ProjectType = Literal["New hospital", "Upgrade of existing hospital"]

#: Departments the user may switch off (key -> label).
TOGGLEABLE_DEPARTMENTS: dict[str, str] = {
    "maternity_nicu": "Maternity, L&D and NICU",
    "paediatrics": "Paediatric in-patient unit",
    "cath_lab": "Cardiac cath lab",
    "burns": "Burns unit",
    "dental": "Dental clinics (OPD)",
    "kitchen": "Kitchen",
    "laundry": "Laundry",
    "morgue": "Morgue",
}


class Inputs(BaseModel):
    """The four required user inputs (already validated)."""

    land_area_m2: float = Field(gt=0, description="Net site area, m²")
    coverage_pct: float = Field(gt=0, le=100, description="Maximum ground coverage, %")
    height_limit_m: float = Field(gt=0, description="Maximum building height, m")
    patients: float = Field(gt=0, description="Average daily in-patient census")


class Settings(BaseModel):
    """Optional settings chosen in the sidebar."""

    project_type: ProjectType = PROJECT_NEW
    departments_enabled: dict[str, bool] = Field(
        default_factory=lambda: {k: True for k in TOGGLEABLE_DEPARTMENTS}
    )
    #: Department keys placed in the basement (only keys allowed by the planning rules are used).
    basement_departments: list[str] = Field(default_factory=list)
    project_name: str = ""
    #: add the outlets circled as optional in the gas reference (slide 7)
    gas_optional_outlets: bool = False

    def enabled(self, key: str) -> bool:
        """True when a toggleable department is switched on (default on)."""
        return bool(self.departments_enabled.get(key, True))

    def in_basement(self, key: str) -> bool:
        """True when the department is placed in the basement."""
        return key in self.basement_departments

    @property
    def use_basement(self) -> bool:
        """True when at least one department goes to the basement."""
        return bool(self.basement_departments)


# ---------------------------------------------------------------------------
# Sizing results
# ---------------------------------------------------------------------------
class RoomLine(BaseModel):
    """One line of a department's room schedule."""

    department: str
    room: str
    count: int
    area_each: float
    total: float
    basis: Literal["code", "assumption", "derived"] = "code"
    source: Optional[str] = None  # standards path
    notes: str = ""


class NursingUnit(BaseModel):
    """A nursing (or ICU) unit with its bed count."""

    name: str
    kind: str
    beds: int


class BedResult(BaseModel):
    """Bed numbers and their split into units."""

    patients: float
    total_beds: int
    general: int
    icu: int
    maternity: int
    paediatric: int
    burns: int
    nicu_cots: int
    shares_used: dict[str, float]
    nursing_units: list[NursingUnit] = Field(default_factory=list)
    icu_units: list[NursingUnit] = Field(default_factory=list)
    isolation_rooms: int = 0

    @property
    def ward_beds(self) -> int:
        """Beds in standard nursing units (general + maternity + paediatric + burns)."""
        return self.general + self.maternity + self.paediatric + self.burns


class Department(BaseModel):
    """A department (or a single nursing unit) with its areas."""

    key: str
    name: str
    group: str
    zone: Literal["clinical_high", "clinical_normal", "support"]
    placement: str
    driver: str
    units: int = 1
    beds: int = 0
    net_area: float
    gross_area: float
    rooms: list[RoomLine] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    formula: str = ""


# ---------------------------------------------------------------------------
# Cores, massing, stacking, layout
# ---------------------------------------------------------------------------
class LiftResult(BaseModel):
    """Lift numbers by type and the rules that produced them."""

    bed: int = 0
    visitor: int = 0
    service: int = 0
    firefighter: int = 0
    traffic_study_required: bool = False
    bed_rule: str = ""
    notes: list[str] = Field(default_factory=list)

    @property
    def total(self) -> int:
        """Total number of lifts."""
        return self.bed + self.visitor + self.service + self.firefighter

    @property
    def types(self) -> int:
        """Number of distinct lift types provided."""
        return sum(1 for n in (self.bed, self.visitor, self.service, self.firefighter) if n > 0)


class CoreResult(BaseModel):
    """Vertical circulation per floor."""

    lifts: LiftResult
    stairs: int
    stair_width: float
    stair_enclosure: tuple[float, float]
    stair_area_each: float
    lift_shaft_area: float
    lift_lobby_area: float
    stair_area: float
    riser_area: float
    per_floor_area: float
    n_cores: int
    core_areas_by_wing: list[list[float]]
    plate_length: float
    stair_spacing: float
    wings: int = 1
    stairs_per_wing: int = 0


class MassingResult(BaseModel):
    """Building massing numbers."""

    max_footprint: float
    max_floors: int
    footprint: float
    plate_length: float
    plate_depth: float
    floors_above: int
    basement_levels: int
    height: float
    built_area_above: float
    built_area_total: float
    far: float
    coverage_used_pct: float
    floors_by_formula: int
    gfa: float
    ground_floor_need: float
    fits_ground: bool
    fits_height: bool
    search_steps: int = 0
    wings: int = 1
    court_width: float = 0.0
    bounding_depth: float = 0.0
    site_side: float = 0.0
    fits_site_shape: bool = True


class ParkingResult(BaseModel):
    """Parking and site use."""

    required_spaces: int
    surface_capacity: int
    surface_spaces: int
    basement_spaces: int
    basement_area: float
    basement_levels: int
    ambulance_bays: int
    landscape_area: float
    open_site_area: float
    surface_parking_area: float


class Rect(BaseModel):
    """Axis-aligned rectangle on a floor plate (metres)."""

    x: float
    y: float
    w: float
    d: float

    @property
    def area(self) -> float:
        """Rectangle area in m²."""
        return self.w * self.d

    @property
    def cx(self) -> float:
        """Centre x."""
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        """Centre y."""
        return self.y + self.d / 2.0


class Placement(BaseModel):
    """A department (or part of one) on a floor."""

    dept_key: str
    floor: int
    area: float
    split: bool = False
    rects: list[Rect] = Field(default_factory=list)


class CoreBlock(BaseModel):
    """A vertical core on the plan."""

    name: str
    area: float
    contents: str
    rect: Rect
    wing: int = 0
    has_lifts: bool = False


class Floor(BaseModel):
    """One building level with its area balance."""

    index: int
    name: str
    elevation: float
    height: float
    width: float
    depth: float
    area: float
    core_area: float
    capacity: float
    dept_area: float
    circulation_area: float
    free_area: float
    utilization: float
    departments: list[str] = Field(default_factory=list)
    corridors: list[Rect] = Field(default_factory=list)
    links: list[Rect] = Field(default_factory=list)  # bridge corridors across the light courts
    cores: list[CoreBlock] = Field(default_factory=list)
    wings: int = 1
    court: float = 0.0

    @property
    def bounding_depth(self) -> float:
        """Overall depth of the plate including light courts."""
        return self.wings * self.depth + (self.wings - 1) * self.court


# ---------------------------------------------------------------------------
# Room layout, site, movement, medical gases
# ---------------------------------------------------------------------------
class RoomRect(BaseModel):
    """One room drawn inside a department rectangle."""

    dept_key: str
    floor: int
    room: str
    area: float
    rect: Rect
    door: Optional[tuple[float, float, float, float]] = None  # x0, y0, x1, y1 on the corridor side
    kind: Literal["room", "support"] = "room"
    gases: dict[str, int] = Field(default_factory=dict)  # gas key -> terminal units in this room


class Entrance(BaseModel):
    """A building entrance on the ground floor."""

    key: str
    name: str
    x: float
    y: float
    dx: float  # outward direction (unit vector)
    dy: float
    dept_key: str = ""


class SiteZone(BaseModel):
    """A zone of the site plan (parking, landscape, service yard …)."""

    kind: str
    name: str
    rect: Rect


class SetbackCheck(BaseModel):
    """Distance of the oxygen tank from a feature, against the code minimum."""

    feature: str
    required_m: float
    provided_m: float
    ok: bool
    source: str = ""


class SitePlan(BaseModel):
    """Schematic site plan in site coordinates (y = 0 is the street side)."""

    width: float
    depth: float
    origin_x: float  # building plate origin on the site
    origin_y: float
    zones: list[SiteZone] = Field(default_factory=list)
    entrances: list[Entrance] = Field(default_factory=list)  # building coordinates
    lox_tank: Optional[Rect] = None  # site coordinates
    lox_checks: list[SetbackCheck] = Field(default_factory=list)


class FlowSegment(BaseModel):
    """Polyline of a movement route on one floor (building coordinates)."""

    floor: int
    xs: list[float]
    ys: list[float]


class FlowHop(BaseModel):
    """Vertical part of a route (lift ride)."""

    from_floor: int
    to_floor: int
    x: float
    y: float
    lift: str


class FlowPath(BaseModel):
    """One movement route (e.g. ambulance → ER → radiology → OR)."""

    key: str
    name: str
    color: str
    description: str = ""
    nodes: list[str] = Field(default_factory=list)  # readable stop names in order
    segments: list[FlowSegment] = Field(default_factory=list)
    hops: list[FlowHop] = Field(default_factory=list)
    horizontal_m: float = 0.0
    lift_rides: int = 0
    floors_travelled: int = 0
    time_min: float = 0.0


class TravelDistance(BaseModel):
    """Travel between two departments."""

    origin: str
    destination: str
    horizontal_m: float
    floors: int
    time_min: float
    limit: str = ""
    ok: Optional[bool] = None
    note: str = ""


class GasOutletRow(BaseModel):
    """Terminal units of one department on one floor."""

    dept_key: str
    department: str
    floor: int
    area_type: str
    outlets: dict[str, int]
    design_flow_lpm: dict[str, float]
    positions: int = 0  # beds / trolley spaces / rooms with outlets
    o2_calc: list[str] = Field(default_factory=list)  # how the oxygen flow was worked out


class GasPlantItem(BaseModel):
    """One plant / source item of the medical gas system."""

    gas: str
    item: str
    value: str
    basis: str


class GasResult(BaseModel):
    """Medical gas program: terminal units, design flows, sources, valves and alarms."""

    gases: dict[str, dict[str, str]]  # key -> {name, colour}
    rows: list[GasOutletRow] = Field(default_factory=list)
    totals_outlets: dict[str, int] = Field(default_factory=dict)
    totals_flow_lpm: dict[str, float] = Field(default_factory=dict)
    by_floor_outlets: dict[int, dict[str, int]] = Field(default_factory=dict)
    by_floor_flow_lpm: dict[int, dict[str, float]] = Field(default_factory=dict)
    plant: list[GasPlantItem] = Field(default_factory=list)
    zone_valves: int = 0
    area_alarms: int = 0
    master_alarms: int = 0
    o2_monthly_m3: tuple[float, float] = (0.0, 0.0)
    anaesthesia_points: int = 0
    riser_points: list[tuple[int, float, float]] = Field(default_factory=list)  # wing, x, y
    plant_floor: int = 0
    notes: list[str] = Field(default_factory=list)
    basis: str = ""


# ---------------------------------------------------------------------------
# Validation and the complete result
# ---------------------------------------------------------------------------
class ValidationMessage(BaseModel):
    """A validation result with a plain-language why and what-to-change."""

    level: Literal["ok", "error", "warning", "suggestion"]
    code: str
    field: Optional[str] = None
    message: str
    why: str = ""
    fix: str = ""


class ValidationReport(BaseModel):
    """All validation messages of one run."""

    messages: list[ValidationMessage] = Field(default_factory=list)

    @property
    def errors(self) -> list[ValidationMessage]:
        """Blocking messages."""
        return [m for m in self.messages if m.level == "error"]

    @property
    def warnings(self) -> list[ValidationMessage]:
        """Non-blocking warnings."""
        return [m for m in self.messages if m.level == "warning"]

    @property
    def suggestions(self) -> list[ValidationMessage]:
        """Suggestions to make an infeasible site work."""
        return [m for m in self.messages if m.level == "suggestion"]

    @property
    def oks(self) -> list[ValidationMessage]:
        """Passed checks."""
        return [m for m in self.messages if m.level == "ok"]

    def extend(self, other: "ValidationReport") -> None:
        """Append another report's messages."""
        self.messages.extend(other.messages)


class TraceItem(BaseModel):
    """Formula and source information for one reported number."""

    label: str
    value: Any
    unit: str = ""
    formula: str = ""
    sources: list[str] = Field(default_factory=list)


class Result(BaseModel):
    """Complete result of one project run."""

    inputs: Inputs
    settings: Settings
    status: Literal["Feasible", "Feasible with warnings", "Not feasible"]
    validation: ValidationReport
    beds: BedResult
    departments: list[Department]
    cores: CoreResult
    massing: MassingResult
    parking: ParkingResult
    floors: list[Floor]
    placements: list[Placement]
    rooms: list[RoomRect] = Field(default_factory=list)
    site: Optional[SitePlan] = None
    flows: list[FlowPath] = Field(default_factory=list)
    distances: list[TravelDistance] = Field(default_factory=list)
    gases: Optional[GasResult] = None
    gfa_parts: dict[str, float] = Field(default_factory=dict)
    trace: dict[str, TraceItem] = Field(default_factory=dict)
    kitchen_meals: float = 0.0

    @property
    def gfa(self) -> float:
        """Program gross floor area, m²."""
        return self.massing.gfa

    @property
    def gfa_per_bed(self) -> float:
        """GFA per bed, m²/bed."""
        return self.massing.gfa / max(self.beds.total_beds, 1)

    def department(self, key: str) -> Department:
        """Return a department by key."""
        for d in self.departments:
            if d.key == key:
                return d
        raise KeyError(key)

    def has_department(self, key: str) -> bool:
        """True when the department is part of the program."""
        return any(d.key == key for d in self.departments)

    def dept_floors(self, key: str) -> list[int]:
        """Floors on which a department is placed."""
        return sorted({p.floor for p in self.placements if p.dept_key == key})

    def floor(self, index: int) -> Floor:
        """Floor by index."""
        return next(f for f in self.floors if f.index == index)
