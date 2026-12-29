"""Operation Registry projections: CLI-style calls, agent loop (scripted fake model), MCP server."""

from __future__ import annotations

import asyncio

import pytest

from resilink.domain.vocab import Tier
from resilink.ops import REGISTRY, SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context
from resilink_ai.gateway import AgentSession
from resilink_ai.testing import FakeClient, last_tool_results

load_builtin_ops()


@pytest.fixture()
def human():
    return make_context("human:test", tier=Tier.INTERNAL, autonomy=SideEffect.ADMIN)


def test_ops_roundtrip_and_explanation(small_run, human):
    m = call("experiments.metrics", {"run_id": small_run.run_id, "metric": "eal", "sector": "all"}, human)
    assert m.call_id.startswith("call-") and m.output.rows[0]["value"] > 0
    top = call("experiments.top_assets", {"run_id": small_run.run_id, "scenario_id": "flood_rp100", "layer": "telecom"}, human)
    assert top.output.assets and top.output.assets[0]["p_down"] >= top.output.assets[-1]["p_down"]
    rid = top.output.assets[0]["rid"]
    ex = call("experiments.trace_explain", {"run_id": small_run.run_id, "scenario_id": "flood_rp100", "rid": rid}, human)
    assert ex.output.steps[0]["rid"] == rid


def test_findings_need_human_approval(small_run, human):
    agent = make_context("agent:analyst", tier=Tier.INTERNAL, autonomy=SideEffect.PROPOSE)
    p = call("findings.propose", {"statement": "EAL is positive", "value_refs": [{"run_id": small_run.run_id, "table": "metrics"}],
                                  "run_ids": [small_run.run_id], "release_id": "synthetic-2026.11.0"}, agent)
    assert p.output.status == "proposed"
    d = call("proposals.decide", {"proposal_id": p.output.proposal_id, "approve": True}, human)
    assert d.output.status == "approved"
    assert len(human.extras["knowledge"].findings()) >= 1


def test_views_render_validates_value_refs(small_run, human):
    good = {"view": {"title": "EAL by sector", "charts": [{"kind": "bar", "title": "EAL", "x": "sector", "y": "value",
             "data": {"run_id": small_run.run_id, "table": "metrics", "filters": {"metric": "eal"}}}]}}
    assert call("views.render", good, human).output.valid
    bad = {"view": {"title": "x", "charts": [{"kind": "bar", "title": "t", "x": "nope", "y": "value",
            "data": {"run_id": small_run.run_id, "table": "metrics"}}]}}
    out = call("views.render", bad, human).output
    assert not out.valid and "nope" in out.errors[0]


def test_agent_loop_grounded_answer_with_provenance(small_run):
    def answer(req):
        rows = last_tool_results(req)[0]["output"]["rows"]
        v = next(r for r in rows if r["sector"] == "all")["value"]
        return {"text": f"The expected annual loss is {v:,.0f} people-hours per year."}

    fake = FakeClient([{"tools": [("experiments__metrics", {"run_id": small_run.run_id, "metric": "eal"})]}, answer])
    s = AgentSession("copilot", client=fake)
    turn = s.ask("What is the EAL?")
    assert turn.grounding.ok and turn.grounding.checked == 1
    assert turn.tool_calls[0].ok and turn.tool_calls[0].call_id
    prov = s.knowledge.provenance(s.session_id)
    assert len(prov) == 1 and prov.iloc[0]["model"] == "claude-opus-5-5"
    req = fake.messages.requests[0]
    assert req["output_config"] == {"effort": "medium"} and req["thinking"] == {"type": "adaptive"}
    assert req["fallbacks"] == "default"
    assert [t["name"] for t in req["tools"]] == sorted(t["name"] for t in req["tools"])  # cache-stable order


def test_agent_hallucination_is_flagged_and_admin_tools_unavailable():
    fake = FakeClient([{"tools": [("proposals__decide", {"proposal_id": "x", "approve": True})]},
                       {"text": "Approved. The EAL is 999,999 people-hours."}])
    s = AgentSession("copilot", client=fake)
    turn = s.ask("approve it")
    assert not turn.tool_calls[0].ok and "not available" in turn.tool_calls[0].error
    assert not turn.grounding.ok and "999,999" in turn.grounding.ungrounded


