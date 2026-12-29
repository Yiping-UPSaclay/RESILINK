"""Studies at work (ADR-0014): compute their answers, take in those made elsewhere, compare them, compute them again.

Every plan is simulated on the same disasters (:mod:`resilink.engine.plans`), next to *do nothing*. An answer is kept in
``data/studies/<study>/<answer>.json`` with its plan or its finding, and names the run that evaluated it. Computing a
study again re-evaluates the kept plans; no method runs (invariant I3).
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from resilink.domain.config import ExperimentConfig
from resilink.domain.vocab import SYNTHETIC_TERRITORIES, Tier
from resilink.engine.compose import CompositionError, compose
from resilink.experiments import places
from resilink.experiments.runner import (
    RunResult,
    compute_run_id,
    estimate,
    get_release,
    reproduce_run,
    run_experiment,
)
from resilink.io.hashing import canonical_json, stable_hash
from resilink.io.paths import resolve
from resilink.io.results import ResultsStore, run_tier
from resilink.plugin_api import Case, Finding, Plan
from resilink.registry import get_registry
from resilink.studies.case import BuiltCase, MissingData, build_case, in_words, missing_on
from resilink.studies.model import AnswerSpec, Study, defined_studies, studies_root, with_settings
from resilink.studies.registers import BY_HAND, NOTHING, SIMULATION, Method, registers

ALL = places.ALL  # all systems together


class Refused(ValueError):
    """An answer the lab does not take, with the reason."""


@dataclass(frozen=True)
class Answer:
    id: str
    study_id: str
    method: str
    title: str
    kind: str  # "simulation" (what the lab simulates by itself), "plan" or "finding"
    way: str  # "computed" or "by file"
    run_id: str | None = None
    release_id: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    version: str = ""
    actions: int | None = None
    by_action: dict[str, int] = field(default_factory=dict)
    cost: float | None = None
    objective: dict[str, Any] | None = None
    notes: tuple[str, ...] = ()
    created_at: str | None = None
    created_by: str = ""
    solve_s: float | None = None
    case_id: str = ""
    current: bool = True  # False: its run was computed with inputs that have changed since

    @property
    def tier(self) -> Tier:
        """Totals and effects by commune are internal on a real territory; the plan itself needs more."""
        return totals_tier(self.release_id)


def is_synthetic(release_id: str) -> bool:
    return release_id.split("-", 1)[0] in SYNTHETIC_TERRITORIES


def totals_tier(release_id: str) -> Tier:
    return Tier.PUBLIC if is_synthetic(release_id) else Tier.INTERNAL


def content_tier(release_id: str, kind: str) -> Tier:
    """What it takes to read a plan, or a finding by asset: they name the assets whose failure hurts."""
    if is_synthetic(release_id):
        return Tier.PUBLIC
    return Tier.INTERNAL if kind in ("communes", "curve") else Tier.RESTRICTED


# ------------------------------------------------------------------------------------------------ runs of a study
def _inputs(experiment: str, release: str, design: dict[str, Any], models: dict[str, Any]) -> str:
    """What a run computes, whatever version of the code computed it."""
    chosen = {k: {x: m.get(x) for x in ("model", "params", "files")} if isinstance(m, dict) else str(m)  # the oldest runs
              for k, m in models.items()}
    return stable_hash({"experiment": experiment, "release": release, "models": chosen,
                        "design": {k: v for k, v in design.items() if k != "workers"}}, n=32)


@lru_cache(maxsize=1024)
def _about_run(path: str, mtime: float) -> dict[str, Any]:
    m = json.loads(Path(path).read_text(encoding="utf-8"))
    cfg = m["config"]
    return {"run_id": m["run_id"], "experiment": cfg["experiment"], "release": m["release_id"],
            "created": str(m.get("finished_at") or ""), "plan": bool(m.get("plan")), "tier": run_tier(m),
            "hazards": len(m.get("timings_by_scenario", {})),
            "inputs": _inputs(cfg["experiment"], m["release_id"], cfg.get("design", {}), m.get("models", {}))}


def stored_runs(data: Path | None) -> list[dict[str, Any]]:
    """The runs on this computer, newest first."""
    found = [_about_run(str(p), p.stat().st_mtime) for p in ResultsStore(data).root.glob("run-*/manifest.json")]
    return sorted(found, key=lambda r: r["created"], reverse=True)


def _run_of(cfg: ExperimentConfig, data: Path | None, any_inputs: bool) -> tuple[str | None, bool]:
    """The newest run of a simulation, and whether its inputs are the ones of today. ``any_inputs``: an older run of the
    same experiment will do, when there is none with today's."""
    runs = [r for r in stored_runs(data) if not r["plan"] and r["release"] == cfg.release
            and r["experiment"] == cfg.experiment]
    try:
        now = _inputs(cfg.experiment, cfg.release, cfg.design.model_dump(mode="json"), compose(cfg).identity())
    except CompositionError:
        now = ""
    same = next((r["run_id"] for r in runs if r["inputs"] == now), None)
    if same:
        return same, True
    return (runs[0]["run_id"], False) if runs and any_inputs else (None, True)


