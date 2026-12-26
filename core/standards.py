"""Load and validate standards.yaml, expose typed accessors, keep source info.

The loader flattens the YAML tree into dotted paths. A *leaf* is a mapping that
holds a ``value`` (or a ``table`` / ``rules`` / ``per_beds`` block). Each leaf
becomes a :class:`~core.models.StdItem` that keeps its document, PDF page,
clause, verified flag and notes, so the UI can show the source next to any
number.

``config/supplementary_assumptions.yaml`` holds planning assumptions that the
build prompt needs but ``standards.yaml`` does not define (for example a nurse
station area). They are merged into ``planning_assumptions`` and flagged as
supplementary. ``standards.yaml`` itself is never modified.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Optional

import yaml

from .models import PROJECT_UPGRADE, Category, Standards, StdItem

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
STANDARDS_FILE = CONFIG_DIR / "standards.yaml"
SUPPLEMENTARY_FILE = CONFIG_DIR / "supplementary_assumptions.yaml"

_LEAF_MARKERS = ("value", "table", "rules", "per_beds")
_META_KEYS = {"unit", "doc", "pdf_page", "clause", "verified", "notes", "source"}

#: Paths the calculation pipeline needs. Loading fails clearly if one is missing.
REQUIRED_PATHS: tuple[str, ...] = (
    "egyptian_code.nursing_unit.max_beds_per_unit",
    "egyptian_code.nursing_unit.single_room_min_area",
    "egyptian_code.nursing_unit.max_beds_per_ward_room",
    "egyptian_code.nursing_unit.shared_room_area_per_bed",
    "egyptian_code.nursing_unit.bathroom_min_area",
    "egyptian_code.nursing_unit.isolation_rooms_per_unit_min",
    "egyptian_code.nursing_unit.exam_treatment_room_min_area",
    "egyptian_code.nursing_unit.support_spaces_min_per_bed",
    "egyptian_code.icu.max_beds_per_unit",
    "egyptian_code.icu.area_per_bed",
    "egyptian_code.icu.beds_per_nurse_station",
    "egyptian_code.nicu.area_per_cot",
    "egyptian_code.operating_theatres.general_or_net_area",
    "egyptian_code.kitchen.area_by_meals_per_day",
    "egyptian_code.lifts.bed_lifts_rule",
    "egyptian_code.stairs.max_distance_between_escape_stairs",
    "planning_assumptions.target_occupancy",
    "planning_assumptions.bed_mix.general_inpatient",
    "planning_assumptions.departmental_grossing_factor",
    "planning_assumptions.building_grossing_factor",
    "planning_assumptions.nurse_station_area",
    "planning_assumptions.basement_allowed_departments",
)


def _is_leaf(node: Any) -> bool:
    return isinstance(node, dict) and any(k in node for k in _LEAF_MARKERS)


def _leaf_value(node: dict[str, Any]) -> Any:
    """Extract the value part of a leaf (whole table/rules dicts are kept)."""
    if "value" in node:
        return node["value"]
    if "table" in node:
        return {float(k): float(v) for k, v in node["table"].items()}
    if "rules" in node:
        return {"rules": node["rules"], "extras": node.get("extras", [])}
    return {k: v for k, v in node.items() if k not in _META_KEYS}


def _walk(node: Any, prefix: str, category: Category, supplementary: bool) -> Iterable[StdItem]:
    if not isinstance(node, dict):
        return
    for key, child in node.items():
        path = f"{prefix}.{key}"
        if _is_leaf(child):
            pages = child.get("pdf_page")
            value = _leaf_value(child)
            yield StdItem(
                path=path,
                category=category,
                value=value,
                unit=None if child.get("unit") is None else str(child.get("unit")),
                doc=child.get("doc"),
                pdf_page=pages,
                clause=None if child.get("clause") is None else str(child.get("clause")),
                verified=bool(child.get("verified", False)),
                notes=child.get("notes"),
                source=child.get("source"),
                supplementary=supplementary,
            )
        elif isinstance(child, dict):
            yield from _walk(child, path, category, supplementary)


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} is not a YAML mapping")
    return data


def load_standards(
    standards_file: Path = STANDARDS_FILE,
    supplementary_file: Optional[Path] = SUPPLEMENTARY_FILE,
) -> Standards:
    """Load standards.yaml (+ supplementary assumptions) into a validated Standards."""
    raw = _read_yaml(standards_file)
    items: dict[str, StdItem] = {}
    for cat in Category:
        for it in _walk(raw.get(cat.value, {}), cat.value, cat, supplementary=False):
            items[it.path] = it
    if supplementary_file is not None and supplementary_file.exists():
        sup = _read_yaml(supplementary_file)
        for it in _walk(sup.get("planning_assumptions", {}), "planning_assumptions",
                        Category.ASSUMPTION, supplementary=True):
            if it.path in items:
                raise ValueError(f"supplementary value duplicates standards.yaml: {it.path}")
            items[it.path] = it
    std = Standards(items=items, meta=raw.get("meta", {}))
    missing = [p for p in REQUIRED_PATHS if p not in std.items]
    if missing:
        raise ValueError("standards file is missing required values: " + ", ".join(missing))
    return std


# ---------------------------------------------------------------------------
# Summary (step 1 of the build instructions)
# ---------------------------------------------------------------------------
def summary(std: Standards) -> dict[str, int]:
    """Count values per category (supplementary assumptions counted separately)."""
    out = {c.value: 0 for c in Category}
    out["supplementary_assumptions"] = 0
    for it in std.items.values():
        if it.supplementary:
            out["supplementary_assumptions"] += 1
        else:
            out[it.category.value] += 1
    return out


# ---------------------------------------------------------------------------
# Project type
# ---------------------------------------------------------------------------
def effective_standards(std: Standards, project_type: str) -> Standards:
    """Return a copy where Part 3 (existing-building) values replace Part 1/2 values.

    Only used when the project type is 'Upgrade of existing hospital'.
    """
    out = std.model_copy(deep=True)
    out.project_type = project_type
    if project_type != PROJECT_UPGRADE:
        return out
    prefix = Category.CODE_EXISTING.value + "."
    for path, it in std.items.items():
        if not path.startswith(prefix):
            continue
        target = Category.CODE.value + "." + path[len(prefix):]
        if target in out.items:
            replaced = it.model_copy(deep=True)
            replaced.path = target
            replaced.notes = ((it.notes + "; ") if it.notes else "") + "Part 3 relaxed value (existing building)"
            out.items[target] = replaced
    return out


def ratio_value(std: Standards, path: str, default: float = 0.0) -> float:
    """Return a numeric value or *default* if the path does not exist."""
    return std.f(path) if path in std.items else default


if __name__ == "__main__":  # pragma: no cover - manual summary
    s = load_standards()
    for k, n in summary(s).items():
        print(f"{k:35s} {n}")
