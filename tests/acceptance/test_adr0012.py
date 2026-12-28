"""Acceptance criteria of ADR-0012 (where the links between systems come from is a choice), as executable tests."""

from __future__ import annotations

import importlib.metadata
import shutil
import sys

import pytest
import yaml

from resilink.domain.config import ExperimentConfig
from resilink.domain.vocab import Tier
from resilink.experiments.dependency_sources import LOCAL_DIR, get_source, import_source, list_sources
from resilink.experiments.runner import OutputTierError, run_experiment
from resilink.io.results import ResultsStore
from resilink.ops import OpDenied, SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context
from resilink.registry import PluginRegistry, load_policy

load_builtin_ops()
SYN = "synthetic-2026.11.0"
S00, S10 = "telecom.mobile_site:syn:S00", "telecom.mobile_site:syn:S10"
KEY = ["dependent_rid", "supporter_rid", "p"]


def ctx(tier: Tier = Tier.INTERNAL):
    return make_context("human:test", tier=tier, autonomy=SideEffect.ADMIN, record=False)


def sources(tier: Tier = Tier.INTERNAL) -> dict:
    return {s.id: s for s in call("network.dependency_sources", {"release": SYN}, ctx(tier)).output.sources}


def supporters(rid: str, source: str | None, tier: Tier = Tier.INTERNAL) -> list[tuple[str, float, str]]:
    out = call("network.dependencies_of", {"release": SYN, "rid": rid, "dependencies": source}, ctx(tier)).output
    return [(e.supporter_rid, e.p, e.basis) for e in out.edges]


@pytest.fixture
def experiment(small_cfg):
    def make(name: str, component: dict, tier: str = "internal") -> ExperimentConfig:
        cfg = small_cfg.model_dump(mode="json", by_alias=True)
        cfg |= {"experiment": name, "outputs": {"keep_traces": 0, "tier": tier}}
        cfg["design"] |= {"outer": 1, "inner": 2}
        cfg["components"]["dependency"] = component
        return ExperimentConfig.model_validate(cfg)
    return make


@pytest.fixture
def substation(net):
    return min(r for r in net.index if r.startswith("elec.sub_mv_lv:"))


@pytest.fixture
def imported(data_dir):
    """An empty folder for imported sources, emptied afterwards."""
    folder = data_dir / LOCAL_DIR
    folder.mkdir(parents=True, exist_ok=True)
    yield folder
    shutil.rmtree(folder)


@pytest.fixture
def a_file(tmp_path, substation):
    """The result of some other method: one row per link, as a spreadsheet saves it."""
    path = tmp_path / "My method.csv"
    path.write_text(f"dependent;supporter;p\nsyn:S00;{substation};0,9\n", encoding="utf-8")
    return path


@pytest.mark.acceptance("ADR-0012/AC1")
def test_ac1_an_imported_file_is_used_everywhere_without_code(imported, a_file, tmp_path, release, net, substation, experiment):
    source, _ = import_source(a_file, release, net, title="My method", tier="internal")
    assert source.id in sources()
    known = [(substation, 0.9, "known")]
    assert supporters(S00, source.id) == known != supporters(S00, None)
    assert supporters(S10, source.id) == supporters(S10, None), "the approved rules cover the rest"

    seen = call("objects.links", {"type": "asset", "id": S00, "release": SYN, "link": "relies_on",
                                  "dependencies": source.id}, ctx()).output
    assert [(o["id"], o["p"], o["basis"]) for o in seen.objects] == known

    run = run_experiment(experiment("from_my_method", sources()[source.id].component))
    used = ResultsStore().read(run.run_id, "dependencies")
    assert used[used.dependent_rid == S00][KEY].values.tolist() == [[S00, substation, 0.9]]
    assert supporters(S00, f"run:{run.run_id}") == known, "a run's links are a source too"

    rules = tmp_path / "my_rules.yaml"  # and a rules file works the same way
    rules.write_text(yaml.safe_dump({"version": "1", "rules": [{
        "id": "R-MINE", "dependent": "gas.delivery_station", "supporter": "elec.sub_mv_lv", "mechanism": "power_supply",
        "lambda_m": 500, "max_distance_m": 90000}]}), encoding="utf-8")
    mine, table = import_source(rules, release, net, title="My rules", tier="internal")
    assert set(table.rule_id) == {"R-MINE"} and supporters(S00, mine.id) == []
    assert len(supporters("gas.delivery_station:syn:D1", mine.id)) == 1
    difference = call("network.compare_dependencies", {"release": SYN, "b": mine.id}, ctx()).output.total
    assert difference.only_b == len(table) and difference.links_a == difference.only_a