def _spec_id(spec: AnswerSpec) -> str:
    return spec.method if not spec.settings else f"{spec.method}-{stable_hash(spec.settings, n=8)}"


# ------------------------------------------------------------------------------------------------ the list of studies
@dataclass(frozen=True)
class _Known:
    studies: tuple[Study, ...]
    answers: dict[str, tuple[Answer, ...]]


def _state(data: Path | None) -> tuple[Any, ...]:
    """Everything the studies and their answers are read from: when none of it changed, what was read still holds."""
    files = [*resolve("configs").rglob("*.yaml"), *resolve("knowledge").glob("*.yaml"), *studies_root(data).glob("*/*"),
             *ResultsStore(data).root.glob("run-*/manifest.json")]
    return id(registers(data)), tuple((str(p), p.stat().st_mtime_ns) for p in files)


@lru_cache(maxsize=4)
def _known(data: Path | None, state: tuple[Any, ...]) -> _Known:
    studies = _list(data)
    return _Known(tuple(studies), {s.id: tuple(_answers(s)) for s in studies})


def list_studies(data: Path | None = None) -> list[Study]:
    """Every study: those written down, then the runs that none of them asked for, one study per experiment."""
    return list(_known(data, _state(data)).studies)


def _list(data: Path | None) -> list[Study]:
    defined = defined_studies(data)
    asked: set[str] = set()
    for s in defined:
        if s.definition is not None:
            asked |= {a.run_id for a in _answers(s) if a.run_id}
            asked |= {r["run_id"] for r in stored_runs(data) if (r["experiment"], r["release"]) ==
                      (s.config.experiment, s.release_id) and r["plan"]}
    alone: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in stored_runs(data):
        if r["run_id"] not in asked and not r["plan"]:
            alone.setdefault((r["experiment"], r["release"]), []).append(r)
    names = {s.config.experiment for s in defined if s.definition is not None}
    for (experiment, release), runs in alone.items():
        title = f"{'Earlier runs' if experiment in names else 'Runs'} of {experiment}"
        defined.append(Study(
            id=f"runs-{experiment}-{release}", title=title, origin="runs",
            question="who_loses_service", release_id=release, runs=tuple(r["run_id"] for r in runs), root=data,
            about="Runs that no study asked for. Write a study in configs/studies to give them a question and a title."))
    return defined


def get_study(study_id: str, data: Path | None = None) -> Study:
    for s in list_studies(data):
        if s.id == study_id:
            return s
    raise ValueError(f"no study {study_id!r}")


def study_tier(s: Study) -> Tier:
    if s.origin == "runs":
        tiers = [r["tier"] for r in stored_runs(s.root) if r["run_id"] in s.runs]
        return Tier.RESTRICTED if Tier.RESTRICTED in tiers else Tier.PUBLIC
    return s.tier


# ------------------------------------------------------------------------------------------------ answers
def _kept(study: Study) -> list[dict[str, Any]]:
    folder = studies_root(study.root) / study.id
    found = [json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("*.json")]
    return sorted(found, key=lambda a: a["created_at"])


