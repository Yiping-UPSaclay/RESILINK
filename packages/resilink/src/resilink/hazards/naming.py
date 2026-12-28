"""What a hazard scenario is called: 'River flood, 100 years', 'Martigues fire, 4 August 2020'."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

_WATERS = {"river": "River flood", "sea": "Sea flood"}
_CATALOGUE = "event_catalogue"


def _given(value: Any) -> bool:
    return value is not None and value == value and value != ""  # NaN is not equal to itself


def scenario_title(row: Mapping[str, Any]) -> str:
    """A name people can read, from the scenario's row in ``hazard_scenarios``; its id when the row says too little."""
    hazard, set_id, sid = (str(row.get(k) or "") for k in ("hazard", "set_id", "scenario_id"))
    if row.get("set_kind") == _CATALOGUE:
        kind = "fire" if hazard == "wildfire" else hazard.replace("_", " ")
        what = f"{row['commune']} {kind}" if _given(row.get("commune")) else kind.capitalize()
        if not _given(row.get("fire_start")):
            return f"{what} ({sid})"
        start = datetime.fromisoformat(str(row["fire_start"]))
        return f"{what}, {start.day} {start:%B} {start.year}"
    years = row.get("return_period_y")
    if not hazard or not _given(years):
        return sid
    parts = set_id.split("_")
    what = next((name for word, name in _WATERS.items() if word in parts), hazard.replace("_", " ").capitalize())
    return f"{what}, {float(years):,.0f} years" + (", future climate" if sid.endswith("cc") else "")
