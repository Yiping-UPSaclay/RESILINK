"""Acceptance criteria of ADR-0014, step A1 (questions, methods, studies, results and plans), as executable tests."""

from __future__ import annotations

import json
import socket
from dataclasses import replace

import pytest
import yaml

from resilink.domain.vocab import Tier
from resilink.experiments import places
from resilink.io.results import ResultsStore
from resilink.ops import OpDenied, SideEffect, builtin, call, load_builtin_ops
from resilink.ops.recording import make_context
from resilink.plugin_api import DataNeed, Plan
from resilink.registry import get_registry
from resilink.studies import registers as register_module
from resilink.studies import service
from resilink.studies.case import MissingData, export_case
from resilink.studies.files import read_answer
from resilink.studies.model import keep_study

load_builtin_ops()
STATION = "gas.delivery_station:syn:D3"


def ask(op: str, payload: dict, tier: Tier = Tier.INTERNAL):
    return call(op, payload, make_context("human:test", tier=tier, autonomy=SideEffect.READ, record=False)).output


def changed(registry, method: str, **what):
    """A registered method with something of it replaced."""
    entry = registry.methods[method]
    return replace(entry, obj=replace(entry.obj, **what))


def fresh_registers() -> None:
    """The register of methods keeps what the cards said when it was read."""
    register_module._read.cache_clear()


@pytest.fixture(scope="module")
def study(release, tmp_path_factory):
    """A small study kept on this computer, computed: *do nothing* and the installed method."""
    path = tmp_path_factory.mktemp("study") / "mine.yaml"
    path.write_text(yaml.safe_dump({
        "id": "acceptance", "title": "What to protect here?", "question": "what_to_protect", "limits": {"max_actions": 3},
        "answers": [{"method": "most_affected_first"}],
        "simulation": {"schema": 2, "experiment": "acceptance_study", "release": release.manifest.release_id,
                       "design": {"sampler": "nested_mc", "outer": 3, "inner": 6, "seed": 11, "workers": 1},
                       "components": {"dependency": {"model": "proximity_softmax",
                                                     "params": {"rules": "configs/dependencies/synthetic_v1.yaml"}}},
                       "outputs": {"keep_traces": 0, "tier": "internal"}}}), encoding="utf-8")
    kept = keep_study(path)
    service.compute(kept)
    return kept


@pytest.mark.acceptance("ADR-0014/AC1")
def test_ac1_a_plan_from_a_file_is_checked_judged_and_compared(study, tmp_path):
    case = export_case(study, tmp_path / "case", restricted=False)  # what a colleague gets, in any language
    assert {"README.md", "case.json", "plan.csv", "nodes.csv", "failures.csv", "people.csv"} <= {p.name for p in (tmp_path / "case").iterdir()}
    plan = tmp_path / "case" / "plan.csv"
    assert plan.read_text(encoding="utf-8") == "action,asset,hours\n"
    plan.write_text(f"action;asset;hours\nprotect;{STATION};\nadd_backup;telecom.mobile_site:syn:S01;8,5\n", encoding="utf-8")
    answer = service.add_answer(study, read_answer(plan).answer, title="By a colleague", case_id=case.case_id)

    seen = ask("studies.compare", {"study_id": study.id})
    row = next(r for r in seen.answers if r["answer_id"] == answer.id)
    assert (row["title"], row["actions"], row["way"]) == ("By a colleague", 2, "by file")
    nothing = seen.answers[0]
    assert (nothing["method"], seen.against) == ("do_nothing", "Do nothing")
    assert row["change"]["value"] == pytest.approx(row["loss"]["value"] - nothing["loss"]["value"], rel=1e-6)
    assert row["change"]["value"] < 0 and row["change"]["share"] < 0

    for text, says in [("protect,nowhere,", "not in"), ("protect,a,\nprotect,b,\nprotect,c,\nprotect,d,", "not in|allows 3"),
                       (f"add_backup,{STATION},4", "relies on no other system")]:
        plan.write_text(f"action,asset,hours\n{text}\n", encoding="utf-8")
        with pytest.raises(service.Refused, match=says):
            service.add_answer(study, read_answer(plan).answer)
    with pytest.raises(service.Refused, match="Export it again"):
        service.add_answer(study, Plan(), case_id="case-of-yesterday")


@pytest.mark.acceptance("ADR-0014/AC2")
def test_ac2_every_plan_meets_the_same_disasters_and_an_empty_one_changes_nothing(study):
    empty = service.add_answer(study, Plan(), title="Nothing, by file")
    found = {r["answer_id"]: r for r in ask("studies.compare", {"study_id": study.id}).answers}
    assert found[empty.id]["run_id"] == found["do_nothing"]["run_id"]
    assert found[empty.id]["loss"] == found["do_nothing"]["loss"] and found[empty.id]["change"]["value"] == 0

    store = ResultsStore()
    planned = next(r for r in found.values() if r["method"] == "most_affected_first")
    worlds = [store.read(r, "sample_losses").set_index(["scenario_id", "o", "i", "sector"])["loss_total"]
              for r in (found["do_nothing"]["run_id"], planned["run_id"])]
    assert worlds[0].index.equals(worlds[1].index)
    assert (worlds[1] <= worlds[0] + 1e-9).all(), "world by world, protecting never costs service"
    assert (worlds[1] == worlds[0]).any() and (worlds[1] < worlds[0]).any()

    # by place, what the plan avoids adds up to the change
    system, year = "gas", places.YEAR
    spared = places.results_by_place(planned["run_id"], year, system).places["avoided_people_hours"].sum()
    change = next(r for r in ask("studies.compare", {"study_id": study.id, "system": system}).answers
                  if r["answer_id"] == planned["answer_id"])["change"]
    assert spared == pytest.approx(-change["value"], rel=1e-5) and spared > 0
    whole = next(r for r in ask("studies.compare", {"study_id": study.id}).answers if r["answer_id"] == planned["answer_id"])["change"]
    parts = {s: ask("studies.compare", {"study_id": study.id, "system": s}).answers for s in ("elec", "gas", "telecom")}
    by = {s: next(r["change"]["value"] for r in rows if r["answer_id"] == planned["answer_id"]) for s, rows in parts.items()}
    assert whole["most_in"] == min(by, key=by.get) and whole["value"] == pytest.approx(sum(by.values()))
    avoided = ask("experiments.run_scenarios", {"run_id": planned["run_id"]}).avoided
    assert avoided[year][system] == pytest.approx({"value": -change["value"], "p05": -change["p95"], "p95": -change["p05"]})
    assert set(avoided) == {year, *(s["scenario_id"] for s in places.run_scenarios(planned["run_id"])["scenarios"])}


