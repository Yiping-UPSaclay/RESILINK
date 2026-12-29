"""Run experiments reproducibly (blueprint §6.13, §10.3; ADR-0008).

``run_id = run-<sha256(config without provenance, release content hash, the exact identity of every component
(model, version, distribution, code hash, parameters, hashes of the files it names), the system packs used, code)>``
so resubmitting identical inputs is a cache hit, and any change to a model, its parameters or its input files
yields a new run. Models are chosen by the experiment configuration and resolved through the plugin registry.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from resilink import __version__
from resilink.domain.config import ExperimentConfig
from resilink.domain.vocab import Tier
from resilink.engine.compose import Composition, compose, instantiate
from resilink.engine.plans import apply_plan
from resilink.hazards.listing import simulated
from resilink.io.hashing import stable_hash
from resilink.io.paths import git_state
from resilink.io.release import Release, load_release
from resilink.io.results import ResultsStore
from resilink.network.compiled import compile_network
from resilink.plugin_api import PLUGIN_API_VERSION, Plan
from resilink.registry import get_registry
from resilink.synthetic.territory import SYNTHETIC_RELEASE_ID, ensure_synthetic_release

SECONDS_PER_SAMPLE_HINT = 0.025  # measured on the synthetic territory (Sprint 0); used until a release has runs


@dataclass(frozen=True)
class RunResult:
    run_id: str
    cached: bool
    path: Path
    manifest: dict[str, Any]


def get_release(release_id: str, root: Path | None = None) -> Release:
    if release_id == SYNTHETIC_RELEASE_ID:
        return ensure_synthetic_release(root)
    return load_release(release_id, root)


def _system_pins(release: Release) -> dict[str, dict[str, Any]]:
    """Pins of the system packs this release uses (packs installed but unused do not affect the run)."""
    registry = get_registry()
    present = sorted(set(release.read("nodes")["layer"]))
    return {s: {"version": registry.system(s).version, **asdict(registry.pin("systems", s))} for s in present}


def compute_run_id(cfg: ExperimentConfig, release: Release, composition: Composition | None = None,
                   plan: Plan | None = None) -> str:
    composition = composition or compose(cfg)
    payload = {
        # Components, orchestrator and design enter through `components` below, with their parameters validated
        # and defaults filled in, so equivalent spellings (72 vs 72.0, a default written or omitted) give the same
        # run, and the number of worker processes (which never changes results) does not enter at all.
        "config": cfg.model_dump(mode="json", exclude={"provenance", "components", "orchestrator", "design"}),
        "release": release.manifest.content_hash(),
        "components": composition.identity(),
        "systems": _system_pins(release),
        "plugin_api": PLUGIN_API_VERSION,
        "code": __version__,
    }
    if plan is not None and plan.actions:  # a run without a plan keeps the identity it always had
        payload["plan"] = plan.content()
    return "run-" + stable_hash(payload, n=16)


def _timed_runs(store: ResultsStore) -> list[tuple[str, dict[str, Any], float, float]]:
    """Of each earlier run: its release, the CPU seconds per world of each scenario, the CPU seconds per world overall (wall
    time x workers), and how many times longer it took than its simulated worlds alone (loading, waiting for the last)."""
    out = []
    for r in store.list_runs():
        m = store.manifest(r["run_id"])
        worlds, timed = m.get("cascade_simulations"), m.get("timings_by_scenario") or {}
        if not worlds or not m.get("elapsed_s"):
            continue
        spent = m["elapsed_s"] * int(m.get("config", {}).get("design", {}).get("workers", 1) or 1)
        cpu = sum(t["worlds"] * t["cpu_s_per_world"] for t in timed.values())
        out.append((str(m.get("release_id")), {k: float(t["cpu_s_per_world"]) for k, t in timed.items()}, spent / worlds,
                    max(1.0, spent / cpu) if cpu else 1.0))
    return out


def cpu_seconds(cfg: ExperimentConfig, scenarios: list[str], store: ResultsStore | None) -> float:
    """CPU seconds an experiment will take, from the earlier runs of the same scenarios (a flood of 1,000 years costs about a
    hundred times a small fire), else of the same release, else the synthetic hint."""
    worlds = {s: cfg.design.outer * cfg.design.inner_for(s) for s in scenarios}
    runs = _timed_runs(store) if store is not None else []
    here = [r for r in runs if r[0] == cfg.release]
    usual = float(np.median([r[2] for r in here])) if here else SECONDS_PER_SAMPLE_HINT
    total, slower = 0.0, []
    for s, n in worlds.items():
        same = [r for r in here if s in r[1]] or [r for r in runs if s in r[1]]
        if same:
            slower.append(float(np.median([r[3] for r in same])))
            total += n * float(np.median([r[1][s] for r in same])) * slower[-1]
        else:
            total += n * usual
    return total


def scenarios_of(cfg: ExperimentConfig, data: Path | None = None) -> list[str] | None:
    """The scenarios an experiment will simulate, without building its hazard model; None when only that would tell."""
    hazard = cfg.components.hazard
    if hazard.params.get("scenarios"):
        return list(hazard.params["scenarios"])
    try:
        return simulated(hazard.model, hazard.params, get_release(cfg.release, data).read("hazard_scenarios"))
    except FileNotFoundError:
        return None


def estimate(cfg: ExperimentConfig, store: ResultsStore | None = None, data: Path | None = None) -> dict[str, Any]:
    d, scenarios = cfg.design, scenarios_of(cfg, data)
    listed = scenarios or ["", "", ""]  # a hazard model from elsewhere that does not name them: three, as a guess
    n = sum(d.outer * d.inner_for(s) for s in listed)
    seconds = (cpu_seconds(cfg, listed, store) if scenarios else n * SECONDS_PER_SAMPLE_HINT) / max(1, d.workers)
    return {"cascade_simulations": n, "estimated_seconds": round(seconds, 1)}


class OutputTierError(ValueError):
    """The results would be marked less sensitive than what they are computed from."""


def check_tier(cfg: ExperimentConfig, data: Path | None = None) -> None:
    """Results are at least as sensitive as the links they come from (invariant I4)."""
    from resilink.experiments.dependency_sources import links_tier

    needed = links_tier(cfg, data)
    if Tier.parse(cfg.outputs.tier) < needed:
        raise OutputTierError(f"the dependency links of this experiment are {needed.label}: set outputs.tier to "
                              f"{needed.label} (it is {cfg.outputs.tier})")


def run_experiment(
    cfg: ExperimentConfig, *, store: ResultsStore | None = None, data: Path | None = None, force: bool = False,
    plan: Plan | None = None, about_plan: dict[str, Any] | None = None,
) -> RunResult:
    """Run an experiment, or find it if it ran before. With a plan, the same disasters are simulated with its actions in
    place; a plan without any action is the run without a plan. ``about_plan`` is kept with the results (its cost, the
    run it compares with); it does not change them."""
    plan = plan if plan is not None and plan.actions else None
    store = store or ResultsStore(data)
    release = get_release(cfg.release, data)
    check_tier(cfg, data)
    composition = compose(cfg)
    run_id = compute_run_id(cfg, release, composition, plan)
    if store.exists(run_id) and not force:
        return RunResult(run_id, True, store.run_dir(run_id), store.manifest(run_id))

    started = datetime.now(UTC)
    t0 = time.perf_counter()
    net = compile_network(release)
    live = instantiate(composition, release, net, get_registry().system_catalog().systems)
    if plan is not None:
        live = apply_plan(live, net, plan)
    scenario_ids = [s.scenario_id for s in live.hazard.scenarios()]
    unknown = sorted(set(cfg.design.inner_by_scenario) - set(scenario_ids))
    if unknown:
        raise ValueError(f"design.inner_by_scenario names scenarios this run does not have: {unknown}")
    tables = live.orchestrator.run(live, workers=cfg.design.workers, keep_traces=cfg.outputs.keep_traces)
    tables["exposure"] = live.hazard.exposure_table()
    dependencies = live.dependency.table()
    if dependencies is not None:
        tables["dependencies"] = dependencies
    elapsed = time.perf_counter() - t0
    n_worlds = sum(cfg.design.outer * cfg.design.inner_for(s) for s in scenario_ids)

    with store.writer(run_id) as w:
        for name, df in sorted(tables.items()):
            w.table(name, df)
        manifest = {
            "run_id": run_id,
            "config": cfg.model_dump(mode="json", by_alias=True),
            "release_id": release.release_id,
            "release_content_hash": release.manifest.content_hash(),
            "code": {"resilink": __version__, **git_state()},
            "plugin_api": PLUGIN_API_VERSION,
            "models": composition.identity(),
            "systems": _system_pins(release),
            "maturity": composition.lowest_maturity,
            "seed_entropy": np.random.SeedSequence(cfg.design.seed).entropy,
            "cascade_simulations": n_worlds,
            "elapsed_s": round(elapsed, 2),
            "timings_by_scenario": getattr(live.orchestrator, "timings", {}),  # processor seconds per world
            "started_at": started.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "tables": w.tables,
            "tier": cfg.outputs.tier,
        }
        if plan is not None:  # the actions name assets: they stay in a file of their own
            manifest["plan"] = {"actions": len(plan.actions), **(about_plan or {})}
            w.json("plan", {"actions": plan.content()})
        w.json("manifest", manifest)
    return RunResult(run_id, False, store.run_dir(run_id), manifest)


def stored_plan(store: ResultsStore, run_id: str) -> Plan | None:
    kept = store.plan(run_id)
    return Plan.model_validate(kept) if kept else None


def results_hash(store: ResultsStore, run_id: str) -> str:
    """Hash of result table contents (for `resilink reproduce`): independent of timings and git state."""
    m = store.manifest(run_id)
    return stable_hash({k: v["sha256"] for k, v in sorted(m["tables"].items())}, n=64)


def reproduce_run(run_id: str, data: Path | None = None) -> tuple[str, str]:
    """The hash of a run's results, and that of the same run computed again in a scratch folder, with the plan it was
    given. Neither a method nor a language model is asked (invariant I3)."""
    store = ResultsStore(data)
    cfg = ExperimentConfig.model_validate(store.manifest(run_id)["config"])
    scratch = Path(tempfile.mkdtemp(prefix="resilink-repro-"))
    try:
        again = ResultsStore(scratch)
        res = run_experiment(cfg, store=again, data=data, force=True, plan=stored_plan(store, run_id))
        return results_hash(store, run_id), results_hash(again, res.run_id)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
