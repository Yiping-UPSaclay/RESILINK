"""New studies and methods, filled in as a form (ADR-0015): what there is to choose, whether a draft holds, and keeping it.

A new study starts from the simulation of an existing one (its models, links and settings), so nobody writes them by hand;
it chooses the disasters, the actions, the limit and the methods. A new method is described: its paper, what it gives, the
data it needs. It holds no code: its answers come by file until its package is installed (ADR-0008). Both are kept on this
computer, in ``data/studies/<id>/`` and ``data/methods/<id>.yaml``, in the same form as the lab's own files, so sharing one
is copying its file into a pull request.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from resilink.domain.vocab import Tier
from resilink.engine.compose import CompositionError
from resilink.experiments.runner import estimate, get_release
from resilink.hazards.listing import HAZARDS, offered, simulated, two_climates
from resilink.hazards.naming import scenario_title
from resilink.io.hashing import stable_hash
from resilink.io.paths import load_yaml
from resilink.io.release import list_releases
from resilink.io.results import ResultsStore
from resilink.plugin_api import DataNeed
from resilink.studies.case import in_words, missing_on
from resilink.studies.model import Study, keep_text, read_definition, simulation_config, studies_root
from resilink.studies.registers import (
    NOTHING,
    Method,
    OwnMethod,
    Paper,
    PaperPart,
    Question,
    check_method,
    methods_root,
    registers,
)
from resilink.studies.service import base_is_there, check_study, get_study, list_studies, study_tier

_DOI = re.compile(r"^10\.\d{4,9}/\S+$")
_OTHER = "other"  # the table of a need the lab has no name for yet


class _Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class StudyDraft(_Draft):
    """A study as the form gives it."""

    question_id: str
    start_from: str = Field(description="The study whose simulation it takes: territory, models, links, number of worlds")
    scenarios: list[str] = Field(default_factory=list, description="The disasters; empty: those of start_from")
    actions: list[str] = Field(default_factory=list, description="What a plan may do; empty: all that the question allows")
    max_actions: int | None = Field(None, ge=1, le=100_000, description="How many actions a plan may have, at most")
    methods: list[str] = Field(default_factory=list, description="Installed methods whose answers the lab computes")
    title: str = Field("", max_length=140, description="Empty: named after its question and its disasters")
    about: str = Field("", max_length=1000)


class PaperDraft(_Draft):
    title: str = Field(min_length=5, max_length=400)
    authors: list[str] = Field(min_length=1, max_length=60, description="First name and last name of each")
    year: int = Field(ge=1900, le=2100)
    journal: str = Field("", max_length=200)
    doi: str = Field("", max_length=200)

    @field_validator("authors")
    @classmethod
    def _named(cls, v: list[str]) -> list[str]:
        named = [a.strip() for a in v if a.strip()]
        if not named:
            raise ValueError("name at least one author")
        return named

    @field_validator("doi")
    @classmethod
    def _is_a_doi(cls, v: str) -> str:
        v = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", v, flags=re.I)
        if v and not _DOI.match(v):
            raise ValueError("a DOI looks like 10.1016/j.ress.2021.108091")
        return v


class MethodDraft(_Draft):
    """A method as the form gives it."""

    title: str = Field(min_length=3, max_length=140)
    questions: list[str] = Field(min_length=1, description="The questions it answers")
    gives: Literal["finding", "plan"]
    summary: str = Field(min_length=10, max_length=1500, description="What it does, in one or two sentences")
    paper_id: str | None = Field(None, description="A paper the lab has")
    paper: PaperDraft | None = Field(None, description="Or a paper the lab does not have yet")
    needs: list[str] = Field(default_factory=list, description="Data it needs, by the ids of methods.choices")
    other_needs: list[str] = Field(default_factory=list, max_length=20, description="Other data it needs, in words")
    simplifies: str = Field("", max_length=1000, description="What it leaves out")

    @model_validator(mode="after")
    def _one_paper(self) -> MethodDraft:
        if self.paper_id and self.paper:
            raise ValueError("give a paper of the lab or a new one, not both")
        return self


# ------------------------------------------------------------------------------------------------ what there is to choose
def cannot_ask(q: Question) -> str:
    """Why no study can ask a question yet; empty when one can."""
    if "finding" in q.gives or q.actions:
        return ""
    return "The lab cannot judge this kind of plan yet: its actions come with the first method that needs them."


def _raw(study: Study) -> dict[str, Any]:
    assert study.definition is not None
    sim = study.definition.simulation
    return dict(load_yaml(sim)) if isinstance(sim, str) else dict(sim)


@lru_cache(maxsize=64)
def _disasters(release: str, content: str, root: str, model: str, key: str) -> tuple[pd.DataFrame | None, tuple[str, ...]]:
    """What a hazard model could simulate on a release, and what it does with its parameters as they are."""
    params = yaml.safe_load(key)
    table = get_release(release, Path(root) if root else None).read("hazard_scenarios")
    rows = offered(model, params, table)
    if rows is not None:
        rows = rows.assign(title=[scenario_title(r) for r in rows.to_dict("records")])
        if "fire_start" in rows and rows["fire_start"].notna().all():  # past events: the latest first
            rows = rows.sort_values("fire_start", ascending=False)
    return rows, tuple(simulated(model, params, table) or params.get("scenarios") or ())


def disasters(study: Study) -> tuple[pd.DataFrame | None, tuple[str, ...]]:
    h = study.config.components.hazard
    return _disasters(study.release_id, get_release(study.release_id, study.root).manifest.content_hash(),
                      str(study.root) if study.root else "", h.model, yaml.safe_dump(h.params, sort_keys=True))


def starts(data: Path | None, clearance: Tier) -> list[Study]:
    """The simulations a new study can start from: one study for each territory and set of models, the lab's first. Only
    territories whose data are on this computer."""
    out, seen, here = [], set(), {m.release_id for m in list_releases(data)}
    for s in list_studies(data):
        if s.definition is None or s.release_id not in here or study_tier(s) > clearance:
            continue
        c = s.config.model_dump(mode="json")
        c["components"]["hazard"]["params"].pop("scenarios", None)
        key = stable_hash([c["release"], c["components"], c["orchestrator"]])
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


def described_start(s: Study) -> dict[str, Any]:
    """A simulation to start from, as a form shows it."""
    rows, chosen = disasters(s)
    territory = get_release(s.release_id, s.root).manifest.territory
    model = s.config.components.hazard.model
    return {
        "study_id": s.id, "title": s.title, "release": s.release_id, "territory": str(territory.get("name") or territory.get("id")),
        "hazard": HAZARDS.get(model, model), "chosen": list(chosen),
        "scenarios": [] if rows is None else [{"scenario_id": r["scenario_id"], "title": r["title"]} for r in rows.to_dict("records")]}


def methods_for(q: Question, release: str, data: Path | None) -> list[dict[str, Any]]:
    """The methods that answer a question, and whether the lab can compute their answer on a release (``can``), or why not."""
    out = []
    for m in registers(data).methods.values():
        if q.id not in m.questions or m.id == NOTHING:
            continue
        lacking = missing_on(release, m.needs, data) if m.way == "installed" else []
        why = {"simulation": "It is what the study simulates.", "by file": "Its answer comes as a file, once the study exists.",
               "planned": "Not in the lab yet. An answer made with it can already come as a file."}.get(m.way, "")
        if lacking:
            why = f"This territory lacks: {'; '.join(in_words(n) for n in lacking)}."
        out.append({"method_id": m.id, "title": m.title, "way": m.way, "can": m.way == "installed" and not lacking, "why": why})
    return sorted(out, key=lambda m: not m["can"])  # what the lab can compute first


def known_needs(data: Path | None) -> dict[str, DataNeed]:
    """The data that the methods known so far ask for, each once."""
    out: dict[str, DataNeed] = {}
    for m in registers(data).methods.values():
        for n in m.needs:
            if n.table != _OTHER:
                out.setdefault(".".join([n.table, *sorted(n.columns)]), n)
    return dict(sorted(out.items(), key=lambda x: x[1].what))


# ------------------------------------------------------------------------------------------------ a new study
def slug(title: str, taken: set[str], what: str) -> str:
    """An id made from a title: letters, digits and '_', unlike any other."""
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")[:48].strip("_")
    usable = words and words[0].isalpha() and not re.fullmatch(r"con|prn|aux|nul|com\d|lpt\d", words)  # Windows' own names
    base = words if usable else f"{what}_{words}".strip("_")
    n, out = 1, base
    while out in taken:
        n += 1
        out = f"{base}_{n}"
    return out


def _named(q: Question, rows: pd.DataFrame | None, chosen: list[str], territory: str) -> str:
    """A title for a study that was given none."""
    titles = [] if rows is None else [t for s, t in zip(rows["scenario_id"], rows["title"], strict=True) if s in set(chosen)]
    kinds = list(dict.fromkeys(re.split(r"[,(]", t)[0].strip() for t in titles))
    what = titles[0] if len(titles) == 1 else " and ".join(kinds).lower().capitalize() if 0 < len(kinds) <= 2 else ""
    if rows is not None and len(titles) > 1 and set(rows["hazard"]) == {"wildfire"}:
        what = f"{len(titles)} past fires"
    return f"{q.text} {', '.join(x for x in (what, territory) if x)}".strip()


def study_text(draft: StudyDraft, data: Path | None, clearance: Tier) -> tuple[str, dict[str, Any]]:
    """The file of a new study, and what it holds. Raises with a sentence for the person who fills in the form."""
    q = registers(data).question(draft.question_id)
    if why := cannot_ask(q):
        raise ValueError(why)
    start = get_study(draft.start_from, data)
    if start.definition is None or study_tier(start) > clearance:
        raise ValueError(f"no study {draft.start_from!r} to start from")
    rows, usual = disasters(start)
    chosen = list(usual)
    if draft.scenarios:
        if rows is None:
            raise ValueError("the disasters of this simulation cannot be chosen here")
        chosen = [s for s in rows["scenario_id"] if s in set(draft.scenarios)]
        if unknown := sorted(set(draft.scenarios) - set(chosen)):
            raise ValueError(f"not among the disasters of {start.release_id}: {', '.join(unknown[:3])}")
        if two_climates(rows[rows["scenario_id"].isin(chosen)]):
            raise ValueError("Choose floods of today's climate or of the future one, not both: an average year would count "
                             "the same river twice.")
    raw = _raw(start)
    title = draft.title or _named(q, rows, chosen, str(get_release(start.release_id, data).manifest.territory.get("name", "")))
    folder = studies_root(data)
    taken = {s.id for s in list_studies(data)} | {p.name for p in folder.glob("*")}
    ident = slug(title, taken, "study")
    if set(chosen) != set(usual):  # another simulation: its own name, and only its own disasters
        hazard = start.config.components.hazard.model_dump(mode="json", exclude_none=True)
        raw["experiment"] = ident
        raw["components"] = {**raw.get("components", {}), "hazard": hazard | {"params": hazard["params"] | {"scenarios": chosen}}}
        design = dict(raw.get("design", {}))
        if special := {k: v for k, v in design.pop("inner_by_scenario", {}).items() if k in chosen}:
            design["inner_by_scenario"] = special
        raw["design"] = design
    held: dict[str, Any] = {"id": ident, "title": title, "question": q.id}
    if draft.about:
        held["about"] = draft.about
    held["simulation"] = raw
    if q.actions:
        held["actions"] = [a for a in q.actions if not draft.actions or a in draft.actions]
        if unknown := sorted(set(draft.actions) - set(q.actions)):
            raise ValueError(f"this question does not allow {', '.join(unknown)}")
        held["limits"] = {} if draft.max_actions is None else {"max_actions": draft.max_actions}
        if draft.max_actions is None:
            raise ValueError("Say how many actions a plan may have, at most.")
    methods = registers(data).methods
    for m in draft.methods:
        if m not in methods or methods[m].way != "installed":
            raise ValueError(f"{methods[m].title if m in methods else m}: the lab cannot compute it. Its answer comes as a file.")
    if draft.methods:
        held["answers"] = [{"method": m} for m in dict.fromkeys(draft.methods)]
    try:
        simulation_config(read_definition(held, data))
    except ValidationError as exc:
        raise ValueError(exc.errors()[0]["msg"].removeprefix("Value error, ")) from None
    head = (f"# Added in the workspace on {datetime.now(UTC):%Y-%m-%d}, with the simulation of the study {start.id}.\n"
            "# To share it, copy this file to configs/studies/ in a pull request.\n")
    return head + yaml.safe_dump(held, sort_keys=False, allow_unicode=True, width=120), held


def preview_study(draft: StudyDraft, data: Path | None, clearance: Tier) -> dict[str, Any]:
    """Whether a draft holds, the name it would get, and what computing it would take. Keeps nothing."""
    try:
        _, held = study_text(draft, data, clearance)
        d = read_definition(held, data)
        cfg = simulation_config(d)
        s = Study(id=d.id, title=d.title, question=d.question, release_id=cfg.release, origin="this computer", definition=d, root=data)
        check_study(s)
    except (ValueError, FileNotFoundError, CompositionError) as exc:
        return {"problem": str(exc), "title": draft.title, "worlds": 0, "seconds": 0.0, "answers": 0}
    one = estimate(cfg, ResultsStore(data), data)
    times = len(d.answers) + (not base_is_there(s))
    return {"problem": "", "title": d.title, "worlds": times * one["cascade_simulations"],
            "seconds": round(times * one["estimated_seconds"], 1), "answers": max(1, len(d.answers) + bool(registers(data).question(d.question).actions))}


def create_study(draft: StudyDraft, data: Path | None, clearance: Tier) -> Study:
    text, _ = study_text(draft, data, clearance)
    return keep_text(text, data)


# ------------------------------------------------------------------------------------------------ a new method
def _same_doi(doi: str, papers: dict[str, Paper]) -> str | None:
    return next((p.id for p in papers.values() if doi and p.doi.lower() == doi.lower()), None)


def create_method(draft: MethodDraft, data: Path | None) -> Method:
    """Keep a method on this computer, with its paper when the lab does not have it."""
    reg = registers(data)
    folder = methods_root(data)
    ident = slug(draft.title, {*reg.methods, *(p.stem for p in folder.glob("*.yaml"))}, "method")
    now = datetime.now(UTC)
    known, needs = known_needs(data), []
    for n in draft.needs:
        if n not in known:
            raise ValueError(f"no data called {n!r} among those the lab knows")
        needs.append(known[n])
    needs += [DataNeed(what=w.strip(), table=_OTHER) for w in draft.other_needs if w.strip()]
    paper, paper_id = None, draft.paper_id or (_same_doi(draft.paper.doi, reg.papers) if draft.paper else None)
    if draft.paper and paper_id is None:
        p = draft.paper
        paper_id = slug(f"{p.authors[0].split()[-1]} {p.year}", set(reg.papers), "paper")
        paper = Paper(id=paper_id, title=p.title, authors=p.authors, year=p.year, journal=p.journal, doi=p.doi, read="not read",
                      summary="", parts=[PaperPart(brings=draft.title, becomes="method", status="in the lab", method=ident)])
    questions = [reg.question(q) for q in dict.fromkeys(draft.questions)]
    actions = sorted({a for q in questions for a in q.actions}) if draft.gives == "plan" else []
    m = Method(id=ident, title=draft.title, way="by file", maturity="experimental", questions=[q.id for q in questions],
               gives=draft.gives, summary=draft.summary, paper=paper_id, actions=actions, needs=needs,
               simplifies=draft.simplifies, created_at=now.isoformat(timespec="seconds"))
    check_method(m, reg.questions, {**reg.papers, **({paper.id: paper} if paper else {})})
    held = OwnMethod(method=m, paper=paper)
    folder.mkdir(parents=True, exist_ok=True)
    head = (f"# Added in the workspace on {now:%Y-%m-%d}. To share it, copy `method` into knowledge/methods.yaml"
            f"{' and `paper` into knowledge/papers.yaml' if paper else ''} in a pull request.\n")
    with (folder / f"{ident}.yaml").open("x", encoding="utf-8", newline="\n") as f:
        f.write(head + yaml.safe_dump(held.model_dump(mode="json", exclude_defaults=True), sort_keys=False, allow_unicode=True, width=120))
    return registers(data).method(ident)


__all__ = ["MethodDraft", "PaperDraft", "StudyDraft", "cannot_ask", "create_method", "create_study",
           "described_start", "known_needs", "methods_for", "preview_study", "starts"]
