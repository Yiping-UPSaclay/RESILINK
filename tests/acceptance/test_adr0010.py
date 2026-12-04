"""Acceptance criteria of ADR-0010 (ontology-first lab UI, UI v2), as executable tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from resilink.domain.vocab import Tier
from resilink.io.hashing import canonical_json
from resilink.io.paths import load_yaml
from resilink.ops import OpDenied, SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context

load_builtin_ops()
SYN = "synthetic-2026.11.0"
HOME = str(Path(__file__).resolve().parents[2] / "apps" / "streamlit" / "Home.py")


def _ctx(tier: Tier = Tier.INTERNAL, data: Path | None = None):
    return make_context("human:test", tier=tier, autonomy=SideEffect.ADMIN, data=data, record=False)


@pytest.fixture
def every_kind(small_run, data_dir):
    """The session's data with one object of every type: the synthetic release and a run (small_run), a benchmark
    score of that run and a proposal; documents, evidence, rules, assumptions and sources come from git."""
    d = data_dir / "benchmarks" / "adr0010_event"
    d.mkdir(parents=True, exist_ok=True)
    score = d / f"{small_run.run_id}.json"
    score.write_text(canonical_json({"benchmark": "adr0010_event", "release_id": SYN, "run_id": small_run.run_id,
                                     "computed_at": "2026-12-04T00:00:00+00:00", "truth": {"observed": 1},
                                     "scenarios": {}}), encoding="utf-8")
    agent = make_context("agent:analyst", tier=Tier.INTERNAL, autonomy=SideEffect.PROPOSE, record=False)
    call("findings.propose", {"statement": "a finding to review", "value_refs": [{"run_id": small_run.run_id}],
                              "run_ids": [small_run.run_id], "release_id": SYN}, agent)
    yield small_run
    score.unlink()


@pytest.mark.acceptance("ADR-0010/AC1")
def test_ac1_every_object_type_opens_and_every_link_resolves(every_kind):
    ctx = _ctx()
    onto = call("objects.types", {}, ctx).output
    exercised: set[tuple[str, str]] = set()
    for t in onto.types:
        release = SYN  # for release-scoped types their release; for the others, where their links reach assets
        found = call("objects.search", {"type": t["id"], "release": release, "limit": 3}, ctx).output
        assert found.total > 0, f"no {t['id']} object to open"
        for item in found.objects:
            obj = call("objects.get", {"type": t["id"], "id": item["id"], "release": release}, ctx).output
            assert obj.id == item["id"] and obj.title and set(obj.properties) == set(t["properties"])
            for link in obj.links:
                if link.get("hidden"):
                    continue
                out = call("objects.links", {"type": t["id"], "id": item["id"], "release": release,
                                             "link": link["link"], "direction": link["direction"]}, ctx).output
                assert out.total == link["count"] and out.target_type == link["target_type"]
                exercised.add((link["link"], link["direction"]))
    declared = {(lk["id"], d) for lk in onto.links for d in ("forward", "reverse")}
    assert exercised == declared, f"links never resolved: {sorted(declared - exercised)}"


@pytest.mark.acceptance("ADR-0010/AC2")
def test_ac2_explorer_objects_open_and_their_links_open_too(every_kind):
    at = AppTest.from_file(HOME, default_timeout=120).run()
    assert not at.exception, at.exception
    at.switch_page("views/explorer.py").run()
    assert not at.exception, at.exception
    at.selectbox(key="explorer-type").set_value("rule").run()
    table = at.dataframe[0].value
    first = table["id"].iloc[0]
    at.session_state["object"] = {"type": "rule", "id": first, "release": None}  # what Open does
    at.switch_page("views/object.py").run()
    assert not at.exception, at.exception
    assert at.title[0].value == table["title"].iloc[0]
    linked = next(d.value for d in at.dataframe if "id" in d.value and d.value["id"].astype(str).str.startswith(
        "A-").all() and len(d.value))  # the rule's assumptions tab
    at.session_state["object"] = {"type": "assumption", "id": linked["id"].iloc[0], "release": None}
    at.switch_page("views/object.py").run()
    assert not at.exception, at.exception
    assert any(f"`{linked['id'].iloc[0]}`" in c.value for c in at.caption)


@pytest.mark.acceptance("ADR-0010/AC3")
def test_ac3_lineage_reaches_sources_and_documents(every_kind, tmp_path):
    from resilink.io.release import publish_release
    from resilink.synthetic import ensure_synthetic_release

    ctx = _ctx()
    run = call("lineage.graph", {"type": "run", "id": every_kind.run_id}, ctx).output
    up = {(n["type"], n["id"]) for n in run.nodes if n["side"] == "upstream"}
    assert ("release", SYN) in up
    assert ("benchmark_score", f"adr0010_event/{every_kind.run_id}") in {(n["type"], n["id"]) for n in run.nodes
                                                                          if n["side"] == "downstream"}
    # a release built from registered sources: its manifest's snapshots link it to them
    nodes = ensure_synthetic_release().read("nodes")
    publish_release("lineage-2026.12.0", {"nodes": (nodes, "internal")}, territory={"id": "lineage"},
                    snapshots=[{"id": "arcep.sites@20261126T132153Z#0aa1fe4fa523", "source": "arcep.sites"},
                               {"id": "rte.postes@20261126T132153Z#000000000000", "source": "rte.postes"}],
                    qa={"status": "pass"}, root=tmp_path)
    rel = call("lineage.graph", {"type": "release", "id": "lineage-2026.12.0"}, _ctx(data=tmp_path)).output
    assert {n["id"] for n in rel.nodes if n["type"] == "source"} == {"arcep.sites", "rte.postes"}
    rule = call("lineage.graph", {"type": "rule", "id": "R-TEL-01"}, ctx).output
    docs = {n["id"] for n in rule.nodes if n["type"] == "document"}
    assert {"an.qe16-4356", "igedd.network-vulnerability-2013"} <= docs  # the evidence behind its backup prior


@pytest.mark.acceptance("ADR-0010/AC4")
def test_ac4_asset_objects_of_a_real_territory_need_internal_clearance(tmp_path):
    from resilink.io.release import publish_release
    from resilink.synthetic import ensure_synthetic_release

    syn = ensure_synthetic_release()
    publish_release("realland-2026.12.0", {"nodes": (syn.read("nodes"), "internal")}, territory={"id": "realland"},
                    qa={"status": "pass"}, root=tmp_path)
    public, internal = _ctx(Tier.PUBLIC, tmp_path), _ctx(Tier.INTERNAL, tmp_path)
    with pytest.raises(OpDenied):
        call("objects.search", {"type": "asset", "release": "realland-2026.12.0"}, public)
    rid = call("objects.search", {"type": "asset", "release": "realland-2026.12.0", "limit": 1},
               internal).output.objects[0]["id"]
    with pytest.raises(OpDenied):
        call("objects.get", {"type": "asset", "id": rid, "release": "realland-2026.12.0"}, public)
    assert call("objects.search", {"type": "asset", "release": SYN, "limit": 1}, _ctx(Tier.PUBLIC)).output.total
    # no object type is bound to a restricted table (asset-level vulnerability results, ADR-0005)
    tables = load_yaml("configs/layers.yaml")["tables"]
    for t in call("objects.types", {}, public).output.types:
        assert t["tier"] != "restricted"
    bound = {v["source"].get("table") for v in load_yaml("knowledge/ontology.yaml")["object_types"].values()}
    assert all(tables[b]["tier"] != "restricted" for b in bound if b)
