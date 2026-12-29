"""Methods that work on top of the simulation (ADR-0014): what they are given, and what they answer.

A *method* answers a question. It is given a *case*, the same tables whether it is an installed Python package or a
program of any language that reads the exported files, and answers with a *plan* (a list of actions) or a *finding* (values
by asset or by commune, or a curve). It never judges its own plan: the lab simulates every plan of a study on the same
disasters. Actions share one vocabulary; a new kind of action comes with the first method that needs it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from resilink.plugin_api.cards import DataNeed, Maturity
from resilink.plugin_api.versioning import check_id, check_semver, check_spec

ActionKind = Literal["protect", "add_backup"]
FindingKind = Literal["assets", "communes", "curve"]
FINDING_COLUMNS: dict[str, tuple[str, ...]] = {"assets": ("asset", "value"), "communes": ("commune", "value"),
                                               "curve": ("x", "y")}


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Action(_Frozen):
    """One thing to do before the event. ``protect``: the hazard no longer damages the asset or line (A-PLAN-01);
    ``add_backup``: the asset holds ``hours`` longer without the other systems it relies on (A-PLAN-02)."""

    action: ActionKind
    asset: str = Field(min_length=1)  # the rid of an asset or a line
    hours: float | None = Field(None, gt=0, le=8760)

    @model_validator(mode="after")
    def _hours_of_backup(self) -> Action:
        if self.action == "add_backup" and self.hours is None:
            raise ValueError("add_backup says for how many hours")
        if self.action != "add_backup" and self.hours is not None:
            raise ValueError(f"{self.action} takes no hours")
        return self


class Objective(_Frozen):
    """What the method itself optimised, in its own terms. Shown beside the lab's evaluation, never mixed with it."""

    name: str = Field(min_length=1)
    value: float
    unit: str = ""


class Plan(_Frozen):
    """A result that acts: a list of actions, in any order."""

    actions: tuple[Action, ...] = ()
    objective: Objective | None = None
    notes: str = ""

    @field_validator("actions")
    @classmethod
    def _once(cls, v: tuple[Action, ...]) -> tuple[Action, ...]:
        seen: set[tuple[str, str]] = set()
        for a in v:
            if (a.action, a.asset) in seen:
                raise ValueError(f"{a.action} is given twice for {a.asset}")
            seen.add((a.action, a.asset))
        return v

    def content(self) -> list[dict[str, Any]]:
        """The actions alone, sorted: two methods that choose the same actions have the same plan."""
        return [a.model_dump(mode="json") for a in sorted(self.actions, key=lambda a: (a.action, a.asset))]


class Finding(_Frozen):
    """A result that explains: values by asset or by commune, or a curve (``series`` tells several curves apart)."""

    kind: FindingKind
    title: str = Field(min_length=1)
    value_name: str = "Value"
    unit: str = ""
    x_name: str = ""  # curves only
    rows: tuple[dict[str, Any], ...] = Field(min_length=1)
    notes: str = ""

    @model_validator(mode="after")
    def _columns(self) -> Finding:
        need = FINDING_COLUMNS[self.kind]
        numbers = need if self.kind == "curve" else ("value",)
        allowed = {*need, *(("series",) if self.kind == "curve" else ())}
        for n, row in enumerate(self.rows, start=1):
            missing = [c for c in need if row.get(c) in (None, "")]
            if missing:
                raise ValueError(f"row {n} of the finding has no {' or '.join(missing)}")
            unknown = sorted(set(row) - allowed)
            if unknown:
                raise ValueError(f"row {n} of the finding has columns nobody reads: {unknown}")
            if any(not isinstance(row[c], (int, float)) or row[c] != row[c] for c in numbers):
                raise ValueError(f"row {n} of the finding: {' and '.join(numbers)} must be numbers")
        return self


class Limits(_Frozen):
    """What a plan may not exceed. At least one of the two for a question that asks for a plan."""

    max_actions: int | None = Field(None, ge=1)
    budget: float | None = Field(None, gt=0)
    unit: str = ""  # of the budget and the costs, e.g. "k€"


@dataclass(frozen=True)
class Case:
    """Everything a method needs for one question on one territory. The exported files hold the same tables.

    ``nodes`` and ``edges`` (the networks, with every attribute the release has), ``dependencies`` (who relies on whom,
    how likely), ``disruptions`` (the scenarios and their weight in an average year), ``failures`` (how likely each
    exposed asset or line is to fail in each scenario), ``people`` (whom each asset serves), ``costs`` (when known).
    """

    case_id: str
    question: str
    release_id: str
    actions: tuple[str, ...]
    limits: Limits
    tables: Mapping[str, pd.DataFrame] = field(repr=False)

    def table(self, name: str) -> pd.DataFrame:
        return self.tables.get(name, pd.DataFrame())

    def missing(self, needs: tuple[DataNeed, ...]) -> list[DataNeed]:
        """The needs this case cannot meet: a table that is not there, or a column nobody filled."""
        def lacks(n: DataNeed) -> bool:
            t = self.table(n.table)
            return t.empty or any(c not in t.columns or bool(t[c].isna().all()) for c in n.columns)

        return [n for n in needs if lacks(n)]


class MethodCard(_Frozen):
    id: str
    version: str  # SemVer of the method, independent of the package version
    title: str
    summary: str  # what it does AND when to use it
    authors: tuple[str, ...] = Field(min_length=1)
    paper: str | None = None  # its id in knowledge/papers.yaml
    licence: str  # SPDX identifier
    maturity: Maturity
    questions: tuple[str, ...] = Field(min_length=1)  # ids in knowledge/questions.yaml
    gives: Literal["plan", "finding"]
    actions: tuple[ActionKind, ...] = ()  # the actions it can choose
    requires: tuple[DataNeed, ...] = ()  # checked on the case before anything is computed
    simplifies: str = ""  # what it does more simply than its paper, and why (size)
    assumptions: tuple[str, ...] = ()  # A-... IDs
    equations: str = ""  # the automatic test showing that the code does what the paper's equations say
    api: str = ">=0.1,<0.2"  # supported PLUGIN_API_VERSION range

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        return check_id(v, "method id")

    @field_validator("version")
    @classmethod
    def _version(cls, v: str) -> str:
        return check_semver(v, "method version")

    @field_validator("api")
    @classmethod
    def _range(cls, v: str) -> str:
        return check_spec(v)


@dataclass(frozen=True)
class MethodPlugin:
    """What a ``resilink.methods`` entry point points to: a card, a parameter model and ``solve(case, params)``."""

    card: MethodCard
    params: type[BaseModel]
    solve: Callable[[Case, Any], Plan | Finding]

    def __post_init__(self) -> None:
        if not (isinstance(self.params, type) and issubclass(self.params, BaseModel)):
            raise TypeError(f"{self.card.id}: params must be a pydantic model class")
        if not callable(self.solve):
            raise TypeError(f"{self.card.id}: solve must be callable")

    @property
    def id(self) -> str:
        return self.card.id

    @property
    def version(self) -> str:
        return self.card.version
