"""Links that are known, from a file (``known_links@1.0.0``).

Rules infer who relies on whom where nobody says it. This model takes what somebody does say: the result of another
method or model, an operator's list, or a fact read in a document. Give it a file of links, and, if the file does not
cover everything, a rules file for the rest: a known link replaces what the rules would infer for that asset (for the
``rule`` it names, else for its mechanism), and leaves every other asset as it was.

The file is a table (CSV, Parquet) or YAML with a ``links`` list; one row is one link:

=============  =======================================================================================================
``dependent``  the asset that relies on the other: its rid, or the part after the first ``:`` when it is unique
``supporter``  the asset it relies on; ``none`` when it is known to rely on nobody
``mechanism``  power_supply (default), fuel, scada, backhaul or service
``p``          probability that the link is real (default 1)
``group``      rows of one asset with the same label are alternatives: at most one of them is real
``backup_h``   mean hours the dependent holds without it (default: that of the rule it answers, else 0)
``backup_cv``  spread of the backup (coefficient of variation; default 0: always the same)
``rule``       the rule it answers, e.g. R-GAS-01
``note``       free text
=============  =======================================================================================================

Plugin module: imports only ``resilink.plugin_api`` from the core (ADR-0008, import contract).
"""

from __future__ import annotations

import csv
import io
from collections.abc import Collection
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from resilink.dependencies.model import (
    BackupSpec,
    DependencyRules,
    DependencySet,
    Mechanism,
    infer_proximity_softmax,
)
from resilink.plugin_api import DependencyRealisation, NetworkView

MODEL_ID = "known_links"
MODEL_VERSION = "1.0.0"
NOBODY = "none"
_NUMBERS = ("p", "backup_h", "backup_cv")


class LinkSource(BaseModel):
    """Where a curated link is stated: a page of a corpus document, word for word (`resilink knowledge check`)."""

    model_config = ConfigDict(extra="forbid")
    doc_id: str
    page: int = Field(ge=1)
    quote: str = Field(min_length=10)


class KnownLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dependent: str = Field(min_length=1)
    supporter: str = Field(min_length=1)
    mechanism: Mechanism = "power_supply"
    p: float = Field(1.0, gt=0.0, le=1.0)
    group: str | None = None
    backup_h: float | None = Field(None, ge=0.0)
    backup_cv: float | None = Field(None, ge=0.0, le=5.0)
    rule: str | None = None
    note: str = ""
    source: LinkSource | None = None

    @field_validator("supporter")
    @classmethod
    def _nobody(cls, v: str) -> str:
        return NOBODY if v.strip().lower() == NOBODY else v

    @model_validator(mode="after")
    def _spread_of_something(self) -> KnownLink:
        if self.backup_cv is not None and self.backup_h is None:
            raise ValueError("backup_cv needs backup_h")
        return self


class KnownLinks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = ""
    title: str = ""
    description: str = ""
    tier: Literal["public", "internal", "restricted"] | None = None
    releases: list[str] = Field(default_factory=list)  # e.g. ["bdr-*"]; empty: any release
    links: list[KnownLink] = Field(min_length=1)

    def covers(self, release_id: str) -> bool:
        return not self.releases or any(fnmatchcase(release_id, g) for g in self.releases)