@pytest.mark.acceptance("ADR-0014/AC3")
def test_ac3_a_method_without_its_data_is_refused_before_any_computation(study, monkeypatch):
    registry = get_registry()
    asked = []
    card = registry.method("most_affected_first").card.model_copy(update={"requires": (
        DataNeed(what="Capacity of the power lines", table="edges", columns={"capacity_mw": "MW"}),)})
    monkeypatch.setitem(registry.methods, "most_affected_first",
                        changed(registry, "most_affected_first", card=card, solve=lambda case, params: asked.append(case)))
    monkeypatch.setattr(service, "run_experiment", lambda *a, **k: asked.append(a))
    fresh_registers()
    with pytest.raises(MissingData, match=r"Capacity of the power lines \(edges: capacity_mw, MW\)"):
        service.compute(study)
    assert not asked, "nothing was simulated, no method was asked"
    monkeypatch.undo()
    fresh_registers()

    planned = ask("methods.get", {"method_id": "robust_planning", "release": study.release_id})
    assert {n["what"] for n in planned.needs if n["here"] is False} >= {"Capacity of the power lines", "Power demand at each substation"}


@pytest.mark.acceptance("ADR-0014/AC4")
def test_ac4_a_plan_for_a_real_territory_never_names_its_assets(study, monkeypatch):
    plan = next(a for a in service.answers_of(study) if a.kind == "plan" and a.actions)
    payload = {"study_id": study.id, "answer_id": plan.id}
    assert ask("studies.answer", payload, Tier.PUBLIC).actions, "synthetic: public"
    for module in (service, builtin):  # this territory is now a real one
        monkeypatch.setattr(module, "SYNTHETIC_TERRITORIES", set())
    named = {a["asset"] for a in service.content_of(study, plan)["plan"]["actions"]}
    for tier in (Tier.PUBLIC, Tier.INTERNAL):
        with pytest.raises(OpDenied, match="restricted"):
            ask("studies.answer", payload, tier)
    with pytest.raises(OpDenied, match="internal"):
        ask("studies.compare", {"study_id": study.id}, Tier.PUBLIC)
    where = {"run_id": plan.run_id, "scenario_id": "flood_rp100", "system": "gas"}
    for op in ("experiments.results_map", "experiments.results_by_place"):  # a 200 m square points at what was protected
        with pytest.raises(OpDenied, match="200 m square"):
            ask(op, where | {"level": "cell"})
        assert ask(op, {**where, "run_id": service.get_answer(study, "do_nothing").run_id, "level": "cell"}).affected
    assert ask("experiments.run_scenarios", {"run_id": plan.run_id}).levels == ["commune"]
    with pytest.raises(OpDenied, match="chosen assets"):  # trying assets one by one would rank them
        call("studies.evaluate_plan", {"study_id": study.id, "title": "One asset", "actions": [{"action": "protect", "asset": STATION}]},
             make_context("agent:test", tier=Tier.INTERNAL, autonomy=SideEffect.COMPUTE, record=False))
    served = [ask("studies.compare", {"study_id": study.id}), ask("objects.get", {"type": "result", "id": f"{study.id}/{plan.id}"}),
              ask("objects.get", {"type": "run", "id": plan.run_id}), ask("experiments.list_runs", {}),
              ask("experiments.run_scenarios", {"run_id": plan.run_id}),
              ask("experiments.results_map", {"run_id": plan.run_id, "scenario_id": "flood_rp100", "system": "gas"})]
    text = "".join(json.dumps(x.model_dump(mode="json")) for x in served)
    assert named and not [a for a in named if a in text]
    assert "avoided_people_hours" in text, "its effect by place is there"
    assert served[4].plan["study"] == study.id and served[4].against, "and the way back to its study"


@pytest.mark.acceptance("ADR-0014/AC5")
def test_ac5_a_study_is_computed_again_without_any_method_or_language_model(study, monkeypatch):
    def never(*_a, **_k):
        raise AssertionError("asked while reproducing")

    registry = get_registry()
    for m in list(registry.methods):
        monkeypatch.setitem(registry.methods, m, changed(registry, m, solve=never))
    monkeypatch.setattr(socket.socket, "connect", never)
    found = service.reproduce(study)
    assert len(found) >= 2 and all(found.values()), found


@pytest.mark.acceptance("ADR-0014/AC6")
def test_ac6_from_a_study_to_the_paper_behind_a_method_in_a_real_browser(browser):
    mine = {t: s for t, s in browser.items() if t.startswith("ADR-0014")}
    assert len(mine) >= 3 and mine == dict.fromkeys(mine, "expected")