def _answer(study: Study, kept: dict[str, Any]) -> Answer:
    plan = kept.get("plan") or {}
    return Answer(id=kept["answer_id"], study_id=study.id, method=kept["method"], title=kept["title"],
                  kind="plan" if "plan" in kept else "finding", way=kept["way"], run_id=kept.get("run_id"),
                  release_id=study.release_id, settings=kept.get("settings") or {}, version=kept.get("version", ""),
                  actions=len(plan["actions"]) if plan else None,
                  by_action=dict(Counter(a["action"] for a in plan["actions"])) if plan else {},
                  cost=kept.get("cost"), objective=plan.get("objective") if plan else None,
                  notes=tuple(kept.get("notes", [])), created_at=kept["created_at"], created_by=kept.get("created_by", ""),
                  solve_s=kept.get("solve_s"), case_id=kept.get("case_id", ""))


def answers_of(study: Study) -> list[Answer]:
    """The answers of a study: what the lab simulates first (*do nothing* for a plan), then the others, oldest first.
    One that was asked for but not computed yet has no run."""
    return list(_known(study.root, _state(study.root)).answers.get(study.id, ()))


def _answers(study: Study) -> list[Answer]:
    if study.origin == "runs":
        runs = {r["run_id"]: r for r in stored_runs(study.root)}
        return [Answer(id=r, study_id=study.id, method=SIMULATION, title=f"Run of {runs[r]['created'][:10]}",
                       kind="simulation", way="computed", run_id=r, release_id=study.release_id,
                       created_at=runs[r]["created"]) for r in study.runs]
    if study.definition is None:
        return []
    d, reg = study.definition, registers(study.root)
    kept = [_answer(study, k) for k in _kept(study)]
    created = {r["run_id"]: r["created"] for r in stored_runs(study.root)}
    out: list[Answer] = []

    def simulated(ident: str, method: str, title: str, cfg: ExperimentConfig, settings: dict[str, Any]) -> None:
        run, today = _run_of(cfg, study.root, any_inputs=not settings)
        note = () if today or not run else ("Computed with earlier inputs: compute the study again to bring it up to date.",)
        out.append(Answer(id=ident, study_id=study.id, method=method, title=title, kind="simulation", way="computed",
                          run_id=run, release_id=study.release_id, settings=settings, notes=note, current=not note,
                          version=reg.method(method).version, created_at=created.get(run or "")))

    plans = "plan" in reg.question(d.question).gives
    if plans:
        simulated(NOTHING, NOTHING, reg.method(NOTHING).title, study.config, {})
    waiting = []
    for spec in d.answers or ([] if plans else [AnswerSpec()]):
        if spec.method == SIMULATION:
            title = spec.title or reg.method(SIMULATION).title
            simulated(_spec_id(spec), SIMULATION, title, with_settings(study.config, spec.settings), spec.settings)
        elif not any(a.method == spec.method and a.settings == spec.settings and a.way == "computed" for a in kept):
            waiting.append(Answer(id=_spec_id(spec), study_id=study.id, method=spec.method, kind="plan", way="computed",
                                  title=spec.title or reg.method(spec.method).title, release_id=study.release_id,
                                  settings=spec.settings))
    return [*out, *kept, *waiting]


def get_answer(study: Study, answer_id: str) -> Answer:
    for a in answers_of(study):
        if a.id == answer_id:
            return a
    raise ValueError(f"no answer {answer_id!r} in {study.id}")


def content_of(study: Study, answer: Answer) -> dict[str, Any]:
    """The plan or the finding itself."""
    for k in _kept(study):
        if k["answer_id"] == answer.id:
            return {key: k[key] for key in ("plan", "finding") if key in k}
    return {"plan": {"actions": []}} if answer.method == NOTHING else {}


# ------------------------------------------------------------------------------------------------ checks
@dataclass(frozen=True)
class Checked:
    plan: Plan
    cost: float | None
    notes: tuple[str, ...]


def _asset_ids(plan: Plan, built: BuiltCase) -> dict[str, str]:
    """The rid of each asset named: as written, or by what follows its first ':' when only one asset has it."""
    net = built.net
    names = {a.asset for a in plan.actions}
    found = {n: n for n in names if n in net.index or n in net.edge_index}
    rest = names - set(found)
    if rest:
        ends: dict[str, list[str]] = {}
        for rid in (*net.index, *net.edge_index):
            end = rid.split(":", 1)[-1]
            if end in rest:
                ends.setdefault(end, []).append(rid)
        twice = sorted(k for k, v in ends.items() if len(v) > 1)
        if twice:
            raise Refused(f"several assets are called {twice[0]}: write the full rid")
        unknown = sorted(rest - set(ends))
        if unknown:
            raise Refused(f"{len(unknown)} asset(s) of the plan are not in {net.release_id}, e.g. {', '.join(unknown[:3])}")
        found |= {k: v[0] for k, v in ends.items()}
    return found