def _rows(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".parquet":
        return [{k: v for k, v in r.items() if not (v is None or v != v)} for r in pd.read_parquet(path).to_dict("records")]
    text = path.read_text(encoding="utf-8-sig")
    head = text.splitlines()[0] if text.strip() else ""
    sep = max(";,\t", key=head.count)  # spreadsheets in French save CSV files with semicolons
    rows = []
    for raw in csv.DictReader(io.StringIO(text), delimiter=sep):
        if None in raw:
            raise ValueError(f"{path.name}: line {len(rows) + 2} has more values than the header has columns")
        row = {str(k).strip(): v.strip() for k, v in raw.items() if v and v.strip()}
        if sep != ",":
            row |= {k: row[k].replace(",", ".") for k in _NUMBERS if k in row}  # decimal commas
        rows.append(row)
    return rows


def load_links(path: str | Path) -> KnownLinks:
    """Read a file of links; errors name the line."""
    path = Path(path)
    if path.suffix.lower() in (".yaml", ".yml"):
        return KnownLinks.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if path.suffix.lower() not in (".csv", ".parquet"):
        raise ValueError(f"{path.name}: a file of links is a .csv, .parquet or .yaml file")
    links = []
    for n, row in enumerate(_rows(path), start=2):
        try:
            links.append(KnownLink.model_validate(row))
        except ValidationError as exc:
            first = exc.errors()[0]
            raise ValueError(f"{path.name}, line {n}: {'.'.join(map(str, first['loc'])) or 'row'}: {first['msg']} "
                             f"(columns: {', '.join(c for c in KnownLink.model_fields if c != 'source')})") from None
    if not links:
        raise ValueError(f"{path.name}: no link in the file")
    return KnownLinks(links=links)


def _find_assets(net: NetworkView, names: Collection[str]) -> dict[str, int]:
    """Node index of each named asset: by rid, else by what follows the class in it ('anfr:0132701200-20810')."""
    found = {n: net.index[n] for n in names if n in net.index}
    rest = set(names) - set(found)
    if rest:
        seen: dict[str, int] = {}
        for rid, i in net.index.items():
            key = rid.split(":", 1)[-1]
            if key in rest:
                seen[key] = -1 if key in seen else i
        found |= {k: i for k, i in seen.items() if i >= 0}
        twice = sorted(k for k, i in seen.items() if i < 0)
        if twice:
            raise ValueError(f"several assets are called {twice[:3]}: write their full rid")
        missing = sorted(rest - set(seen))
        if missing:
            raise ValueError(f"{len(missing)} asset(s) of the file are not in this release, e.g. {', '.join(missing[:3])}")
    return found


class KnownLinkSet:
    """The links of a file placed on a network, with the rules' candidates for whatever the file does not say."""

    def __init__(self, net: NetworkView, release_id: str, known: KnownLinks, rules: DependencyRules | None = None,
                 known_systems: Collection[str] | None = None) -> None:
        self.net = net
        here = known.covers(release_id)
        if not here and rules is None:
            raise ValueError(f"these links are for {', '.join(known.releases)}, not {release_id}")
        links = known.links if here else []
        at = _find_assets(net, {a for x in links for a in (x.dependent, x.supporter) if a != NOBODY})
        rule_ids = {r.id: i for i, r in enumerate(rules.rules)} if rules else {}
        unknown = sorted({x.rule for x in links if x.rule and x.rule not in rule_ids})
        if unknown and rules is not None:
            raise ValueError(f"the links answer rules that the rules file does not have: {', '.join(unknown)}")

        self.inferred: DependencySet | None = None
        if rules is not None:
            found = infer_proximity_softmax(net, rules, known_systems)
            answered = set()  # (dependent, rule) pairs the file settles
            for x in links:
                which = [rule_ids[x.rule]] if x.rule else [i for i, r in enumerate(rules.rules) if r.mechanism == x.mechanism]
                answered |= {(at[x.dependent], i) for i in which}
            keep = np.array([pair not in answered for pair in zip(found.dependent.tolist(), found.rule_idx.tolist(),
                                                                  strict=True)], dtype=bool)
            self.inferred = found.only(keep) if len(found) else found

        real = [x for x in links if x.supporter != NOBODY]
        self._check_groups(real)
        labels = [(x.dependent, x.group) if x.group else (n,) for n, x in enumerate(real)]
        first = {label: n for n, label in reversed(list(enumerate(labels)))}
        order = sorted(range(len(real)), key=lambda n: (first[labels[n]], n))  # alternatives side by side
        self.links = [real[n] for n in order]
        self.group = np.array([first[labels[n]] for n in order], dtype=np.int64)
        self.dependent = np.array([at[x.dependent] for x in self.links], dtype=np.int64)
        self.supporter = np.array([at[x.supporter] for x in self.links], dtype=np.int64)
        self.p = np.array([x.p for x in self.links], dtype=float)
        self.backup = [self._backup_of(x, rules) for x in self.links]

    @staticmethod
    def _check_groups(links: list[KnownLink]) -> None:
        total: dict[tuple[str, str], float] = {}
        for x in links:
            if x.group:
                total[(x.dependent, x.group)] = total.get((x.dependent, x.group), 0.0) + x.p
        over = [k for k, v in total.items() if v > 1.0 + 1e-6]
        if over:
            raise ValueError(f"the alternatives of {over[0][0]} (group {over[0][1]}) add up to more than 1; "
                             "give each its share of the probability")

    def _backup_of(self, x: KnownLink, rules: DependencyRules | None) -> BackupSpec:
        if x.backup_h is not None:
            return BackupSpec(family="gamma", mean=x.backup_h, cv=x.backup_cv) if x.backup_cv and x.backup_h else \
                BackupSpec(value=x.backup_h)
        def qualified(i: int) -> str:
            return f"{self.net.layer_names[self.net.layer[i]]}.{self.net.cls[i]}"

        d, s = self.net.index.get(x.dependent), self.net.index.get(x.supporter)
        for r in rules.rules if rules else []:
            if r.id == x.rule or (x.rule is None and d is not None and s is not None and r.mechanism == x.mechanism
                                  and (r.dependent, r.supporter) == (qualified(d), qualified(s))):
                return r.backup_h
        return BackupSpec(value=0.0)

    def realise(self, rng: np.random.Generator, lambda_scale: float = 1.0, backup_scale: float = 1.0) -> DependencyRealisation:
        """One drawn structure: the rules' part first, then one draw per known link or group of alternatives."""
        rest = self.inferred.realise(rng, lambda_scale, backup_scale) if self.inferred is not None else DependencyRealisation.empty()
        if not self.links:
            return rest
        starts = np.flatnonzero(np.r_[True, self.group[1:] != self.group[:-1]])
        sizes = np.diff(np.r_[starts, len(self.links)])
        upto = np.cumsum(self.p)
        upto -= np.repeat(upto[starts] - self.p[starts], sizes)  # cumulative within its group
        u = np.repeat(rng.random(len(starts)), sizes)
        sel = np.flatnonzero((u < upto) & (u >= upto - self.p))
        hours = np.array([rng.gamma(1.0 / b.cv**2, b.mean * b.cv**2) if b.family == "gamma" and b.mean and b.cv
                          else (b.value or 0.0) for b in (self.backup[n] for n in sel)], dtype=float)
        return DependencyRealisation(np.r_[rest.dep_i, self.dependent[sel]], np.r_[rest.dep_j, self.supporter[sel]],
                                     np.r_[rest.backup_h, hours], np.r_[rest.rule_idx, np.full(len(sel), -1, dtype=np.int64)])

    def to_frame(self, lambda_scale: float = 1.0) -> pd.DataFrame:
        net, xy = self.net, self.net.xy
        known = pd.DataFrame({
            "dependent_rid": net.rid[self.dependent], "supporter_rid": net.rid[self.supporter],
            "distance_m": np.round(np.hypot(*(xy[self.dependent] - xy[self.supporter]).T), 1) if self.links else np.zeros(0),
            "p": np.round(self.p, 4),
            "group_mode": ["exclusive" if x.group else "independent" for x in self.links],
            "rule_id": [x.rule or "" for x in self.links], "mechanism": [x.mechanism for x in self.links],
            "dep_type": "physical", "basis": "known"})
        parts = [known] if self.links or self.inferred is None else []
        if self.inferred is not None:
            parts.insert(0, self.inferred.to_frame(net, lambda_scale).assign(basis="rule"))
        return pd.concat(parts, ignore_index=True).assign(model=f"{MODEL_ID}@{MODEL_VERSION}")
