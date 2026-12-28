"""Accepted evidence in git, and the priors fitted from it (blueprint §1.7 steps 3-4, roadmap DEP1).

Evidence is proposed with a verbatim quote (``evidence.propose``), accepted or rejected by a human in the Review queue
(invariant I2), then **exported to git**: one ledger file per quantity under ``knowledge/evidence/accepted/``. The
ledger, not the machine store, is what rules and assumptions cite, so a run is reproducible from the repository
alone (I3) and every change to it is a reviewed diff.

A dependency rule's backup distribution names the evidence it rests on (``backup_h.fit``: quantity, method and one
weight per evidence item, chosen by a human). :func:`fit_prior` turns that into numbers by method
``interval_mixture@1`` (assumption A-EVD-01):

* each item is a uniform distribution over what the document states: a point value is a point, a range is its
  range, "up to x" (only ``high``) is ``[0, x]``; a lower bound alone has no upper end and cannot enter a fit;
* the items are mixed with the weights, and the mixture's mean and standard deviation are matched by a gamma
  distribution (the family the dependency model samples), or a fixed value when the spread is zero.

The spread between sources is counted as variation between sites, together with the spread within each source.
:func:`check` recomputes every fit and verifies that rules, assumptions and the ledger agree.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from resilink.io.paths import load_yaml, repo_root

LEDGER_DIR = "knowledge/evidence/accepted"
RULES_FILE = "knowledge/dependency_rules.yaml"
LINKS_FILE = "knowledge/dependency_links.yaml"
FIT_METHOD = "interval_mixture@1"
FIT_DECIMALS = 3  # numbers written in the rules are rounded to this many decimals

# Units a document may state, converted to the unit of the quantity (knowledge/ontology.yaml)
_FACTORS: dict[tuple[str, str], float] = {
    ("h", "h"): 1.0, ("min", "h"): 1.0 / 60.0, ("d", "h"): 24.0,
    ("share", "share"): 1.0, ("%", "share"): 0.01,
    ("m", "m"): 1.0, ("cm", "m"): 0.01,
}


def convert(x: float, unit: str, to: str) -> float:
    """``x`` stated in ``unit``, in the quantity's unit ``to``."""
    try:
        return x * _FACTORS[(unit, to)]
    except KeyError:
        known = sorted(u for u, t in _FACTORS if t == to)
        raise ValueError(f"unit {unit!r} cannot be converted to {to!r}; use one of {known}") from None


def quantities() -> dict[str, dict[str, Any]]:
    return load_yaml("knowledge/ontology.yaml")["evidence_quantities"]


class LedgerEvidence(BaseModel):
    """One accepted piece of evidence, as the human accepted it."""

    model_config = ConfigDict(extra="forbid")
    evidence_id: str = Field(pattern=r"^ev-[0-9a-f]{10}$")
    value: float | None = None
    low: float | None = None
    high: float | None = None
    unit: str
    conditions: str = ""
    doc_id: str
    page: int = Field(ge=1)
    quote: str = Field(min_length=10)
    proposed_by: str = ""
    reviewer: str
    reviewed_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    note: str = ""

    @model_validator(mode="after")
    def _bounds(self) -> LedgerEvidence:
        if self.value is None and self.low is None and self.high is None:
            raise ValueError(f"{self.evidence_id}: give a value or a range")
        if self.low is not None and self.high is not None and self.low > self.high:
            raise ValueError(f"{self.evidence_id}: low is above high")
        return self

    def interval(self, to: str) -> tuple[float, float] | None:
        """The stated value as an interval in unit ``to``; None for a lower bound alone."""
        if self.value is not None:
            v = convert(self.value, self.unit, to)
            return v, v
        if self.high is None:
            return None
        lo = convert(self.low, self.unit, to) if self.low is not None else 0.0
        return lo, convert(self.high, self.unit, to)


class LedgerFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: str
    unit: str
    evidence: list[LedgerEvidence] = Field(default_factory=list)


def ledger_dir(root: Path | None = None) -> Path:
    return (root or repo_root()) / LEDGER_DIR


