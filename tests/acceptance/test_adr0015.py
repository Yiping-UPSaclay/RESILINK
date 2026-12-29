"""Acceptance criteria of ADR-0015 (studies, methods and answers added from the workspace), as executable tests."""

from __future__ import annotations

import time
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from resilink.domain.vocab import Tier
from resilink.io.paths import repo_root
from resilink.ops import REGISTRY, OpDenied, SideEffect, call
from resilink.ops.recording import make_context
from resilink.studies.model import keep_text
from resilink_web.server import ACTIONS, LONG, create_app

BASE = "http://127.0.0.1:8600"
PAGE = {"Origin": BASE}  # what a browser says of a request made by the lab's own page
SYN = "synthetic-2026.11.0"
PLAN = "action;asset;hours\nprotect;gas.delivery_station:syn:D3;\nadd_backup;telecom.mobile_site:syn:S01;8,5\n"
START = """{id: small, title: A small study, question: what_to_protect, limits: {max_actions: 3}, simulation: {schema: 2, experiment: small,
  release: synthetic-2026.11.0, design: {outer: 3, inner: 6, seed: 11, workers: 1}, outputs: {keep_traces: 0, tier: internal},
  components: {dependency: {model: proximity_softmax, params: {rules: configs/dependencies/synthetic_v1.yaml}}}}}"""
DRAFT = {"question_id": "what_to_protect", "start_from": "small", "max_actions": 3,
         "scenarios": ["flood_rp100", "flood_rp1000"], "methods": ["most_affected_first"], "title": "My study"}


class Lab:
    """The web API over a data folder of its own, as a page calls it."""

    def __init__(self, client: TestClient, data: Path) -> None:
        self.client, self.data = client, data

    def op(self, name: str, payload: dict, **headers):
        return self.client.post(f"/api/v1/ops/{name}", json=payload, headers=PAGE | headers)

    def read(self, name: str, payload: dict) -> dict:
        answer = self.op(name, payload)
        assert answer.status_code == 200, answer.text
        return answer.json()["output"]

    def job(self, op: str, payload: dict) -> dict:
        """A long computation, followed until it ends."""
        asked = self.client.post(f"/api/v1/jobs/{op}", json=payload, headers=PAGE)
        assert asked.status_code == 202, asked.text
        until = time.monotonic() + 120
        while time.monotonic() < until:
            job = next(j for j in self.client.get("/api/v1/jobs").json()["jobs"] if j["job_id"] == asked.json()["job_id"])
            if job["state"] != "running":
                return job
            time.sleep(0.1)
        raise AssertionError("the computation did not end")


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    data = tmp_path_factory.mktemp("lab")
    with TestClient(create_app(data=data), base_url=BASE) as client:
        client.get("/api/v1/session")  # a lab without data gets the synthetic territory
        keep_text(START, data)
        yield Lab(client, data)


@pytest.fixture(scope="module")
def mine(lab):
    """A study added from the form, and computed."""
    study = lab.read("studies.create", DRAFT)["study_id"]
    before = lab.read("studies.compare", {"study_id": study})
    assert before["origin"] == "this computer" and before["waiting"]["answers"] == ["Do nothing", "Most affected first"]
    assert lab.job("studies.compute", {"study_id": study})["state"] == "done"
    return study


@pytest.mark.acceptance("ADR-0015/AC1")
def test_ac1_a_study_added_from_the_form_is_computed_and_compared(lab, mine):
    seen = lab.read("studies.compare", {"study_id": mine})
    assert seen["title"] == "My study" and seen["waiting"] is None and seen["limits"] == {"max_actions": 3}
    assert [s["scenario_id"] for s in seen["scenarios"]] == ["annual", "flood_rp100", "flood_rp1000"]
    nothing, first = seen["answers"]
    assert nothing["method"] == "do_nothing" and first["change"]["value"] < 0 and first["change"]["clear"]
    asked = next(q for q in lab.read("studies.questions", {})["questions"] if q["question_id"] == "what_to_protect")
    assert mine in {s["study_id"] for s in asked["studies"]}

    # the same study written by hand gives the same figures: the form adds nothing of its own
    from resilink.studies import service

    text = (lab.data / "studies" / mine / "study.yaml").read_text(encoding="utf-8").replace("id: my_study", "id: by_hand_study")
    copy = keep_text(text, lab.data)
    assert [a["loss"] for a in service.compare(copy)["answers"]][:1] == [nothing["loss"]]


@pytest.mark.acceptance("ADR-0015/AC2")
def test_ac2_a_method_is_added_offered_and_its_file_judged(lab, mine):
    paper = {"title": "Hardening against the worst case", "authors": ["Ada Lovelace"], "year": 2024, "doi": "10.1016/j.x.2024.1"}
    made = lab.read("methods.create", {"title": "Robust hardening", "questions": ["what_to_protect"], "gives": "plan", "paper": paper,
                                       "summary": "Chooses assets against the worst case.", "needs": ["edges.capacity_mw", "people.people"]})
    seen = lab.read("methods.get", {"method_id": made["method_id"], "release": SYN})
    assert (seen["way"], seen["maturity"], seen["origin"]) == ("by file", "experimental", "this computer")
    assert {n["what"]: n["here"] for n in seen["needs"]} == {"Capacity of the power lines": False, "People served by each asset": True}
    assert {c["state"] for c in seen["validation"]} <= {"not yet", "not applicable"}, "nothing is validated by being added"
    offered = lab.read("studies.choices", {"question_id": "what_to_protect"})["methods"][SYN]
    assert next(m for m in offered if m["method_id"] == made["method_id"])["why"].startswith("Its answer comes as a file")
    assert offered[0]["can"], "what the lab can compute comes first"

    upload = {"study_id": mine, "file_name": "my plan.csv", "text": PLAN, "method_id": made["method_id"]}
    job = lab.job("studies.add_answer", upload)
    assert job["state"] == "done", job["problem"]
    answer = next(a for a in lab.read("studies.compare", {"study_id": mine})["answers"] if a["answer_id"] == job["output"]["answer_id"])
    assert (answer["title"], answer["method_title"], answer["actions"]) == ("my plan", "Robust hardening", 2)
    assert answer["change"]["value"] < 0 and "Capacity of the power lines" in answer["notes"][0]

    wrong = lab.job("studies.add_answer", upload | {"text": "action,asset\nprotect,nowhere\n"})
    assert wrong["state"] == "failed" and "nowhere" in wrong["problem"]
    assert len(lab.read("studies.compare", {"study_id": mine})["answers"]) == 3, "a wrong file leaves nothing behind"