def test_mcp_server_projects_the_registry(monkeypatch):
    from resilink_mcp.server import build_server

    monkeypatch.delenv("RESILINK_MCP_TIER", raising=False)
    srv = build_server()
    tools = asyncio.run(srv.list_tools())
    expected = {s.tool_name for s in REGISTRY.allowed(max_side_effect=SideEffect.COMPUTE, tier=Tier.INTERNAL)}
    assert {t.name for t in tools} == expected
    assert "studies__choices" in expected  # what a study may ask can be read; adding one is a person's action (ADR-0015)
    assert not {"studies__create", "studies__add_answer", "methods__create", "proposals__decide"} & expected
    res = asyncio.run(srv.call_tool("hazards__list_scenarios", {}))
    assert "flood_rp100" in str(res)
    monkeypatch.setenv("RESILINK_MCP_TIER", "restricted")  # every tool result reaches the client's model (I4)
    with pytest.raises(ValueError, match="never"):
        build_server()


def test_staged_tables_lists_real_data_by_clearance(human):
    from datetime import UTC, datetime

    from resilink.etl.staging import StagedTable, staging_dir
    from resilink.io.hashing import canonical_json

    d = staging_dir("optest", human.data)
    d.mkdir(parents=True, exist_ok=True)
    for table, tier in (("grid_cells", "public"), ("nodes", "internal")):
        rec = StagedTable(table=table, territory="optest", path=f"{table}.parquet", rows=3, sha256="0" * 64,
                          sensitivity=tier, adapter="x@1.0.0", snapshots=["s@1#abc"], licences={"s": "LO 2.0"},
                          qa={"cells": 3}, staged_at=datetime.now(UTC))
        (d / f"{table}.json").write_text(canonical_json(rec), encoding="utf-8")
    public = make_context("agent:steward", tier=Tier.PUBLIC, autonomy=SideEffect.READ)
    out = call("etl.staged_tables", {"territory": "optest"}, public).output
    assert [t.table for t in out.tables] == ["grid_cells"] and out.withheld == 1
    assert out.tables[0].qa == {"cells": 3}
    full = call("etl.staged_tables", {"territory": "optest"}, human).output
    assert {t.table for t in full.tables} == {"grid_cells", "nodes"} and full.withheld == 0


def test_benchmark_scores_are_listed_for_internal_clearance_only(tmp_path):
    from resilink.io.hashing import canonical_json
    from resilink.ops.registry import OpDenied

    human = make_context("human:test", tier=Tier.INTERNAL, autonomy=SideEffect.READ, data=tmp_path, record=False)
    d = tmp_path / "benchmarks" / "optest_event"
    d.mkdir(parents=True, exist_ok=True)
    (d / "run-0000000000000002.json").write_text(canonical_json({
        "benchmark": "optest_event", "release_id": "optest-2026.10.0", "run_id": "run-0000000000000002",
        "computed_at": "2026-11-28T00:00:00+00:00", "truth": {"observed": 3},
        "scenarios": {"s_rp10": {"all": {"auc": 0.6}}}}), encoding="utf-8")
    out = call("benchmarks.scores", {"benchmark": "optest_event"}, human).output
    assert [s.run_id for s in out.scores] == ["run-0000000000000002"] and out.scores[0].truth == {"observed": 3}
    public = make_context("agent:copilot", tier=Tier.PUBLIC, autonomy=SideEffect.READ, data=tmp_path, record=False)
    with pytest.raises(OpDenied):
        call("benchmarks.scores", {}, public)


def test_document_text_never_reaches_an_agent_that_can_compute_or_propose():
    """Invariant I5: external document text (docs.*) is served only to roles without compute or propose tools."""
    from resilink.io.paths import load_yaml

    for name, role in load_yaml("configs/ai/models.yaml")["roles"].items():
        specs = REGISTRY.allowed(max_side_effect=SideEffect[role["autonomy"].upper()], tier=Tier.RESTRICTED,
                                 names=list(role["ops"]))
        has_text = any(s.name.startswith("docs.") for s in specs)
        acts = any(s.side_effect >= SideEffect.COMPUTE for s in specs)
        assert not (has_text and acts), f"role {name} reads document text and can act on it"