def load_ledger(root: Path | None = None) -> dict[str, LedgerFile]:
    """The accepted evidence in git, by quantity. Each file is ``<quantity>.yaml`` for a quantity of the ontology,
    in its unit; an evidence id appears once in the whole ledger."""
    vocab = quantities()
    out: dict[str, LedgerFile] = {}
    seen: dict[str, str] = {}
    for p in sorted(ledger_dir(root).glob("*.yaml")):
        f = LedgerFile.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")) or {})
        if p.stem != f.quantity:
            raise ValueError(f"{p.name}: holds quantity {f.quantity!r}; name it {f.quantity}.yaml")
        if f.quantity not in vocab:
            raise ValueError(f"{p.name}: {f.quantity!r} is not in the evidence vocabulary (knowledge/ontology.yaml)")
        if f.unit != vocab[f.quantity]["unit"]:
            raise ValueError(f"{p.name}: unit {f.unit!r}, the ontology says {vocab[f.quantity]['unit']!r}")
        for e in f.evidence:
            if e.evidence_id in seen:
                raise ValueError(f"{e.evidence_id} is in both {seen[e.evidence_id]} and {p.name}")
            seen[e.evidence_id] = p.name
            convert(1.0, e.unit, f.unit)  # the stated unit must be convertible
        out[f.quantity] = f
    return out


def write_ledger_file(f: LedgerFile, root: Path | None = None) -> Path:
    d = ledger_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{f.quantity}.yaml"
    head = (f"# Accepted evidence for {f.quantity} ({quantities()[f.quantity]['text']}, in {f.unit}).\n"
            "# Exported from the Review queue by `resilink knowledge export-evidence`; each item was accepted by the\n"
            "# reviewer named. Quotes are verbatim from the pinned document page (knowledge/corpus.yaml).\n")
    body = yaml.safe_dump(f.model_dump(mode="json", exclude_defaults=False), sort_keys=False, allow_unicode=True,
                          width=110)
    path.write_bytes((head + body).encode("utf-8"))
    return path


# ---------------------------------------------------------------------------------------------------- fitting
@dataclass(frozen=True)
class Component:
    evidence_id: str
    weight: float
    low: float
    high: float

    @property
    def mean(self) -> float:
        return (self.low + self.high) / 2.0

    @property
    def var(self) -> float:
        return (self.high - self.low) ** 2 / 12.0


@dataclass(frozen=True)
class PriorFit:
    quantity: str
    unit: str
    components: tuple[Component, ...]
    mean: float
    sd: float
    method: str = FIT_METHOD

    @property
    def cv(self) -> float:
        return self.sd / self.mean if self.mean > 0 else 0.0

    def spec(self) -> dict[str, Any]:
        """The backup distribution as written in a rule (rounded to FIT_DECIMALS)."""
        mean, cv = round(self.mean, FIT_DECIMALS), round(self.cv, FIT_DECIMALS)
        if cv == 0.0:
            return {"family": "fixed", "value": mean}
        return {"family": "gamma", "mean": mean, "cv": cv}


def fit_prior(quantity: str, weights: dict[str, float] | None = None,
              ledger: dict[str, LedgerFile] | None = None) -> PriorFit:
    """Fit a quantity's distribution from its accepted evidence (method interval_mixture@1, A-EVD-01). ``weights``
    names the items and their weights; all items of the quantity weigh 1 when it is omitted."""
    ledger = load_ledger() if ledger is None else ledger
    if quantity not in ledger or not ledger[quantity].evidence:
        raise ValueError(f"no accepted evidence for {quantity!r} in {LEDGER_DIR}/")
    f = ledger[quantity]
    by_id = {e.evidence_id: e for e in f.evidence}
    if weights is None:
        weights = {i: 1.0 for i in by_id}
    unknown = sorted(set(weights) - set(by_id))
    if unknown:
        raise ValueError(f"not accepted evidence for {quantity}: {unknown}")
    comps = []
    for eid, w in weights.items():
        if not (w > 0 and math.isfinite(w)):
            raise ValueError(f"weight of {eid} must be positive")
        iv = by_id[eid].interval(f.unit)
        if iv is None:
            raise ValueError(f"{eid} states only a lower bound; it cannot enter a fit")
        comps.append(Component(eid, float(w), *iv))
    total = sum(c.weight for c in comps)
    mean = sum(c.weight * c.mean for c in comps) / total
    second = sum(c.weight * (c.var + c.mean**2) for c in comps) / total
    return PriorFit(quantity, f.unit, tuple(comps), mean, math.sqrt(max(second - mean**2, 0.0)))


def fit_of(spec: dict[str, Any], ledger: dict[str, LedgerFile] | None = None) -> PriorFit:
    """The fit a rule's ``backup_h.fit`` block asks for (quantity, method, weights)."""
    if spec.get("method", FIT_METHOD) != FIT_METHOD:
        raise ValueError(f"unknown fit method {spec.get('method')!r}")
    return fit_prior(spec["quantity"], {str(k): float(v) for k, v in spec["weights"].items()}, ledger)


