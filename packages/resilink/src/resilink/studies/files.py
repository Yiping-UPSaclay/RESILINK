"""Answers that come by file: a plan or a finding made outside the lab, with any program and in any language.

* A **CSV** (or a spreadsheet saved as CSV) is enough. Its columns say what it is: ``action, asset[, hours]`` is a plan;
  ``asset, value`` or ``commune, value`` or ``x, y[, series]`` is a finding.
* A **JSON** or **YAML** file can say more: ``actions`` or ``finding``, and optionally ``objective`` (what the method
  itself optimised), ``case_id`` (the case it was made for), ``solve_s``, ``settings`` and ``notes``.

Errors name the line.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from resilink.plugin_api import Action, Finding, Plan

PLAN_COLUMNS = ("action", "asset", "hours")
_FINDINGS = {"assets": {"asset", "value"}, "communes": {"commune", "value"}, "curve": {"x", "y"}}
_NUMBERS = {"hours", "value", "x", "y"}


@dataclass(frozen=True)
class AnswerFile:
    answer: Plan | Finding
    case_id: str = ""
    solve_s: float | None = None
    settings: dict[str, Any] = field(default_factory=dict)


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # Excel's plain "CSV" on a French or English computer
        return raw.decode("cp1252")


def _first_problem(exc: ValidationError) -> str:
    e = exc.errors()[0]
    where = ".".join(map(str, e["loc"]))
    return f"{where + ': ' if where else ''}{e['msg'].removeprefix('Value error, ')}"


def _number(value: str, line: int, column: str, name: str) -> float:
    try:
        return float(value)
    except ValueError:
        raise ValueError(f"{name}, line {line}: {column} must be a number, not {value!r}") from None


def _read_csv(path: Path, text: str, title: str, value_name: str, unit: str) -> Plan | Finding:
    head = text.splitlines()[0] if text.strip() else ""
    sep = max(";,\t", key=head.count)  # French spreadsheets separate with semicolons and write decimal commas
    reader = csv.DictReader(io.StringIO(text), delimiter=sep)
    columns = {(c or "").strip().lower() for c in reader.fieldnames or []}
    rows: list[tuple[int, dict[str, Any]]] = []
    for raw in reader:
        line = reader.line_num
        if None in raw:
            raise ValueError(f"{path.name}, line {line}: more values than the header has columns")
        row: dict[str, Any] = {str(k).strip().lower(): v.strip() for k, v in raw.items() if v and v.strip()}
        if row:
            for c in _NUMBERS & set(row):
                row[c] = _number(row[c].replace(",", ".") if sep != "," else row[c], line, c, path.name)
            rows.append((line, row))
    if {"action", "asset"} <= columns:
        extra = sorted(columns - set(PLAN_COLUMNS) - {""})
        if extra:
            raise ValueError(f"{path.name}: a plan has the columns {', '.join(PLAN_COLUMNS)}, not {', '.join(extra)}")
        actions = []
        for line, row in rows:
            try:
                actions.append(Action.model_validate(row))
            except ValidationError as exc:
                raise ValueError(f"{path.name}, line {line}: {_first_problem(exc)}") from None
        return Plan(actions=tuple(actions))
    kind = next((k for k, need in _FINDINGS.items() if need <= columns), None)
    if kind is None:
        raise ValueError(f"{path.name}: the first line must name its columns: action, asset, hours for a plan; asset, value "
                         f"or commune, value or x, y for a finding. It has: {', '.join(sorted(columns - {''})) or 'none'}")
    return Finding.model_validate({"kind": kind, "title": title or path.stem.replace("_", " "), "value_name": value_name,
                                   "unit": unit, "rows": [r for _, r in rows]})


def read_answer(path: Path, title: str = "", value_name: str = "Value", unit: str = "") -> AnswerFile:
    """Read a plan or a finding. ``title``, ``value_name`` and ``unit`` describe a finding given as a CSV."""
    if not path.is_file():
        raise ValueError(f"no file {path}")
    return parse_answer(path.name, _text(path.read_bytes()), title, value_name, unit)


def parse_answer(name: str, text: str, title: str = "", value_name: str = "Value", unit: str = "") -> AnswerFile:
    """The same from the text of a file. ``name`` is that of the file: its ending says how to read it."""
    path = Path(name)
    kind = path.suffix.lower()
    try:
        if kind == ".csv":
            return AnswerFile(_read_csv(path, text, title, value_name, unit))
        if kind in (".xlsx", ".xls", ".ods"):
            raise ValueError(f"{path.name}: save the sheet as CSV first (File, Save as, CSV)")
        if kind not in (".json", ".yaml", ".yml"):
            raise ValueError(f"{path.name}: a plan or a finding is a .csv, .json or .yaml file")
        try:
            data = json.loads(text) if kind == ".json" else yaml.safe_load(text)
        except (json.JSONDecodeError, yaml.YAMLError) as exc:
            raise ValueError(f"{path.name} cannot be read: {exc}") from None
        if not isinstance(data, dict) or ("actions" in data) == ("finding" in data):
            raise ValueError(f"{path.name}: give either `actions` (a plan) or `finding`")
        about = {k: data.pop(k) for k in ("case_id", "solve_s", "settings") if data.get(k) is not None}
        data = {k: v for k, v in data.items() if k not in ("case_id", "solve_s", "settings")}
        answer = Plan.model_validate(data) if "actions" in data else Finding.model_validate(data["finding"])
        return AnswerFile(answer, case_id=str(about.get("case_id", "")), settings=dict(about.get("settings", {})),
                          solve_s=float(about["solve_s"]) if "solve_s" in about else None)
    except ValidationError as exc:
        raise ValueError(f"{path.name}: {_first_problem(exc)}") from None