def test_fire_weather_ops_serve_the_staged_fire_weather(portal, tmp_path):
    """hazards.fire_weather and hazards.fire_event_weather on fire weather staged from the mock portal (W3)."""
    import resilink.etl.adapters  # noqa: F401  (registers the adapters)
    from resilink.domain.vocab import Tier
    from resilink.etl.staging import stage
    from resilink.ops import SideEffect, call, load_builtin_ops
    from resilink.ops.registry import OpContext
    from tests.etl_fixtures import FIRE_WEATHER_SOURCES, TERR, TERRITORY_SOURCES, fetch_all

    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    fetch_all(tmp_path, ("effis.burnt_areas", *FIRE_WEATHER_SOURCES))
    for a in ("effis.burnt_areas", "meteofrance.fire_weather", "meteofrance.fire_danger", "fire_weather.events"):
        stage(a, TERR, root=tmp_path)
    load_builtin_ops()
    ctx = OpContext(principal="test", tier=Tier.PUBLIC, autonomy=SideEffect.READ, data=tmp_path)
    out = call("hazards.fire_weather", {"territory": TERR.id, "days": 3}, ctx).output
    assert out.date == "2020-07-12" and [d.date for d in out.series] == ["2020-07-10", "2020-07-11", "2020-07-12"]
    a = next(s for s in out.stations if s.station_id == "13000001")
    assert out.core.core_median_fwi == pytest.approx(a.fwi, abs=0.06)  # one station in the core: its FWI
    assert out.core.official_level is None and out.official_check == [{"departement": "13", "days": 0}]
    past = call("hazards.fire_weather", {"territory": TERR.id, "date": "2020-07-09", "days": 2}, ctx).output
    assert past.date == "2020-07-09" and next(s for s in past.stations if s.station_id == "13000001").rain == 5.0
    with pytest.raises(ValueError, match="no complete fire weather for 2021-01-01"):
        call("hazards.fire_weather", {"territory": TERR.id, "date": "2021-01-01"}, ctx)
    ev = call("hazards.fire_event_weather", {"territory": TERR.id}, ctx).output
    assert [e.scenario_id for e in ev.events] == ["effis_101", "effis_102"]  # the linked fire first
    assert ev.events[0].station == "STATION A" and ev.events[0].commune == "Commune 13001" and ev.summary["linked"] == 1


def test_fire_forecast_op_serves_the_staged_forecast(portal, tmp_path):
    """hazards.fire_forecast on the AROME forecast staged from the mock portal (W3b)."""
    import resilink.etl.adapters  # noqa: F401  (registers the adapters)
    from resilink.domain.vocab import Tier
    from resilink.etl.staging import stage
    from resilink.ops import SideEffect, call, load_builtin_ops
    from resilink.ops.registry import OpContext
    from tests.etl_fixtures import FIRE_WEATHER_SOURCES, FORECAST_SOURCES, TERR, TERRITORY_SOURCES, fetch_all

    load_builtin_ops()
    ctx = OpContext(principal="test", tier=Tier.PUBLIC, autonomy=SideEffect.READ, data=tmp_path)
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    fetch_all(tmp_path, (*FIRE_WEATHER_SOURCES, *FORECAST_SOURCES))
    for a in ("meteofrance.fire_weather", "meteofrance.fire_danger"):
        stage(a, TERR, root=tmp_path)
    with pytest.raises(FileNotFoundError):  # nothing staged yet: the page explains how to refresh
        call("hazards.fire_forecast", {"territory": TERR.id}, ctx)
    stage("meteofrance.fire_forecast", TERR, root=tmp_path)
    out = call("hazards.fire_forecast", {"territory": TERR.id}, ctx).output
    assert (out.run, out.observed_until) == ("2020-07-12T00:00:00Z", "2020-07-12T11:00Z")
    assert out.last_observed.date == "2020-07-12" and [d.date for d in out.days] == ["2020-07-13"]
    day = out.days[0]
    a = next(s for s in out.stations if s.station_id == "13000001")
    assert day.lead_day == 1 and day.stations == 1 and day.core_median_fwi == pytest.approx(a.fwi, abs=0.06)
    assert a.rain == 3.0 and (a.rain_hours_observed, a.rain_hours_forecast) == (0, 24) and day.official_level is None
    assert len(out.stations) == 2 and out.skipped == {}