def share_at_least(spec: dict[str, Any], threshold: float) -> float:
    """Share of the population at or above ``threshold`` under a backup distribution as a rule writes it."""
    if spec.get("family") == "gamma":
        from scipy import stats

        shape = 1.0 / float(spec["cv"]) ** 2
        return float(stats.gamma.sf(threshold, shape, scale=float(spec["mean"]) / shape))
    return 1.0 if float(spec.get("value") or 0.0) >= threshold else 0.0


def cross_checks(quantity: str, spec: dict[str, Any], ledger: dict[str, LedgerFile]) -> list[dict[str, Any]]:
    """The prior ``spec`` of ``quantity`` against accepted evidence on shares of the population above a threshold
    (ontology quantities with ``share_of``), e.g. the share of sites whose backup lasts at least 1 h. Information for
    the reviewer, never a failure: such evidence may come from another territory."""
    out = []
    for q, meta in quantities().items():
        of = meta.get("share_of") or {}
        if of.get("quantity") != quantity:
            continue
        stated = []
        for e in ledger.get(q, LedgerFile(quantity=q, unit=meta["unit"])).evidence:
            vals = {k: None if getattr(e, k) is None else round(convert(getattr(e, k), e.unit, meta["unit"]), 4)
                    for k in ("value", "low", "high")}
            stated.append({"evidence_id": e.evidence_id, **vals, "doc_id": e.doc_id, "page": e.page,
                           "conditions": e.conditions})
        out.append({"quantity": q, "at_least": float(of["at_least"]), "unit": quantities()[quantity]["unit"],
                    "prior": round(share_at_least(spec, float(of["at_least"])), 4), "evidence": stated})
    return out


# ---------------------------------------------------------------------------------------------------- checks
@dataclass
class CheckReport:
    problems: list[str] = field(default_factory=list)
    fits: dict[str, dict[str, Any]] = field(default_factory=dict)  # rule id -> fitted spec
    cross: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # rule id -> cross_checks of its backup
    quotes_checked: int = 0
    quotes_skipped: list[str] = field(default_factory=list)  # documents not ingested on this machine

    @property
    def ok(self) -> bool:
        return not self.problems


_EVIDENCE_ID = re.compile(r"\bev-[0-9a-f]{10}\b")


def check(rules: dict[str, Any] | None = None, ledger: dict[str, LedgerFile] | None = None,
          store: Any = None, assumptions: list[dict[str, Any]] | None = None,
          links: dict[str, Any] | None = None) -> CheckReport:
    """Rules, assumptions and the evidence ledger agree: cited evidence exists, evidence-backed rules cite some, each
    rule's fitted backup equals what its evidence and weights give, and (with a knowledge ``store`` holding the
    corpus) every quote is on its page, those of the curated links (knowledge/dependency_links.yaml) too.
    ``rules`` is the parsed rules file (knowledge/dependency_rules.yaml); its
    schema is the dependency model's, checked when the model loads it; ``assumptions`` the parsed register's list
    (knowledge/assumptions.yaml when omitted)."""
    rep = CheckReport()
    ledger = load_ledger() if ledger is None else ledger
    rules = load_yaml(RULES_FILE) if rules is None else rules
    where = {e.evidence_id: q for q, f in ledger.items() for e in f.evidence}
    for r in rules["rules"]:
        cited = list(r.get("evidence_ids", []))
        status = r.get("status", "placeholder")
        for eid in cited:
            if eid not in where:
                rep.problems.append(f"{r['id']} cites {eid}, which is not in {LEDGER_DIR}/")
        if status == "evidence_backed" and not cited:
            rep.problems.append(f"{r['id']} is evidence_backed but cites no evidence")
        backup = dict(r.get("backup_h") or {})
        fit = backup.pop("fit", None)
        if fit is None:
            continue
        if status != "evidence_backed":
            rep.problems.append(f"{r['id']} has a fitted backup but is still {status}")
        outside = sorted(set(fit.get("weights", {})) - set(cited))
        if outside:
            rep.problems.append(f"{r['id']} fits its backup with evidence it does not cite: {outside}")
        try:
            spec = fit_of(fit, ledger).spec()
        except (ValueError, KeyError) as exc:
            rep.problems.append(f"{r['id']}: {exc}")
            continue
        rep.fits[r["id"]] = spec
        rep.cross[r["id"]] = cross_checks(fit["quantity"], spec, ledger)
        if backup != spec:
            rep.problems.append(f"{r['id']}: backup_h says {backup}, its evidence and weights give {spec}")
    if assumptions is None:
        assumptions = load_yaml("knowledge/assumptions.yaml")["assumptions"]
    for a in assumptions:
        for eid in a.get("evidence_ids", []):
            if eid not in where:
                rep.problems.append(f"assumption {a['id']} cites {eid}, which is not in {LEDGER_DIR}/")
    if store is not None:
        from resilink.knowledge.corpus import quote_found

        for q, f in ledger.items():
            for e in f.evidence:
                pg = store.page(e.doc_id, e.page)
                if pg is None:
                    rep.quotes_skipped.append(e.doc_id)
                elif quote_found(e.quote, pg["text"]):
                    rep.quotes_checked += 1
                else:
                    rep.problems.append(f"{e.evidence_id} ({q}): the quote is not on page {e.page} of {e.doc_id}")
        for x in (links or load_yaml(LINKS_FILE))["links"]:
            src = x.get("source") or {}
            if not src:
                rep.problems.append(f"{LINKS_FILE}: the link of {x['dependent']} names no document")
            elif (pg := store.page(src["doc_id"], src["page"])) is None:
                rep.quotes_skipped.append(src["doc_id"])
            elif quote_found(src["quote"], pg["text"]):
                rep.quotes_checked += 1
            else:
                rep.problems.append(f"{LINKS_FILE}: the quote on {x['dependent']} is not on page {src['page']} of {src['doc_id']}")
        rep.quotes_skipped = sorted(set(rep.quotes_skipped))
    return rep


