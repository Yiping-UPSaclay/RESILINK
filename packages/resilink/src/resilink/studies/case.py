"""The case of a study: one package of tables holding everything a method needs (ADR-0014 decision 6).

Built from the same release, models and links as the simulation that will judge the answers, so a method and its judge
see the same world. An installed method gets the tables; any other program reads the same tables as CSV files. On a real
territory a case says how likely each asset is to fail: it is restricted, and stays on this computer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from resilink.engine.compose import LiveModels, compose, instantiate
from resilink.experiments.places import scenario_table, year_weights
from resilink.experiments.runner import get_release
from resilink.hazards.naming import scenario_title
from resilink.io.hashing import stable_hash
from resilink.network.compiled import CompiledNetwork, compile_network
from resilink.plugin_api import Case, DataNeed
from resilink.registry import get_registry
from resilink.studies.model import Study

ALWAYS = {"dependencies", "disruptions", "failures", "people"}  # what the lab prepares for any case
_COMPUTED = {"nodes": {"repair_median_h", "x", "y"}, "edges": {"repair_median_h"}}
_LEFT_OUT = ("k", "sensitivity", "geometry")

COLUMNS = {
    "nodes": "the assets of the networks: rid (the name used everywhere), layer (system), class, x and y (metres, "
             "EPSG:2154), repair_median_h (usual repair time), and every other attribute the data have",
    "edges": "the lines: rid, src_rid and dst_rid (the assets at their ends), layer, class, length_m, repair_median_h, "
             "and every other attribute the data have",
    "dependencies": "who may rely on whom: dependent_rid, supporter_rid, p (probability that the link is real), "
                    "mechanism, group_mode (exclusive: one supporter among the asset's candidates), backup_h (mean hours "
                    "the dependent holds without it, over the simulation's draws)",
    "disruptions": "the scenarios: scenario_id, title, return_period_y or annual_rate, weight (how much its loss counts "
                   "in an average year; empty when the data do not say how often it happens)",
    "failures": "how likely each exposed asset or line is to fail in each scenario: scenario_id, rid, kind, intensity, p_fail",
    "people": "whom the assets serve directly: rid, layer, people",
    "costs": "the cost of each action by class of asset: action, class, cost",
}


class MissingData(ValueError):
    """The territory lacks data that a method needs. Raised before anything is computed."""


def in_words(n: DataNeed) -> str:
    if n.table == "other":  # data the lab has no name for: said in words only
        return n.what
    columns = ", ".join(f"{c}{f', {u}' if u else ''}" for c, u in n.columns.items())
    return f"{n.what or n.table} ({n.table}{': ' + columns if columns else ''})"


@dataclass(frozen=True)
class BuiltCase:
    case: Case
    net: CompiledNetwork
    live: LiveModels


def _attributes(table: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(table.sort_values("k").reset_index(drop=True)).drop(columns=list(_LEFT_OUT), errors="ignore")


def _dependencies(live: LiveModels, net: CompiledNetwork) -> pd.DataFrame:
    links = live.dependency.table()
    if links is None:
        return pd.DataFrame(columns=["dependent_rid", "supporter_rid", "p", "mechanism", "backup_h"])
    drawn = [live.dependency.realise(live.sampler.outer_rng(o)) for o in range(live.sampler.outer)]
    who = np.concatenate([d.dep_i for d in drawn]).astype(np.int64)
    hours = pd.Series(np.concatenate([d.backup_h for d in drawn]), index=net.rid[who], dtype=float)
    return links.assign(backup_h=links["dependent_rid"].map(hours.groupby(level=0).mean()).round(3))


def build_case(study: Study) -> BuiltCase:
    """The case of a study that asks for an answer (its tables are made from the study's own simulation)."""
    d, cfg = study.definition, study.config
    if d is None:
        raise ValueError(f"{study.id} has no definition")
    release = get_release(cfg.release, study.root)
    net = compile_network(release)
    composition = compose(cfg)
    live = instantiate(composition, release, net, get_registry().system_catalog().systems)
    scenarios = live.hazard.scenarios()
    hazard = composition.components["hazard"].params.model_dump(mode="json")
    about = scenario_table(cfg.release, [s.scenario_id for s in scenarios], hazard, study.root)
    weights = year_weights(about)
    nodes = _attributes(release.read("nodes")).assign(x=net.xy[:, 0].round(1), y=net.xy[:, 1].round(1),
                                                      repair_median_h=net.repair_median_h)
    edges = _attributes(release.read("edges")).assign(repair_median_h=net.edge_repair_median_h)
    failures = []
    for s in scenarios:
        node_im, edge_im = live.hazard.intensity(s)
        for kind, rids, im, p in zip(("node", "edge"), (net.rid, net.edge_rid), (node_im, edge_im),
                                     live.fragility.failure_probabilities(node_im, edge_im), strict=True):
            hit = np.flatnonzero(p > 0)
            failures.append(pd.DataFrame({"scenario_id": s.scenario_id, "rid": rids[hit], "kind": kind,
                                          "intensity": np.round(im[hit], 4), "p_fail": np.round(p[hit], 6)}))
    people = []
    for system in net.sectors:
        served = np.asarray(net.supply[system].T @ net.cell_pop).ravel()
        hit = np.flatnonzero(served > 0)
        people.append(pd.DataFrame({"rid": net.rid[hit], "layer": system, "people": np.round(served[hit], 3)}))
    tables = {
        "nodes": nodes, "edges": edges, "dependencies": _dependencies(live, net),
        "disruptions": pd.DataFrame({
            "scenario_id": about["scenario_id"], "title": [scenario_title(r) for r in about.to_dict("records")],
            "hazard": about["hazard"], "return_period_y": about["return_period_y"], "annual_rate": about["annual_rate"],
            "weight": np.nan if weights is None else weights.reindex(about["scenario_id"]).to_numpy()}).reset_index(drop=True),
        "failures": pd.concat(failures, ignore_index=True), "people": pd.concat(people, ignore_index=True),
        "costs": pd.DataFrame([{"action": c.action, "class": c.asset_class, "cost": c.cost} for c in d.costs],
                              columns=["action", "class", "cost"]),
    }
    identity = {"question": study.question, "actions": list(d.allowed), "limits": d.limits.model_dump(mode="json"),
                "release": release.manifest.content_hash(), "tables": {k: _content(t) for k, t in tables.items()}}
    case = Case(case_id="case-" + stable_hash(identity, n=16), question=study.question, release_id=cfg.release,
                actions=d.allowed, limits=d.limits, tables=tables)
    return BuiltCase(case, net, live)


def _content(t: pd.DataFrame) -> list[Any]:
    values = pd.util.hash_pandas_object(t.astype({c: str for c in t.columns if t[c].dtype == object}), index=False)
    return [list(t.columns), len(t), str(int(values.to_numpy(dtype=np.uint64).sum(dtype=np.uint64)))]


# ------------------------------------------------------------------------------------------ what a territory has
@lru_cache(maxsize=8)
def _filled(release_id: str, content: str, root: str, table: str) -> frozenset[str]:
    """The columns of a release's nodes or edges that hold any value."""
    t = _attributes(get_release(release_id, Path(root) if root else None).read(table))
    return frozenset(c for c in t.columns if not bool(t[c].isna().all())) | _COMPUTED[table]


def missing_on(release_id: str, needs: list[DataNeed], root: Path | None = None, costs: bool = False) -> list[DataNeed]:
    """The needs that a territory cannot meet. ``costs``: whether the study gives them."""
    content = get_release(release_id, root).manifest.content_hash() if needs else ""

    def lacks(n: DataNeed) -> bool:
        if n.table in _COMPUTED:
            return not set(n.columns) <= _filled(release_id, content, str(root) if root else "", n.table)
        return not costs if n.table == "costs" else n.table not in ALWAYS

    return [n for n in needs if lacks(n)]


# ------------------------------------------------------------------------------------------ the files
def _guide(case: Case, study: Study, restricted: bool) -> str:
    files = "\n".join(f"- `{name}.csv` ({len(t):,} rows): {COLUMNS[name]}" for name, t in case.tables.items() if len(t))
    limits = [f"at most {case.limits.max_actions} actions" if case.limits.max_actions else "",
              f"a budget of {case.limits.budget:g} {case.limits.unit}".strip() if case.limits.budget else ""]
    plan = f"""## Your answer

A CSV file with the columns `action,asset,hours` (`plan.csv` here is an empty one to fill):

- `protect,<rid>,` : the hazard no longer damages this asset or line;
- `add_backup,<rid>,<hours>` : this asset holds that many more hours without the other systems it relies on.

Actions allowed: {', '.join(case.actions)}. Limits: {' and '.join(x for x in limits if x) or 'none'}.

A JSON file can say more: `{{"case_id": "{case.case_id}", "actions": [{{"action": "protect", "asset": "<rid>"}}],
"objective": {{"name": "...", "value": 0.0, "unit": "..."}}, "solve_s": 12.5, "notes": "..."}}`. The objective is what your
method optimised, in its own terms: the lab shows it beside its own evaluation.""" if case.actions else """## Your answer

A CSV file with the columns `commune,value`, `asset,value`, or `x,y,series` for curves."""
    private = """
**Private.** On a real territory these files say how likely each asset is to fail. Do not publish or send them.
""" if restricted else ""
    return f"""# {study.title}

Case `{case.case_id}` · {case.release_id}
{private}
{registers_question(study)}

The lab will simulate every answer on the same disasters: {study.config.design.samples_per_scenario} simulated worlds per
scenario unless the study says otherwise. Your method does not need to simulate anything, but it may.

## The files

{files}

{plan}

Then, from the lab's folder:

    uv run resilink studies import {study.id} <your file> --method <its id in knowledge/methods.yaml, or by_hand>
"""


def registers_question(study: Study) -> str:
    q = study.ask()
    return f"**{q.text}** {q.about}"


def export_case(study: Study, folder: Path, restricted: bool) -> Case:
    """Write the case as files anybody can read, with a guide."""
    if folder.exists() and any(folder.iterdir()):
        raise ValueError(f"{folder} is not empty: choose another folder")
    case = build_case(study).case
    folder.mkdir(parents=True, exist_ok=True)
    for name, t in case.tables.items():
        if len(t):
            t.to_csv(folder / f"{name}.csv", index=False, encoding="utf-8")
    (folder / "plan.csv").write_text("action,asset,hours\n", encoding="utf-8") if case.actions else None
    about = {"case_id": case.case_id, "study": study.id, "question": study.question, "release": case.release_id,
             "actions": list(case.actions), "limits": case.limits.model_dump(mode="json"),
             "assumptions": study.definition.assumptions if study.definition else [],
             "files": {n: {"rows": len(t), "about": COLUMNS[n]} for n, t in case.tables.items() if len(t)}}
    (folder / "case.json").write_text(json.dumps(about, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "README.md").write_text(_guide(case, study, restricted), encoding="utf-8")
    return case
