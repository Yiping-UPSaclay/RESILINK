"""New studies and methods from a form (ADR-0015): names, what may be chosen, estimates, and what is refused, in words."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
import yaml
from pydantic import ValidationError

from resilink.domain.vocab import Tier
from resilink.experiments.runner import cpu_seconds, estimate, scenarios_of
from resilink.hazards.listing import offered, simulated, two_climates
from resilink.io.results import ResultsStore
from resilink.studies import new
from resilink.studies.files import parse_answer
from resilink.studies.new import MethodDraft, PaperDraft, StudyDraft
from resilink.studies.registers import registers

START = "synthetic_flood_protection"


def draft(**what) -> StudyDraft:
    return StudyDraft(**({"question_id": "what_to_protect", "start_from": START, "max_actions": 3} | what))


def method(**what) -> MethodDraft:
    return MethodDraft(**({"title": "A method", "questions": ["what_to_protect"], "gives": "plan",
                           "summary": "Chooses assets, one by one."} | what))


# ---------------------------------------------------------------------------------------------------- disasters
def fires() -> pd.DataFrame:
    return pd.DataFrame({"scenario_id": ["b", "a", "f"], "hazard": ["wildfire", "wildfire", "flood"], "set_id": ["effis_burnt_areas"] * 2 + ["r"],
                         "set_kind": ["event_catalogue"] * 2 + ["return_periods"], "area_ha": [5.0, 50.0, None], "return_period_y": [3.0, 3.0, 10.0]})


def test_the_list_of_disasters_is_the_one_the_hazard_model_simulates(small_cfg, release, net):
    from resilink.engine.compose import compose, instantiate
    from resilink.registry import get_registry

    live = instantiate(compose(small_cfg), release, net, get_registry().system_catalog().systems)
    assert scenarios_of(small_cfg) == [s.scenario_id for s in live.hazard.scenarios()]
    assert simulated("fire_footprints", {}, fires()) == ["a", "b"] and simulated("fire_footprints", {"min_area_ha": 10}, fires()) == ["a"]
    assert simulated("fire_footprints", {"scenarios": ["b"]}, fires()) == ["b"]
    assert list(offered("fire_footprints", {"scenarios": ["b"]}, fires())["scenario_id"]) == ["a", "b"], "a form still offers the others"
    assert offered("someone_elses_model", {}, fires()) is None


def test_two_climates_are_told_apart():
    river = pd.DataFrame({"set_id": ["tri2020_river", "tri2020_river", "tri2020_river_cc"]})
    assert two_climates(river) and not two_climates(river[:2]) and not two_climates(river[2:])


def test_a_long_scenario_counts_for_what_it_costs(tmp_path, small_cfg):
    """The estimate reads what each scenario took before: a rare flood can cost a hundred times a common one."""
    store = ResultsStore(tmp_path)
    folder = store.root / "run-1"
    folder.mkdir(parents=True)
    cfg = small_cfg.model_dump(mode="json", by_alias=True)
    (folder / "manifest.json").write_text(json.dumps({
        "run_id": "run-1", "config": cfg | {"design": cfg["design"] | {"workers": 2}}, "release_id": small_cfg.release, "cascade_simulations": 200,
        "elapsed_s": 101.0, "timings_by_scenario": {"flood_rp10": {"worlds": 100, "cpu_s_per_world": 0.01},
                                                    "flood_rp1000": {"worlds": 100, "cpu_s_per_world": 1.0}}}), encoding="utf-8")
    n = small_cfg.design.outer * small_cfg.design.inner
    assert cpu_seconds(small_cfg, ["flood_rp10"], store) == pytest.approx(n * 0.02)  # twice its worlds' own time, as before
    assert cpu_seconds(small_cfg, ["flood_rp1000"], store) == pytest.approx(n * 2.0)
    assert cpu_seconds(small_cfg, ["never_seen"], store) == pytest.approx(n * 1.01)
    assert estimate(small_cfg)["cascade_simulations"] == 3 * n


# ---------------------------------------------------------------------------------------------------- studies
@pytest.mark.parametrize(("title", "gives"), [
    ("Été: ma 1ère étude", "ete_ma_1ere_etude"), ("  Taken  ", "taken_2"), ("42", "study_42"), ("防護", "study"), ("CON", "study_con"),
    ("../../x", "x"), ("a" * 200, "a" * 48)])
def test_an_id_is_made_from_any_title(title, gives):
    assert new.slug(title, {"taken"}, "study") == gives


def test_a_study_keeps_the_simulation_it_starts_from(release, tmp_path):
    whole, held = new.study_text(draft(), None, Tier.INTERNAL)
    start = yaml.safe_load(Path(f"configs/studies/{START}.yaml").read_text(encoding="utf-8"))
    assert held["simulation"] == start["simulation"], "the same disasters: its runs are shared, not computed twice"
    assert "To share it, copy this file to configs/studies/" in whole
    _, fewer = new.study_text(draft(scenarios=["flood_rp1000", "flood_rp100"], title="Two floods"), None, Tier.INTERNAL)
    sim = fewer["simulation"]
    assert sim["components"]["hazard"]["params"]["scenarios"] == ["flood_rp100", "flood_rp1000"] and sim["experiment"] == "two_floods"
    assert sim["components"]["dependency"] == start["simulation"]["components"]["dependency"] and sim["design"] == start["simulation"]["design"]


@pytest.mark.parametrize(("change", "says"), [
    ({"max_actions": None}, "how many actions"), ({"question_id": "repair_order"}, "cannot judge this kind of plan"),
    ({"scenarios": ["flood_rp5"]}, "not among the disasters"), ({"start_from": "nothing"}, "no study"),
    ({"actions": ["repair"]}, "does not allow repair"), ({"methods": ["robust_planning"]}, "comes as a file"),
    ({"question_id": "who_loses_service", "max_actions": None, "methods": ["most_affected_first"]}, "does not answer")])
def test_a_draft_says_what_is_wrong_with_it(release, change, says):
    seen = new.preview_study(draft(**change), None, Tier.INTERNAL)
    assert says in seen["problem"] and seen["worlds"] == 0
    with pytest.raises(ValueError, match=says):
        new.study_text(draft(**change), None, Tier.INTERNAL)


def test_a_computer_without_a_territory_still_has_its_form(tmp_path):
    """Every study of the lab is listed, but only the territories that are here can be simulated."""
    from resilink.studies import service
    from resilink.synthetic import ensure_synthetic_release

    ensure_synthetic_release(tmp_path)
    assert [s.id for s in new.starts(tmp_path, Tier.INTERNAL)] == [START]
    waiting = service.to_compute(service.get_study("bdr_flood_protection", tmp_path))
    assert waiting is not None and waiting["problem"] == "The data bdr-2027.02.0 are not on this computer."


def test_a_study_is_named_after_its_question_and_disasters(release):
    one = new.preview_study(draft(scenarios=["flood_rp100"]), None, Tier.INTERNAL)
    assert one["problem"] == "" and one["title"].startswith("What should be protected, within a budget? River flood, 100 years, Synthetic")
    assert new.preview_study(draft(title="Mine"), None, Tier.INTERNAL)["title"] == "Mine"


# ---------------------------------------------------------------------------------------------------- methods
def test_a_method_of_this_computer_never_breaks_the_lab(tmp_path):
    lab = registers(tmp_path)
    m = new.create_method(method(title="Mine", needs=["edges.capacity_mw"], other_needs=["Travel times"]), tmp_path)
    reg = registers(tmp_path)
    assert reg.method(m.id).origin == "this computer" and reg.method(m.id).actions == ["add_backup", "protect"]
    assert [n.what for n in reg.method(m.id).needs] == ["Capacity of the power lines", "Travel times"]
    assert "mine" not in registers().methods, "another data folder does not see it"
    folder = tmp_path / "methods"
    kept = (folder / "mine.yaml").read_text(encoding="utf-8")
    (folder / "taken.yaml").write_text(kept.replace("id: mine", "id: do_nothing"), encoding="utf-8")  # shared since, under the same name
    (folder / "torn.yaml").write_text("method: {id: [", encoding="utf-8")
    (folder / "old.yaml").write_text(kept.replace("id: mine", "id: old").replace("what_to_protect", "a_question_no_more"), encoding="utf-8")
    reg = registers(tmp_path)
    assert set(reg.methods) == {*lab.methods, "mine"} and reg.method("do_nothing").origin == "lab"
    assert set(reg.left_out) == {"taken.yaml", "torn.yaml", "old.yaml"} and "already has" in reg.left_out["taken.yaml"]


def test_a_paper_is_kept_once(tmp_path):
    cited = {"title": "A paper about hardening", "authors": ["Ada Lovelace", " "], "year": 2024, "doi": "https://doi.org/10.1016/j.x.2024.1"}
    first = new.create_method(method(title="One", paper=cited), tmp_path)
    second = new.create_method(method(title="Two", paper=cited), tmp_path)
    assert first.paper == second.paper == "lovelace_2024" and registers(tmp_path).paper("lovelace_2024").short == "Lovelace, 2024"
    known = new.create_method(method(title="Three", paper=cited | {"doi": "doi: 10.1016/J.RESS.2021.108091"}), tmp_path)
    assert known.paper == "belle_2022", "the lab has this paper"
    for wrong in ({"doi": "see the web"}, {"authors": [" "]}, {"year": 20}):
        with pytest.raises(ValidationError):
            PaperDraft(**(cited | wrong))
    with pytest.raises(ValueError, match="finding"):
        new.create_method(method(title="Four", questions=["who_loses_service"]), tmp_path)


def test_a_spreadsheet_file_says_how_to_save_it():
    with pytest.raises(ValueError, match="save the sheet as CSV first"):
        parse_answer("plan.xlsx", "PK..")