def check_plan(plan: Plan, built: BuiltCase) -> Checked:
    """Known assets, allowed actions, limits kept: a plan that passes can be evaluated."""
    case, net = built.case, built.net
    wrong = sorted({a.action for a in plan.actions} - set(case.actions))
    if wrong:
        raise Refused(f"this study does not allow {', '.join(wrong)} (it allows {', '.join(case.actions)})")
    rid = _asset_ids(plan, built)
    plan = Plan.model_validate(plan.model_dump() | {"actions": [a.model_dump() | {"asset": rid[a.asset]} for a in plan.actions]})
    most = case.limits.max_actions
    if most is not None and len(plan.actions) > most:
        raise Refused(f"the plan has {len(plan.actions)} actions; this study allows {most}")
    links = case.table("dependencies")
    relying = set(links["dependent_rid"]) if len(links) else set()
    for a in plan.actions:
        if a.action == "add_backup" and a.asset not in relying:
            what = "a line" if a.asset in net.edge_index else "an asset that relies on no other system"
            raise Refused(f"{a.asset} is {what}: backup power would change nothing")
    cost = None
    if len(case.table("costs")):
        price = {(r.action, r[2]): r.cost for r in case.table("costs").itertuples()}
        cls = {**dict(zip(net.rid, net.cls, strict=True)), **dict(zip(net.edge_rid, net.edge_cls, strict=True))}
        free = sorted({f"{a.action} {cls[a.asset]}" for a in plan.actions if (a.action, cls[a.asset]) not in price})
        if free:
            raise Refused(f"the study gives no cost for: {', '.join(free)}")
        cost = float(sum(price[a.action, cls[a.asset]] for a in plan.actions))
        if case.limits.budget is not None and cost > case.limits.budget * (1 + 1e-9):
            raise Refused(f"the plan costs {cost:g} {case.limits.unit}; the budget is {case.limits.budget:g}".strip())
    exposed = set(case.table("failures")["rid"])
    idle = sum(a.action == "protect" and a.asset not in exposed for a in plan.actions)
    notes = (f"{idle} of the protected assets are not touched by any scenario of the study.",) if idle else ()
    return Checked(plan, cost, notes)


def _check_finding(f: Finding, built: BuiltCase, data: Path | None) -> None:
    if f.kind == "assets":
        known = {*built.net.index, *built.net.edge_index}
    elif f.kind == "communes":
        known = set(places._communes(str(data) if data else "", built.net.release_id).index)
    else:
        return
    column = f.kind.removesuffix("s")
    unknown = sorted({str(r[column]) for r in f.rows} - known)
    if unknown:
        raise Refused(f"{len(unknown)} {f.kind} of the finding are not in {built.net.release_id}, e.g. {', '.join(unknown[:3])}")


# ------------------------------------------------------------------------------------------------ evaluation
def _evaluate(study: Study, plan: Plan, cost: float | None, workers: int | None) -> tuple[RunResult, RunResult]:
    cfg = _with_workers(study.config, workers)
    base = run_experiment(cfg, data=study.root)
    about = {"against": base.run_id, "study": study.id, **({"cost": cost} if cost is not None else {})}
    return base, run_experiment(cfg, data=study.root, plan=plan, about_plan=about)


def _with_workers(cfg: ExperimentConfig, workers: int | None) -> ExperimentConfig:
    if workers is None:
        return cfg
    return cfg.model_copy(update={"design": cfg.design.model_copy(update={"workers": workers})})


def _keep(study: Study, method: Method, answer: Plan | Finding, *, case: Case, way: str, title: str, created_by: str,
          settings: dict[str, Any], cost: float | None, notes: tuple[str, ...], solve_s: float | None,
          run_id: str | None) -> Answer:
    plan = isinstance(answer, Plan)
    content = answer.content() if isinstance(answer, Plan) else answer.model_dump(mode="json")
    ident = f"{method.id}-{stable_hash({'content': content, 'settings': settings, 'way': way}, n=8)}"
    record = {"answer_id": ident, "study_id": study.id, "method": method.id, "version": method.version,
              "title": title or method.title, "way": way, "settings": settings, "case_id": case.case_id, "cost": cost,
              "plan" if plan else "finding": answer.model_dump(mode="json"), "notes": list(notes), "run_id": run_id,
              "solve_s": solve_s, "created_by": created_by, "created_at": datetime.now(UTC).isoformat(timespec="seconds")}
    path = studies_root(study.root) / study.id / f"{ident}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json(record), encoding="utf-8")
    return _answer(study, record)