# ---------------------------------------------------------------------------------------------------- export
@dataclass
class ExportReport:
    added: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)  # in the ledger with other values: a human resolves them
    rejected_in_store: list[str] = field(default_factory=list)  # in the ledger but rejected in this store
    files: list[str] = field(default_factory=list)


def num(x: Any) -> float | None:
    return None if x is None else float(x)


_SAME = ("value", "low", "high", "unit", "doc_id", "page", "quote")


def export_accepted(store: Any, root: Path | None = None) -> ExportReport:
    """Add the evidence accepted in the Review queue of ``store`` to the ledger in git (knowledge/evidence/accepted/).
    Nothing is removed: evidence leaves the ledger only through a reviewed change. Returns what changed."""
    import json

    import pandas as pd

    rep = ExportReport()
    ledger = load_ledger(root)
    vocab = quantities()
    have = {e.evidence_id: e for f in ledger.values() for e in f.evidence}
    notes = {}
    props = store.list_proposals("approved")
    for row in props[props["kind"] == "evidence"].itertuples():
        notes[json.loads(row.payload_json)["evidence_id"]] = (row.created_by, row.decision_note or "")
    rejected = store.evidence(status="rejected")
    rep.rejected_in_store = sorted(set(rejected["evidence_id"]) & set(have))
    changed: set[str] = set()
    for row in store.evidence(status="accepted").itertuples():
        rec = {k: (None if pd.isna(v) else v) for k, v in row._asdict().items()}
        by, note = notes.get(rec["evidence_id"], ("", ""))
        e = LedgerEvidence(evidence_id=rec["evidence_id"], value=num(rec["value"]), low=num(rec["low"]),
                           high=num(rec["high"]), unit=rec["unit"], conditions=rec["conditions"] or "",
                           doc_id=rec["doc_id"], page=int(rec["page"]), quote=rec["quote"], proposed_by=by,
                           reviewer=rec["reviewer"] or "", note=note,
                           reviewed_on=pd.Timestamp(rec["reviewed_at"]).strftime("%Y-%m-%d"))
        old = have.get(e.evidence_id)
        if old is not None:
            same = all(getattr(old, k) == getattr(e, k) for k in _SAME)
            (rep.already if same else rep.conflicts).append(e.evidence_id)
            continue
        q = rec["quantity"]
        if q not in vocab:
            rep.conflicts.append(f"{e.evidence_id}: quantity {q!r} is not in the ontology")
            continue
        f = ledger.setdefault(q, LedgerFile(quantity=q, unit=vocab[q]["unit"]))
        f.evidence.append(e)
        rep.added.append(e.evidence_id)
        changed.add(q)
    for q in sorted(changed):
        ledger[q].evidence.sort(key=lambda x: (x.doc_id, x.page, x.evidence_id))
        rep.files.append(write_ledger_file(ledger[q], root).relative_to(root or repo_root()).as_posix())
    return rep
