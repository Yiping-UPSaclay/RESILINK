"""Which scenarios of a release the built-in hazard models can simulate, read from its table alone.

Building a hazard model intersects its shapes with every asset, which takes seconds on a real territory. A form that
offers disasters to choose, or an estimate of how long a run takes, only needs the list. A test checks that the list is
the models' own (``tests/unit/test_new_studies.py``).
"""

from __future__ import annotations

from typing import Any

import pandas as pd

HAZARDS = {"flood_footprints": "flood", "fire_footprints": "wildfire"}  # built-in hazard model -> what it simulates
FUTURE = "_cc"  # ending of the sets mapped for a future climate


def offered(model: str, params: dict[str, Any], table: pd.DataFrame) -> pd.DataFrame | None:
    """Every scenario the model could simulate with these parameters, whatever the ones chosen in ``scenarios``. None for
    a model from elsewhere: only building it would tell."""
    hazard = HAZARDS.get(model)
    if hazard is None:
        return None
    rows = pd.DataFrame(table).drop(columns="geometry", errors="ignore")
    rows = rows[rows["hazard"] == hazard]
    if hazard == "flood":
        return rows.sort_values(["set_id", "return_period_y"])
    if "set_kind" not in rows.columns:
        return rows.iloc[:0]
    rows = rows[rows["set_id"] == params.get("set_id", "effis_burnt_areas")]
    return rows[rows["area_ha"] >= float(params.get("min_area_ha") or 0.0)].sort_values("scenario_id")


def simulated(model: str, params: dict[str, Any], table: pd.DataFrame) -> list[str] | None:
    """The scenarios the model will simulate: those named in its parameters, or all it can."""
    rows = offered(model, params, table)
    if rows is None:
        return None
    chosen = params.get("scenarios")
    return [str(s) for s in rows["scenario_id"] if not chosen or s in set(chosen)]


def two_climates(rows: pd.DataFrame) -> bool:
    """Whether scenarios of today's climate and of a future one are together: an average year would count both."""
    future = rows["set_id"].fillna("").astype(str).str.endswith(FUTURE)
    return bool(future.any() and not future.all())