def _add(study: Study, method: Method, answer: Plan | Finding, built: BuiltCase, *, workers: int | None,
         tell: Callable[[str], None] = lambda _: None, **about: Any) -> Answer:
    if isinstance(answer, Finding):
        _check_finding(answer, built, study.root)
        return _keep(study, method, answer, case=built.case, cost=None, run_id=None, **about)
    checked = check_plan(answer, built)
    tell("Simulating the same disasters with this plan")
    _, run = _evaluate(study, checked.plan, checked.cost, workers)
    about["notes"] = (*about.get("notes", ()), *checked.notes)
    run_id = run.run_id
    return _keep(study, method, checked.plan, case=built.case, cost=checked.cost, run_id=run_id, **about)


def _defined(study: Study) -> None:
    if study.definition is None:
        raise Refused(f"{study.id} {'cannot be read: ' + study.problem if study.problem else 'is not a study that takes answers'}")


def add_answer(study: Study, answer: Plan | Finding, *, method: str = BY_HAND, title: str = "", case_id: str = "",
               settings: dict[str, Any] | None = None, solve_s: float | None = None, created_by: str = "",
               workers: int | None = None, tell: Callable[[str], None] = lambda _: None) -> Answer:
    """Take in an answer made outside the lab: check it, evaluate it if it is a plan, keep it."""
    _defined(study)
    m, q = registers(study.root).method(method), study.ask()
    if m.way in ("simulation", "reference"):
        raise Refused(f"{m.id} is computed by the lab: give the method that made this answer, or {BY_HAND}")
    kind = "plan" if isinstance(answer, Plan) else "finding"
    if kind not in q.gives:
        raise Refused(f"this study asks for a {' or a '.join(q.gives)}, and the file holds a {kind}")
    if q.id not in m.questions and m.id != BY_HAND:
        raise Refused(f"method {m.id} does not answer '{q.text}'")
    tell("Checking the answer against the study's data")
    built = build_case(study)
    if case_id and case_id != built.case.case_id:
        raise Refused(f"this answer was made for {case_id}; the study's case is now {built.case.case_id}. Export it again.")
    assert study.definition is not None
    lacking = missing_on(study.release_id, m.needs, study.root, costs=bool(study.definition.costs))
    notes = (f"Made with data the lab does not have here: {'; '.join(in_words(n) for n in lacking)}.",) if lacking else ()
    return _add(study, m, answer, built, workers=workers, tell=tell, way="by file", title=title, created_by=created_by,
                settings=settings or {}, notes=notes, solve_s=solve_s)


def check_study(study: Study) -> None:
    """Whether every answer the study asks for can be computed: methods installed, data there. Computes nothing."""
    _defined(study)
    d = study.definition
    assert d is not None
    for spec in d.answers:
        m = registers(study.root).method(spec.method)
        if spec.method == SIMULATION:
            compose(with_settings(study.config, spec.settings))
            continue
        lacking = missing_on(study.release_id, m.needs, study.root, costs=bool(d.costs))
        if lacking:
            raise MissingData(f"'{m.title}' cannot run on {study.release_id}, which lacks: "
                              + "; ".join(in_words(n) for n in lacking))
        if m.way != "installed":
            raise Refused(f"'{m.title}' is not installed ({m.way}): give its answer by file, with `resilink studies import`")
        get_registry().method(m.id).params.model_validate(spec.settings)


def cost_of(study: Study) -> dict[str, Any]:
    """How many worlds computing the study simulates, and about how long it takes (nothing is reused)."""
    _defined(study)
    assert study.definition is not None
    one = estimate(study.config, ResultsStore(study.root), study.root)
    n = max(1, len(study.definition.answers) + ("plan" in study.ask().gives))
    return {"answers": n, "cascade_simulations": n * one["cascade_simulations"],
            "estimated_seconds": round(n * one["estimated_seconds"], 1)}