def test_fit_prior_op_fits_the_accepted_evidence_in_git(monkeypatch, tmp_path):
    from resilink.knowledge import evidence
    from resilink.knowledge.evidence import LedgerEvidence, LedgerFile, write_ledger_file

    q = "telecom.mobile_site.backup_h"
    base = {"doc_id": "doc", "page": 1, "quote": "a verbatim quote", "reviewer": "human:test",
            "reviewed_on": "2026-12-03"}
    write_ledger_file(LedgerFile(quantity=q, unit="h", evidence=[
        LedgerEvidence(evidence_id="ev-000000000a", value=3.0, unit="h", **base),
        LedgerEvidence(evidence_id="ev-000000000b", high=20.0, unit="min", **base)]), tmp_path)
    monkeypatch.setattr(evidence, "ledger_dir", lambda root=None: tmp_path / evidence.LEDGER_DIR)
    agent = make_context("agent:experimenter", tier=Tier.PUBLIC, autonomy=SideEffect.READ, record=False)
    out = call("evidence.fit_prior", {"quantity": q, "weights": {"ev-000000000a": 1, "ev-000000000b": 3}}, agent).output
    assert out.unit == "h" and out.spec["family"] == "gamma" and out.assumptions == ["A-TEL-01"]
    assert out.mean == pytest.approx((3.0 + 3 * (1 / 6)) / 4, abs=1e-4)
    assert [c["high"] for c in out.components] == [3.0, pytest.approx(1 / 3, abs=1e-4)]
    with pytest.raises(Exception, match="no accepted evidence"):
        call("evidence.fit_prior", {"quantity": "telecom.exchange.backup_h"}, agent)


def test_object_ops_open_an_asset_follow_its_links_and_trace_lineage(small_run, human):
    """ADR-0010: the objects.* and lineage.graph ops, as an agent or the MCP server would call them."""
    from resilink_mcp.server import build_server

    rel = "synthetic-2026.11.0"
    kinds = {t["id"] for t in call("objects.types", {}, human).output.types}
    assert {"asset", "line", "run", "rule", "evidence", "document", "source"} <= kinds
    sites = call("objects.search", {"type": "asset", "release": rel, "filters": {"class": ["mobile_site"]},
                                    "with_geometry": True}, human).output
    assert sites.total and all(o["summary"]["class"] == "mobile_site" for o in sites.objects)
    assert sites.objects[0]["lon"] is not None and {f["value"] for f in sites.facets["layer"] if f["count"]} == {"telecom"}
    site = call("objects.get", {"type": "asset", "id": sites.objects[0]["id"], "release": rel}, human).output
    links = {(lk["link"], lk["direction"]): lk for lk in site.links}
    supporters = call("objects.links", {"type": "asset", "id": site.id, "release": rel, "link": "relies_on"},
                      human).output
    assert supporters.total == links[("relies_on", "forward")]["count"]
    assert all(0 < o["p"] <= 1 and o["summary"]["class"] == "sub_mv_lv" for o in supporters.objects)
    assert links[("asset_rules", "forward")]["sample"][0]["id"] == "R-TEL-01"
    lin = call("lineage.graph", {"type": "run", "id": small_run.run_id}, human).output
    assert any(n["type"] == "release" and n["id"] == rel for n in lin.nodes)
    with pytest.raises(ValueError, match="no asset"):
        call("objects.get", {"type": "asset", "id": "nope", "release": rel}, human)
    tools = {t.name for t in asyncio.run(build_server().list_tools())}
    assert {"objects__search", "objects__get", "objects__links", "lineage__graph"} <= tools
