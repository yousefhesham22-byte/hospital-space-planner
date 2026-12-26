"""Shared fixtures for the core tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.models import Settings  # noqa: E402
from core.pipeline import base_standards, example_inputs, prepare_standards, run_project  # noqa: E402


@pytest.fixture(scope="session")
def std():
    """Standards as used for a new hospital (no edits)."""
    return prepare_standards(Settings())


@pytest.fixture(scope="session")
def base():
    """Raw loaded standards."""
    return base_standards()


@pytest.fixture(scope="session")
def example():
    """Result of the worked example (20,000 m², 40 %, 30 m, 150 patients)."""
    res, rep = run_project(example_inputs())
    assert res is not None, [m.message for m in rep.errors]
    return res


def modified_base(changes: dict):
    """A copy of the loaded standards with some values changed (for testing the validation rules)."""
    b = base_standards().model_copy(deep=True)
    for path, value in changes.items():
        b.items[path] = b.items[path].model_copy(update={"value": value})
    return b


#: A spread of feasible-looking inputs used by property-style tests.
CASES = [
    {"land_area_m2": 20000, "coverage_pct": 40, "height_limit_m": 30, "patients": 150},
    {"land_area_m2": 12000, "coverage_pct": 50, "height_limit_m": 40, "patients": 90},
    {"land_area_m2": 50000, "coverage_pct": 35, "height_limit_m": 45, "patients": 420},
    {"land_area_m2": 8000, "coverage_pct": 60, "height_limit_m": 25, "patients": 40},
    {"land_area_m2": 90000, "coverage_pct": 40, "height_limit_m": 60, "patients": 900},
]


@pytest.fixture(scope="session", params=range(len(CASES)), ids=[f"case{i}" for i in range(len(CASES))])
def case_result(request):
    """Results for a spread of inputs (both basement settings for the first cases)."""
    res, _ = run_project(CASES[request.param], with_suggestions=False)
    assert res is not None
    return res