def base_is_there(study: Study) -> bool:
    """Whether the study's simulation with nothing done is computed, exactly as it would be now."""
    return ResultsStore(study.root).exists(compute_run_id(study.config, get_release(study.release_id, study.root)))


def to_compute(study: Study) -> dict[str, Any] | None:
    """What the study still waits for: the answers to compute (``again``: they are there, from inputs that have changed),
    whether the lab can (``problem``: why not), the worlds that takes and about how long. None when every answer is there, with the inputs of today."""
    if study.definition is None:
        return None
    waiting = [a for a in answers_of(study) if a.kind != "finding" and (a.run_id is None or not a.current)]
    if not waiting:
        return None
    problem = ""
    try:
        check_study(study)
        get_release(study.release_id, study.root)
    except (ValueError, CompositionError) as exc:
        problem = str(exc)
    except FileNotFoundError:
        problem = f"The data {study.release_id} are not on this computer."
    one = estimate(study.config, ResultsStore(study.root), study.root)
    if problem or base_is_there(study):
        times = sum(a.id not in (NOTHING, SIMULATION) for a in waiting)
    else:  # the plans already there are evaluated again, on the new disasters
        times = 1 + sum(a.id not in (NOTHING, SIMULATION) and a.kind != "finding" for a in answers_of(study))
    return {"answers": [a.title for a in waiting], "again": all(a.run_id for a in waiting), "worlds": times * one["cascade_simulations"],
            "seconds": round(times * one["estimated_seconds"], 1), "problem": problem}


def compute(study: Study, *, workers: int | None = None, created_by: str = "",
            tell: Callable[[str], None] = lambda _: None) -> list[Answer]:
    """Compute the answers a study asks for, and evaluate again those kept from files. What is already computed with
    today's inputs is reused. Refused before any computation when data or a method is missing."""
    check_study(study)
    d = study.definition
    assert d is not None
    plans = "plan" in study.ask().gives
    if plans or not d.answers:
        tell("Simulating the disasters with nothing done" if plans else "Simulating the disasters")
        run_experiment(_with_workers(study.config, workers), data=study.root)
    built: BuiltCase | None = None
    for spec in d.answers:
        m = registers(study.root).method(spec.method)
        title = spec.title or m.title
        if spec.method == SIMULATION:
            tell(f"Simulating: {title}")
            run_experiment(_with_workers(with_settings(study.config, spec.settings), workers), data=study.root)
            continue
        built = built or build_case(study)
        plugin = get_registry().method(m.id)
        tell(f"Solving: {title}")
        t0 = time.perf_counter()
        answer = plugin.solve(built.case, plugin.params.model_validate(spec.settings))
        solve_s = round(time.perf_counter() - t0, 3)
        for old in _kept(study):  # this method's earlier answer to the same request
            if old["way"] == "computed" and old["method"] == m.id and old["settings"] == spec.settings:
                (studies_root(study.root) / study.id / f"{old['answer_id']}.json").unlink()
        tell(f"Evaluating: {title}")
        _add(study, m, answer, built, workers=workers, way="computed", title=title, created_by=created_by,
             settings=spec.settings, notes=(), solve_s=solve_s)
    for kept in _kept(study):
        if kept["way"] == "by file" and "plan" in kept:
            built = built or build_case(study)
            tell(f"Evaluating: {kept['title']}")
            checked = check_plan(Plan.model_validate(kept["plan"]), built)
            _, run = _evaluate(study, checked.plan, checked.cost, workers)
            kept |= {"run_id": run.run_id, "case_id": built.case.case_id, "cost": checked.cost}
            (studies_root(study.root) / study.id / f"{kept['answer_id']}.json").write_text(canonical_json(kept), encoding="utf-8")
    return answers_of(study)


def reproduce(study: Study, tell: Callable[[str], None] = lambda _: None) -> dict[str, bool]:
    """Simulate again every answer that has a run, with its kept plan, and compare the results to the last digit. No
    method is asked again."""
    store = ResultsStore(study.root)
    out: dict[str, bool] = {}
    for a in answers_of(study):
        if a.run_id and store.exists(a.run_id):
            tell(f"Simulating again: {a.title}")
            before, after = reproduce_run(a.run_id, study.root)
            out[a.id] = before == after
    return out