PLUGIN = '''
import pandas as pd
from pydantic import BaseModel
from resilink.plugin_api import DependencyRealisation, ModelCard, ModelPlugin

class Params(BaseModel):
    chance: float = 0.42

class Nearest:
    def __init__(self, params, setup):
        self.p, self.net = params.chance, setup.net
    def realise(self, rng):
        return DependencyRealisation.empty()
    def table(self):
        names = sorted(self.net.index)
        site, station = (next(n for n in names if n.startswith(c)) for c in ("telecom.mobile_site", "elec.sub_mv_lv"))
        return pd.DataFrame([{"dependent_rid": site, "supporter_rid": station, "distance_m": 0.0, "p": self.p,
                              "group_mode": "independent", "rule_id": "", "mechanism": "power_supply",
                              "dep_type": "physical", "model": "thesis_links@0.1.0"}])

thesis_links = ModelPlugin(params=Params, factory=Nearest, card=ModelCard(
    id="thesis_links", version="0.1.0", slot="dependency", authors=("A. Student",), licence="Apache-2.0",
    maturity="experimental", summary="Links learned in a thesis, for tests: one mobile site and one substation."))
'''


@pytest.mark.acceptance("ADR-0012/AC2")
def test_ac2_an_installed_model_is_offered_by_itself(imported, tmp_path, monkeypatch, substation):
    (tmp_path / "thesis_pkg.py").write_text(PLUGIN, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    ep = importlib.metadata.EntryPoint("thesis_links", "thesis_pkg:thesis_links", "resilink.models")
    found = PluginRegistry(entry_points=lambda g: [*importlib.metadata.entry_points(group=g), *([ep] if g == ep.group else [])],
                           policy=load_policy()).load()
    for module in ("resilink.experiments.dependency_sources", "resilink.engine.compose"):
        monkeypatch.setattr(sys.modules[module], "get_registry", lambda: found)
    seen = sources()
    assert seen["model:thesis_links"].kind == "model" and seen["model:no_dependencies"].kind == "model"
    assert supporters(S00, "model:thesis_links") == [(substation, 0.42, "rule")]

    # with parameters of its own: a definition file
    (imported / "bolder.yaml").write_text("title: Bolder\ntier: public\nmodel: thesis_links\nparams: {chance: 0.8}\n", encoding="utf-8")
    assert supporters(S00, "bolder") == [(substation, 0.8, "rule")]
    # what cannot work is listed with the reason, and stops nothing else
    (imported / "broken.yaml").write_text("title: Broken\ntier: public\nmodel: not_installed\n", encoding="utf-8")
    (imported / "typo.csv").write_text("dependent,supporter\na\n", encoding="utf-8")
    problems = {s.id: s.problem for s in list_sources(release_id=SYN) if s.problem}
    assert "not_installed" in problems["broken"] and "supporter" in problems["typo"]
    assert supporters(S00, None)


@pytest.mark.acceptance("ADR-0012/AC3")
def test_ac3_a_stated_link_replaces_only_what_was_inferred_for_that_asset(real_data_root):
    """The compressor station of Saint-Martin-de-Crau is driven by gas turbines, says the State's inspection report."""
    station, release_id = "gas.compressor:osm:w227798550", "bdr-2027.02.0"
    from resilink.experiments.dependency_sources import source_table
    from resilink.io.release import load_release
    from resilink.network.compiled import compile_network

    try:
        rel = load_release(release_id, real_data_root)
    except FileNotFoundError:
        pytest.skip("the real release is not on this machine")
    net = compile_network(rel)
    approved = source_table(get_source(None), rel, net, real_data_root)
    rules_only = source_table(get_source("rules_only"), rel, net, real_data_root)
    assert set(rules_only[rules_only.dependent_rid == station].rule_id) == {"R-GAS-01", "R-GAS-03"}
    assert set(approved[approved.dependent_rid == station].rule_id) == {"R-GAS-03"}  # auxiliaries still need the grid
    others = [t[~((t.dependent_rid == station) & (t.rule_id == "R-GAS-01"))].reset_index(drop=True) for t in (approved, rules_only)]
    assert others[0][KEY].equals(others[1][KEY])


@pytest.mark.acceptance("ADR-0012/AC4")
def test_ac4_restricted_links_stay_restricted(imported, a_file, release, net, experiment):
    secret, _ = import_source(a_file, release, net, title="Operator's list")  # nobody says it may be shown
    assert secret.tier == "restricted" and secret.id not in sources()
    assert call("network.dependency_sources", {"release": SYN}, ctx()).output.hidden == 1
    assert secret.id in sources(Tier.RESTRICTED)
    with pytest.raises(OpDenied):
        supporters(S00, secret.id)
    obj = call("objects.get", {"type": "asset", "id": S00, "release": SYN, "dependencies": secret.id}, ctx()).output
    hidden = next(x for x in obj.links if x["link"] == "relies_on" and x["direction"] == "forward")
    assert hidden["count"] is None and not hidden["sample"]
    assert secret.id not in {o["id"] for o in call("objects.search", {"type": "dependency_source"}, ctx()).output.objects}

    # a run cannot make them public, whoever starts it and however the file is named
    component = {"model": secret.component.model, "params": secret.component.params}
    with pytest.raises(OutputTierError):
        run_experiment(experiment("leak", component))
    unlisted = {"model": "known_links", "params": {"links": str(a_file)}}
    with pytest.raises(OutputTierError):
        run_experiment(experiment("leak", unlisted))
    with pytest.raises(OpDenied):
        call("experiments.submit", {"config": experiment("leak", component, "restricted").model_dump(mode="json", by_alias=True)}, ctx())
    kept = run_experiment(experiment("kept", component, "restricted"))
    assert kept.manifest["tier"] == "restricted"

    # nor can anything that reads runs: it is neither named nor opened, and its numbers are not served
    assert kept.run_id not in {r["run_id"] for r in call("experiments.list_runs", {}, ctx()).output.runs}
    assert kept.run_id not in {o["id"] for o in call("objects.search", {"type": "run", "limit": 200}, ctx()).output.objects}
    results = [("experiments.metrics", {}), ("experiments.top_assets", {"scenario_id": "flood_rp10"}),
               ("experiments.trace_explain", {"scenario_id": "flood_rp10", "rid": S00})]
    for name, payload in results:
        with pytest.raises(OpDenied):
            call(name, {"run_id": kept.run_id} | payload, ctx())
    bars = {"title": "t", "charts": [{"kind": "bar", "title": "t", "x": "sector", "y": "value",
                                      "data": {"run_id": kept.run_id, "table": "metrics"}}]}
    with pytest.raises(OpDenied):
        call("views.render", {"view": bars}, ctx())
    top = make_context("human:test", tier=Tier.RESTRICTED, autonomy=SideEffect.READ)  # recorded
    seen = call("experiments.metrics", {"run_id": kept.run_id}, top)
    assert seen.output.rows
    bars["charts"][0]["data"] = {"call_id": seen.call_id}  # the recorded answer is as restricted as the run
    with pytest.raises(OpDenied):
        call("views.render", {"view": bars}, ctx())
    assert call("views.render", {"view": bars}, top).output.valid


@pytest.mark.acceptance("ADR-0012/AC5")
def test_ac5_every_panel_of_the_workspace_follows_the_choice(browser):
    assert {s for t, s in browser.items() if t.startswith("ADR-0012")} == {"expected"}
