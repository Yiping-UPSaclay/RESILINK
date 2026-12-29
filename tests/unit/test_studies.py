"""Questions, methods, plans and their files (ADR-0014)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from resilink.engine.compose import compose, instantiate
from resilink.engine.plans import apply_plan
from resilink.methods.most_affected import most_affected_first
from resilink.plugin_api import Action, Case, Finding, Limits, Plan
from resilink.registry import get_registry
from resilink.studies.files import read_answer
from resilink.studies.model import AnswerSpec, StudyDefinition, defined_studies, with_settings
from resilink.studies.registers import registers


def small_case(limits: Limits, costs: list[dict] | None = None) -> Case:
    """Four assets, two floods. Expected direct loss of each one, by hand (weight x chance x people x hours):
    a = (0.1 x 0.5 + 0.02 x 1.0) x 100 x 10 = 70; b = 0.02 x 1.0 x 1000 x 4 = 80; c = 0.1 x 0.1 x 200 x 24 = 48;
    d serves nobody directly = 0."""
    tables = {
        "nodes": pd.DataFrame({"rid": list("abcd"), "class": ["small", "big", "small", "big"], "repair_median_h": [10.0, 4.0, 24.0, 48.0]}),
        "disruptions": pd.DataFrame({"scenario_id": ["often", "rare"], "weight": [0.1, 0.02]}),
        "failures": pd.DataFrame([("often", "a", 0.5), ("rare", "a", 1.0), ("rare", "b", 1.0), ("often", "c", 0.1), ("often", "d", 1.0)],
                                 columns=["scenario_id", "rid", "p_fail"]),
        "people": pd.DataFrame({"rid": list("abc"), "people": [100.0, 1000.0, 200.0]}),
        "costs": pd.DataFrame(costs or [], columns=["action", "class", "cost"]),
    }
    return Case("case-1", "what_to_protect", "r", ("protect",), limits, tables)


def chosen(case: Case) -> list[str]:
    return [a.asset for a in most_affected_first.solve(case, most_affected_first.params()).actions]


def test_most_affected_first_ranks_assets_as_by_hand():
    assert chosen(small_case(Limits(max_actions=2))) == ["b", "a"]
    assert chosen(small_case(Limits(max_actions=9))) == ["b", "a", "c"]  # never the one that serves nobody directly
    plan = most_affected_first.solve(small_case(Limits(max_actions=2)), most_affected_first.params())
    assert plan.objective is not None and plan.objective.value == pytest.approx(150.0)


def test_most_affected_first_spends_a_budget_where_it_counts_most():
    costs = [{"action": "protect", "class": "small", "cost": 1.0}, {"action": "protect", "class": "big", "cost": 3.0}]
    assert chosen(small_case(Limits(budget=3.0), costs)) == ["a", "c"]  # 70 and 48 for 1 each, before 80 for 3
    assert chosen(small_case(Limits(budget=5.0), costs)) == ["a", "c", "b"]


@pytest.fixture(scope="module")
def live(release, net, small_cfg):
    return instantiate(compose(small_cfg), release, net, get_registry().system_catalog().systems)


def test_a_plan_changes_no_random_draw(live, net):
    """The same disaster with and without the plan: only what the plan protects differs."""
    scenario = live.hazard.scenarios()[-1]
    im = live.hazard.intensity(scenario)
    p_node, p_edge = live.fragility.failure_probabilities(*im)
    target = str(net.rid[int(np.argmax(p_node))])
    dependent = str(live.dependency.table()["dependent_rid"].iloc[0])
    planned = apply_plan(live, net, Plan(actions=(Action(action="protect", asset=target),
                                                  Action(action="add_backup", asset=dependent, hours=5.0))))
    q_node, q_edge = planned.fragility.failure_probabilities(*im)
    others = np.arange(net.n) != net.index[target]
    assert q_node[net.index[target]] == 0 and (q_node[others] == p_node[others]).all() and (q_edge == p_edge).all()
    for seed in range(20):
        before = live.fragility.damage(np.random.default_rng(seed), p_node, p_edge)
        after = planned.fragility.damage(np.random.default_rng(seed), q_node, q_edge)
        assert after.node_ds[net.index[target]] == 0
        assert (before.node_ds[others] == after.node_ds[others]).all() and (before.edge_ds == after.edge_ds).all()
        d0, d1 = live.dependency.realise(np.random.default_rng(seed)), planned.dependency.realise(np.random.default_rng(seed))
        assert (d0.dep_i == d1.dep_i).all()
        assert d1.backup_h - d0.backup_h == pytest.approx(np.where(d0.dep_i == net.index[dependent], 5.0, 0.0))


def test_a_plan_names_known_assets_and_only_assets_hold_backup(live, net):
    with pytest.raises(ValueError, match="no asset or line 'nowhere'"):
        apply_plan(live, net, Plan(actions=(Action(action="protect", asset="nowhere"),)))
    with pytest.raises(ValueError, match="is a line"):
        apply_plan(live, net, Plan(actions=(Action(action="add_backup", asset=str(net.edge_rid[0]), hours=2),)))
    with pytest.raises(ValueError, match="twice"):
        Plan(actions=(Action(action="protect", asset="a"), Action(action="protect", asset="a")))


# ---------------------------------------------------------------------------------------------------- answers by file
def written(tmp_path: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding=encoding)
    return path


def test_a_plan_is_read_from_any_spreadsheet(tmp_path):
    want = Plan(actions=(Action(action="protect", asset="a"), Action(action="add_backup", asset="b", hours=2.5)))
    for name, text in {"en.csv": "action,asset,hours\nprotect,a,\nadd_backup,b,2.5\n",
                       "fr.csv": "\ufeffAction;Asset;Hours\nprotect;a;\n;;\nadd_backup;b;2,5\n",
                       "tab.csv": "asset\taction\thours\na\tprotect\t\nb\tadd_backup\t2.5\n"}.items():
        assert read_answer(written(tmp_path, name, text)).answer == want, name
    rich = read_answer(written(tmp_path, "p.json", '{"case_id": "case-9", "solve_s": 3, "actions": [{"action": "protect", "asset": "a"}],'
                                                   ' "objective": {"name": "Cost", "value": 7, "unit": "k€"}}'))
    assert (rich.case_id, rich.solve_s) == ("case-9", 3.0)
    assert isinstance(rich.answer, Plan) and rich.answer.objective is not None and rich.answer.objective.value == 7


def test_a_finding_is_read_from_a_table(tmp_path):
    f = read_answer(written(tmp_path, "worst_assets.csv", "asset,value\na,0.5\nb,0.25\n"), value_name="Rank", unit="").answer
    assert isinstance(f, Finding) and f.kind == "assets" and f.title == "worst assets" and f.rows[0]["value"] == 0.5
    curve = read_answer(written(tmp_path, "c.csv", "x;y;series\n1;0,5;power\n2;0,7;power\n"), title="Curve").answer
    assert isinstance(curve, Finding) and curve.kind == "curve" and curve.rows[1] == {"x": 2.0, "y": 0.7, "series": "power"}


@pytest.mark.parametrize(("text", "says"), [
    ("action,asset,hours\nprotect,a,\nremove,b,\n", "line 3"),
    ("action,asset,hours\nadd_backup,b,\n", "line 2: add_backup says for how many hours"),
    ("action,asset,hours\nadd_backup,b,soon\n", "line 2: hours must be a number, not 'soon'"),
    ("action,asset,note\nprotect,a,x\n", "not note"),
    ("name,score\na,1\n", "the first line must name its columns"),
    ("", "It has: none"),
])
def test_a_file_with_a_mistake_says_where(tmp_path, text, says):
    with pytest.raises(ValueError, match=says):
        read_answer(written(tmp_path, "bad.csv", text))


# ---------------------------------------------------------------------------------------------------- registers
def test_the_registers_agree_and_every_kept_study_can_be_read(release):
    reg = registers()
    assert set(reg.methods) >= {"lab_simulation", "do_nothing", "by_hand", "most_affected_first"}
    assert reg.method("most_affected_first").way == "installed"
    for p in reg.papers.values():
        assert p.parts and p.doi.startswith("10.")
    assert {s.id: s.problem for s in defined_studies()} == {s.id: "" for s in defined_studies()}


def test_a_study_says_what_is_wrong_with_it(small_cfg):
    good = {"id": "s", "title": "A study", "question": "what_to_protect", "simulation": small_cfg.model_dump(mode="json", by_alias=True),
            "limits": {"max_actions": 3}}
    StudyDefinition.model_validate(good)
    for change, says in [({"limits": {}}, "needs a limit"), ({"limits": {"budget": 5}}, "needs costs"),
                         ({"actions": ["repair"]}, "does not allow repair"), ({"question": "why"}, "why"), ({"id": "../s"}, "pattern"),
                         ({"question": "who_loses_service", "answers": [{"method": "most_affected_first"}]}, "does not answer|does not allow")]:
        with pytest.raises(ValueError, match=says):
            StudyDefinition.model_validate(good | change)


def test_settings_change_only_the_models_of_the_simulation(small_cfg):
    changed = with_settings(small_cfg, {"orchestrator": {"params": {"horizon_h": 24.0}}})
    assert changed.orchestrator.params["horizon_h"] == 24.0
    assert changed.design == small_cfg.design and changed.components == small_cfg.components
    with pytest.raises(ValueError, match="not design"):
        with_settings(small_cfg, {"design": {"seed": 1}})
    assert AnswerSpec().method == "lab_simulation"
