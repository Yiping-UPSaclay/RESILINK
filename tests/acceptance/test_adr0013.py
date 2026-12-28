"""Acceptance criteria of ADR-0013 (what a run says, on the map), as executable tests."""

from __future__ import annotations

import json
import shutil

import pandas as pd
import pytest

from resilink.domain.config import ExperimentConfig
from resilink.domain.vocab import Tier
from resilink.experiments import places
from resilink.experiments.runner import run_experiment
from resilink.io.results import ResultsStore
from resilink.ops import OpDenied, SideEffect, builtin, call, load_builtin_ops
from resilink.ops.recording import make_context

load_builtin_ops()
SCENARIOS, BY_PLACE, MAP = "experiments.run_scenarios", "experiments.results_by_place", "experiments.results_map"


def ctx(tier: Tier = Tier.INTERNAL, record: bool = False):
    return make_context("human:test", tier=tier, autonomy=SideEffect.READ, record=record)


def ask(op: str, run_id: str, tier: Tier = Tier.INTERNAL, **payload):
    return call(op, {"run_id": run_id} | payload, ctx(tier)).output


@pytest.mark.acceptance("ADR-0013/AC1")
def test_ac1_what_the_map_shows_adds_up_to_the_stored_results(small_run):
    run = small_run.run_id
    stored = ResultsStore().read(run, "metrics").set_index(["metric", "scenario_id", "sector"])["value"]
    about = ask(SCENARIOS, run)
    assert [s["title"] for s in about.scenarios] == ["River flood, 10 years", "River flood, 100 years", "River flood, 1,000 years"]
    assert about.year is not None
    shown = [("mean_loss", s["scenario_id"], s["loss"]) for s in about.scenarios] + [("eal", places.YEAR, about.year)]
    for metric, scenario, loss in shown:
        for system in about.systems:
            value = stored[metric, scenario, system]
            assert loss[system]["value"] == value
            for level in places.LEVELS:
                found = ask(BY_PLACE, run, scenario_id=scenario, system=system, level=level, limit=200)
                assert found.total_people_hours == pytest.approx(value, rel=1e-6, abs=1e-5)
                drawn = ask(MAP, run, scenario_id=scenario, system=system, level=level)
                on_map = sum(f["properties"]["people_hours"] for f in drawn.features["features"])
                assert len(drawn.features["features"]) == found.affected
                assert on_map == pytest.approx(value, rel=1e-3, abs=1e-5)  # four significant digits each


@pytest.mark.acceptance("ADR-0013/AC2")
def test_ac2_a_year_that_does_not_add_up_is_not_shown(small_run, tmp_path, data_dir):
    """A run whose stored annual loss is not what its scenarios give (another model, another convention)."""
    data = tmp_path / "data"
    shutil.copytree(data_dir / "releases", data / "releases")
    shutil.copytree(data_dir / "results" / small_run.run_id, data / "results" / small_run.run_id)
    metrics = data / "results" / small_run.run_id / "metrics.parquet"
    df = pd.read_parquet(metrics)
    df.loc[df["metric"] == "eal", "value"] *= 1.01
    df.to_parquet(metrics)
    c = make_context("human:test", autonomy=SideEffect.READ, data=data, record=False)
    assert call(SCENARIOS, {"run_id": small_run.run_id}, c).output.year is None
    with pytest.raises(ValueError, match="no yearly view"):
        call(BY_PLACE, {"run_id": small_run.run_id, "system": "elec"}, c)
    assert call(BY_PLACE, {"run_id": small_run.run_id, "system": "elec", "scenario_id": "flood_rp100"}, c).output.places


@pytest.mark.acceptance("ADR-0013/AC3")
def test_ac3_results_keep_their_clearance(small_run, small_cfg, monkeypatch):
    asked = [(SCENARIOS, {}), (BY_PLACE, {"system": "elec"}), (MAP, {"system": "elec"})]
    cfg = small_cfg.model_dump(mode="json", by_alias=True)
    cfg |= {"experiment": "kept_results", "outputs": {"keep_traces": 0, "tier": "restricted"}}
    cfg["design"] |= {"outer": 1, "inner": 2}
    kept = run_experiment(ExperimentConfig.model_validate(cfg))
    for op, payload in asked:
        assert ask(op, small_run.run_id, Tier.PUBLIC, **payload)  # the synthetic territory is public
        with pytest.raises(OpDenied):
            ask(op, kept.run_id, **payload)
    monkeypatch.setattr(builtin, "SYNTHETIC_TERRITORIES", set())  # as if it were a real territory
    for op, payload in asked:
        assert ask(op, small_run.run_id, **payload)
        with pytest.raises(OpDenied):
            ask(op, small_run.run_id, Tier.PUBLIC, **payload)
    drawn = json.dumps(ask(MAP, small_run.run_id, system="elec", level="cell").model_dump())
    assert ":syn:" not in drawn, "places only, never an asset"


@pytest.mark.acceptance("ADR-0013/AC4")
def test_ac4_the_bar_the_map_and_the_panel_show_the_same_result(browser):
    mine = {t: s for t, s in browser.items() if t.startswith("ADR-0013")}
    assert len(mine) == 3 and set(mine.values()) == {"expected"}


def test_drawings_are_logged_without_their_shapes(small_run, tmp_path, data_dir):
    c = ctx(record=True)
    answer = call(MAP, {"run_id": small_run.run_id, "system": "elec"}, c)
    kept = c.extras["knowledge"].get_call(answer.call_id)
    assert kept == {"op": MAP, "output": {}} and answer.output.affected