# ------------------------------------------------------------------------------------------------ comparison
def _names(study: Study, a: Answer) -> str:
    """What the answer itself lists: 'plan', 'assets', 'communes', 'curve', or nothing."""
    return a.kind if a.kind != "finding" else str(content_of(study, a)["finding"]["kind"])


def _loss(metrics: pd.DataFrame, scenario_id: str, system: str) -> tuple[dict[str, Any] | None, float | None]:
    def one(metric: str) -> pd.DataFrame:
        return metrics[(metrics["metric"] == metric) & (metrics["scenario_id"] == scenario_id) & (metrics["sector"] == system)]

    row = one("eal" if scenario_id == places.YEAR else "mean_loss")
    worst = one("cvar_95")
    if row.empty:
        return None, None
    r = row.iloc[0]
    return ({"value": float(r["value"]), "p05": float(r["p05"]), "p95": float(r["p95"])},
            float(worst["value"].iloc[0]) if len(worst) else None)


def compare(study: Study, scenario_id: str | None = None, system: str = ALL) -> dict[str, Any]:
    """The answers of a study side by side, for one scenario or an average year, for one system or all."""
    store, answers, methods = ResultsStore(study.root), answers_of(study), registers(study.root).methods
    ran = [a for a in answers if a.run_id and store.exists(a.run_id)]
    about = places.run_scenarios(ran[0].run_id or "", study.root) if ran else None
    scenarios = [{"scenario_id": s["scenario_id"], "title": s["title"]} for s in about["scenarios"]] if about else []
    systems = about["systems"] if about else []
    if about and about["year"]:
        scenarios.insert(0, {"scenario_id": places.YEAR, "title": "An average year"})
    known = [s["scenario_id"] for s in scenarios]
    chosen = scenario_id or (known[0] if known else "")
    if known and chosen not in known:
        raise ValueError(f"no scenario {chosen!r} in this study")
    if systems and system not in (ALL, *systems):
        raise ValueError(f"no system {system!r} in this study; it has {', '.join(systems)}")
    weights: dict[str, float] = {}
    if about:
        if chosen == places.YEAR:
            series = places.year_weights(places._described(store.manifest(ran[0].run_id or ""), study.root))
            weights = {} if series is None else {str(k): float(v) for k, v in series.items()}
        else:
            weights = {chosen: 1.0}
    rows = []
    first = ran[0] if ran else None
    for a in answers:
        loss = worst = diff = None
        seconds = worlds = None
        if a in ran:
            run_id = a.run_id or ""
            manifest = store.manifest(run_id)
            seconds, worlds = manifest.get("elapsed_s"), manifest.get("cascade_simulations")
            if set(weights) <= set(manifest["timings_by_scenario"]):
                loss, worst = _loss(store.read(run_id, "metrics"), chosen, system)
                against = (manifest.get("plan") or {}).get("against") or (first.run_id if first and a is not first else None)
                if against and against != run_id and store.exists(against) and weights:
                    diff = places.change(run_id, against, weights, system, study.root)
                    if diff and diff["value"] and system == ALL:  # where the change is, among the systems
                        by = {s: c["value"] for s in systems if (c := places.change(run_id, against, weights, s, study.root))}
                        diff["most_in"] = max(by, key=lambda s: abs(by[s]))
                        diff["most_share"] = by[diff["most_in"]] / diff["value"]
                elif against == run_id or (a.actions == 0):  # a plan without actions is 'do nothing' itself
                    diff = {"value": 0.0, "p05": 0.0, "p95": 0.0, "share": 0.0, "clear": False}
        rows.append({"answer_id": a.id, "title": a.title, "method": a.method,
                     "method_title": methods[a.method].title if a.method in methods else a.method,  # one taken away since
                     "kind": a.kind, "way": a.way, "names": _names(study, a), "computed": a in ran or a.kind == "finding", "run_id": a.run_id if a in ran else None,
                     "actions": a.actions, "by_action": a.by_action, "cost": a.cost, "loss": loss, "worst": worst,
                     "change": diff, "objective": a.objective, "notes": list(a.notes), "settings": a.settings,
                     "solve_s": a.solve_s, "evaluate_s": seconds, "worlds": worlds, "created_at": a.created_at})
    return {"scenarios": scenarios, "scenario_id": chosen, "systems": systems, "system": system,
            "unit": "people-hours a year" if chosen == places.YEAR else "people-hours",
            "against": first.title if first else "", "answers": rows}