@pytest.mark.acceptance("ADR-0015/AC3")
def test_ac3_only_a_person_at_the_lab_s_own_page_can_add(lab, mine):
    writes = {*ACTIONS, *LONG}
    assert writes == {"studies.create", "methods.create", "studies.add_answer", "studies.compute"}
    for name in ("studies.create", "methods.create", "studies.add_answer"):
        assert REGISTRY.get(name).side_effect == SideEffect.ADMIN, "humans only: never given to an agent or an MCP client"
        agent = make_context("agent:copilot", tier=Tier.INTERNAL, autonomy=SideEffect.ADMIN, data=lab.data, record=False)
        with pytest.raises(OpDenied, match="humans only"):
            call(name, DRAFT if name == "studies.create" else
                 {"study_id": mine, "file_name": "p.csv", "text": PLAN} if name == "studies.add_answer" else
                 {"title": "A method", "questions": ["what_to_protect"], "gives": "plan", "summary": "Chooses assets."}, agent)
    for path, body in [("ops/studies.create", DRAFT), ("jobs/studies.compute", {"study_id": mine})]:
        for headers in ({}, {"Origin": "https://example.org"}, PAGE | {"X-Resilink-Clearance": "public"},
                        PAGE | {"X-Resilink-Clearance": "restricted"}):  # {}: it does not say which page it comes from
            assert lab.client.post(f"/api/v1/{path}", json=body, headers=headers).status_code == 403, headers
    for name in ("proposals.decide", "findings.propose", "experiments.submit"):
        assert lab.op(name, {}).status_code == 404
        assert lab.client.post(f"/api/v1/jobs/{name}", json={}, headers=PAGE).status_code == 404

    upload = {"study_id": mine, "file_name": "plan.csv", "text": PLAN}
    assert lab.job("studies.add_answer", upload)["state"] == "done"
    with duckdb.connect(str(lab.data / "knowledge" / "knowledge.duckdb")) as con:
        calls = con.execute("SELECT op, principal, input_json FROM op_calls WHERE op IN ('studies.create', 'studies.compute', "
                            "'studies.add_answer')").fetchall()
    assert {op for op, _, _ in calls} == {"studies.create", "studies.compute", "studies.add_answer"}, "every use is recorded (I6)"
    assert all(who.startswith("human:") for _, who, _ in calls)
    assert {given for op, _, given in calls if op == "studies.add_answer"} == {"{}"}, "a plan names assets: the log keeps its hash"


@pytest.mark.acceptance("ADR-0015/AC4")
def test_ac4_what_is_added_stays_on_this_computer(lab, mine):
    root = repo_root()
    before = {p: p.stat().st_mtime_ns for d in ("configs", "knowledge") for p in (root / d).rglob("*") if p.is_file()}
    releases = {p: p.stat().st_mtime_ns for p in (lab.data / "releases").rglob("*") if p.is_file()}
    study = lab.read("studies.create", DRAFT | {"title": "../../outside"})["study_id"]
    method = lab.read("methods.create", {"title": "..\\..\\outside", "questions": ["how_failures_spread"], "gives": "finding",
                                         "summary": "Explains how failures spread."})["method_id"]
    assert (lab.data / "studies" / study / "study.yaml").is_file() and (lab.data / "methods" / f"{method}.yaml").is_file()
    assert before == {p: p.stat().st_mtime_ns for p in before} and releases == {p: p.stat().st_mtime_ns for p in releases}
    assert not (lab.data / "outside.yaml").exists() and not list(lab.data.parent.glob("outside*"))


@pytest.mark.acceptance("ADR-0015/AC5")
def test_ac5_a_computation_runs_alone_and_can_be_stopped(lab):
    study = lab.read("studies.create", DRAFT | {"title": "To stop"})["study_id"]
    asked = lab.client.post("/api/v1/jobs/studies.compute", json={"study_id": study}, headers=PAGE).json()
    again = lab.client.post("/api/v1/jobs/studies.compute", json={"study_id": study}, headers=PAGE)
    assert again.status_code == 409 and "already computing" in again.json()["detail"]
    stopped = lab.client.post(f"/api/v1/jobs/{asked['job_id']}/stop", headers=PAGE).json()
    assert stopped["state"] == "stopped"
    assert lab.read("studies.compare", {"study_id": study})["waiting"]["answers"], "still to compute"
    assert lab.job("studies.compute", {"study_id": study})["state"] == "done", "and it can be asked again"


@pytest.mark.acceptance("ADR-0015/AC6")
def test_ac6_from_a_plus_to_a_computed_study_in_a_browser(browser):
    assert [s for t, s in browser.items() if t.startswith("ADR-0015")] == ["expected"] * 3