# ------------------------------------------------------------------------------------------------ methods
def studies_using(method_id: str, data: Path | None = None) -> list[tuple[Study, list[Answer]]]:
    out = []
    for s in list_studies(data):
        mine = [a for a in answers_of(s) if a.method == method_id or
                (method_id == SIMULATION and a.run_id and a.method != SIMULATION)]
        if mine:
            out.append((s, mine))
    return out


def _size(n: int) -> str:
    return f"{n:,}"


def validation(method: Method, data: Path | None = None, internal: bool = True) -> list[dict[str, Any]]:
    """What is known of a method's worth, in this order (ADR-0014 decision 9)."""
    from resilink.benchmarks import list_scores, load_benchmark

    checks: list[dict[str, Any]] = [{
        "id": "equations", "title": "Does what its equations say", "state": "yes" if method.equations else "not yet",
        "about": method.equations or "No automatic test yet."}]
    used = [(s, a) for s, answers in studies_using(method.id, data) for a in answers if study_tier(s) < Tier.RESTRICTED]
    real = [(s, a) for s, a in used if a.run_id and not is_synthetic(s.release_id)]
    about = "Not used on a real territory yet."
    if real:
        store, best = ResultsStore(data), max(real, key=lambda x: x[1].created_at or "")
        s, a = best
        tables = get_release(s.release_id, data).manifest.tables
        size = f"{_size(tables['nodes'].rows)} assets and {_size(tables['edges'].rows)} lines of {s.release_id}"
        took = "" if a.solve_s is None else f"solved in {'under a second' if a.solve_s < 1 else f'{a.solve_s:.0f} s'}, then "
        m = store.manifest(a.run_id or "")
        about = f"On the {size}: {took}evaluated in {m['elapsed_s'] / 60:.1f} min ({_size(m['cascade_simulations'])} simulated worlds)."
    checks.append({"id": "real_size", "title": "Runs at the size of a real territory", "state": "yes" if real else "not yet",
                   "about": about})
    if method.id == SIMULATION:
        checks.append({"id": "compared", "title": "Compared on the same question", "state": "not yet",
                       "about": "Another simulation of the same territory would be needed, such as a power-flow model."})
    elif method.id == NOTHING:
        checks.append({"id": "compared", "title": "Compared on the same question", "state": "not applicable",
                       "about": "It is what the others are compared with."})
    else:
        beside = {s.id: s.title for s, _ in used if len({x.method for x in answers_of(s) if x.kind == "plan"} - {method.id}) > 0}
        checks.append({"id": "compared", "title": "Compared on the same question", "state": "yes" if beside else "not yet",
                       "about": "Beside other methods in: " + "; ".join(beside.values()) + "." if beside
                       else "Only compared with doing nothing so far." if used else "Not used in a study yet."})
    if method.id != SIMULATION:
        checks.append({"id": "observed", "title": "Matches an observed event", "state": "not applicable",
                       "about": "It gives a plan, not a prediction."} if method.gives == "plan" else
                      {"id": "observed", "title": "Matches an observed event", "state": "not yet", "about": "Not checked yet."})
        return checks
    scores = list_scores(data) if internal else []
    events = []
    for sc in {(x.benchmark): x for x in scores}.values():  # the latest score of each event
        try:
            name = load_benchmark(sc.benchmark).event.name
        except FileNotFoundError:
            name = sc.benchmark
        best = max(((v["all"].get("auc") or 0.0, k) for k, v in sc.scenarios.items()), default=(0.0, ""))
        events.append({"score_id": f"{sc.benchmark}/{sc.run_id}", "event": name, "observed": sc.truth.get("observed"),
                       "best_auc": best[0], "scenario_id": best[1], "computed_at": sc.computed_at})
    checks.append({"id": "observed", "title": "Compared with an observed event", "state": "yes" if events else "not yet",
                   "about": "; ".join(f"{e['event']}: {e['observed']} assets seen down" for e in events) + "." if events
                   else "No event scored yet." if internal else "Needs internal clearance.", "events": events})
    return checks
