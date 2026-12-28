"""Streamlit AppTest smoke tests of the lab UI (ADR-0009): the router, every view through it, the shared context and
the map specs each page sends to the browser."""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[2] / "apps" / "streamlit"
HOME = str(APP / "Home.py")
LITERAL_PROPS = {"pointRadiusUnits", "lineWidthUnits", "radiusUnits", "widthUnits"}
MAX_MAP_BYTES = 5_000_000  # ADR-0009 budget: map data sent per view


def assert_deck_specs_are_valid(at: AppTest) -> None:
    """pydeck prefixes '@@=' to plain strings: a doubled prefix, or a unit sent as an expression, breaks the map in
    the browser while the page itself runs fine (seen 2026-11-28: 'Unexpected "@" at character 0')."""
    charts = at.get("deck_gl_json_chart")
    assert charts, "no map on the page"
    for el in charts:
        assert "@@=@@=" not in el.proto.json
        assert len(el.proto.json) <= MAX_MAP_BYTES
        for layer in json.loads(el.proto.json)["layers"]:
            for prop in LITERAL_PROPS & set(layer):
                assert not str(layer[prop]).startswith("@@="), (layer["id"], prop, layer[prop])


def page(path: str, timeout: int = 120, **state) -> AppTest:
    """Run the router, then the view at ``path`` (as the sidebar navigation would)."""
    at = AppTest.from_file(HOME, default_timeout=timeout)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, at.exception
    at.switch_page(path).run()
    assert not at.exception, at.exception
    return at


@pytest.fixture
def testland(monkeypatch, tmp_path):
    """A data root with the synthetic release and a 'real' territory made from it (territory outlines included)."""
    import streamlit as st

    from resilink.io.release import publish_release
    from resilink.synthetic import ensure_synthetic_release

    monkeypatch.setenv("RESILINK_DATA", str(tmp_path))
    syn = ensure_synthetic_release()
    tables = {name: (syn.read(name), entry.sensitivity) for name, entry in syn.manifest.tables.items()}
    core = syn.read("admin_areas").union_all()
    tables["territory_extent"] = (gpd.GeoDataFrame(
        {"extent_id": ["core", "buffer"], "kind": ["core", "buffer"], "buffer_m": [0.0, 2000.0]},
        geometry=[core, core.buffer(2000)], crs=syn.read("admin_areas").crs), "public")
    publish_release("testland-2026.11.0", tables, territory={"id": "testland", "name": "Testland"},
                    qa={"status": "pass"}, root=tmp_path)
    st.cache_data.clear()
    yield "testland-2026.11.0"
    st.cache_data.clear()


def test_router_opens_the_lab_overview():
    at = AppTest.from_file(HOME, default_timeout=60).run()
    assert not at.exception, at.exception
    assert at.title[0].value == "RESILINK lab"
    assert any("synthetic test territory" in c.value for c in at.caption)  # no real territory in the test data
    assert {s.label for s in at.sidebar.selectbox} >= {"Your clearance", "Territory release", "Run"}


def test_copilot_panel_is_off_without_ai(monkeypatch):
    """Decision D-UI: the Copilot is a side panel on every page; with AI off its switch is disabled (I7)."""
    monkeypatch.setenv("RESILINK_AI", "off")
    at = AppTest.from_file(HOME, default_timeout=60).run()
    assert not at.exception, at.exception
    switch = at.sidebar.toggle(key="copilot_open")
    assert switch.disabled and not switch.value
    assert not at.chat_input
    assert any("AI is off" in c.value for c in at.sidebar.caption)


def test_copilot_panel_stands_beside_every_page(monkeypatch, testland):
    """With AI on the panel is open beside the page and keeps one conversation from page to page. No question is
    asked, so no model is called (the client is made on the first question)."""
    monkeypatch.setenv("RESILINK_AI", "on")
    monkeypatch.setenv("RESILINK_AI_FORCE", "1")
    at = page("views/review.py", timeout=60, clearance="restricted")
    assert at.sidebar.toggle(key="copilot_open").value
    assert at.chat_input(key="copilot_input") is not None
    assert any(h.value == "Copilot" for h in at.subheader)
    assert any("Review" in t.value for t in at.title)  # the page itself is still drawn
    # I4: a restricted-clearance session is capped at internal data, and the panel says why
    assert at.session_state["session"].tier.label == "internal"
    assert any("restricted data never goes to an external model" in i.value for i in at.info)
    session = at.session_state["session"]
    at.switch_page("views/territory.py").run()
    assert not at.exception, at.exception
    assert at.session_state["session"] is session and at.title[0].value == "Testland"
    at.sidebar.toggle(key="copilot_open").set_value(False).run()
    assert not at.exception, at.exception
    assert not at.chat_input and at.title[0].value == "Testland"


def test_questions_carry_what_is_on_screen():
    from lib import copilot
    from lib.context import Context

    ctx = Context(clearance="internal", release_id="testland-2026.11.0", run_id="run-0000000000000001")
    assert copilot.with_context("Why?", "Risk", ctx) == (
        "[Lab context: page Risk; clearance internal; release testland-2026.11.0; run run-0000000000000001]\nWhy?")


def test_overview_maps_real_territories(testland):
    at = AppTest.from_file(HOME, default_timeout=120).run()
    assert not at.exception, at.exception
    assert_deck_specs_are_valid(at)
    assert any("Testland" in m.value for m in at.markdown)
    assert at.sidebar.selectbox(key="release").value == testland  # real territories come first


def test_territory_page(testland):
    at = page("views/territory.py")
    assert at.title[0].value == "Testland"
    assert_deck_specs_are_valid(at)
    assert any("assets" in str(m.label) for m in at.metric)


def test_context_request_applies_before_the_widgets(testland):
    at = page("views/territory.py", release_request="synthetic-2026.11.0")
    assert at.sidebar.selectbox(key="release").value == "synthetic-2026.11.0"
    assert at.title[0].value.startswith("Synthetic")


@pytest.mark.usefixtures("small_run")
def test_risk_page_renders():
    at = page("views/risk.py")
    assert_deck_specs_are_valid(at)
    assert any(str(m.label).startswith("EAL") for m in at.metric)


def test_risk_page_shows_a_wildfire_run_as_events(monkeypatch, tmp_path, release):
    """A run over an event catalogue: events-a-year chart, events named by place, the chosen fire on the map."""
    import streamlit as st

    from resilink.experiments import run_experiment
    from resilink.io.results import ResultsStore
    from tests.integration.test_wildfire_model import RELEASE, fire_config, publish_fire_release

    monkeypatch.setenv("RESILINK_DATA", str(tmp_path))
    publish_fire_release(release, tmp_path)
    run_experiment(fire_config(), store=ResultsStore(tmp_path), data=tmp_path)
    st.cache_data.clear()
    at = page("views/risk.py", release_request=RELEASE, clearance="internal")
    assert_deck_specs_are_valid(at)
    assert at.selectbox(key="risk-scenario").label == "Event"
    assert at.selectbox(key="risk-scenario").value == "fire_a"  # the costliest first; fire_b costs nothing
    assert any("A-RISK-03" in c.value for c in at.caption)
    layers = [lay["id"] for el in at.get("deck_gl_json_chart") for lay in json.loads(el.proto.json)["layers"]]
    assert any(i.startswith("fire-") for i in layers) and not any(i.startswith("flood-") for i in layers)
    st.cache_data.clear()


def test_a_release_with_fires_shows_them_on_the_territory_map(monkeypatch, tmp_path, release):
    """The Territory page names the release's hazards and draws its past fires by default; the hazard-map layer says
    when the release has none."""
    import streamlit as st

    from tests.integration.test_wildfire_model import RELEASE, publish_fire_release

    monkeypatch.setenv("RESILINK_DATA", str(tmp_path))
    publish_fire_release(release, tmp_path)
    st.cache_data.clear()
    at = page("views/territory.py", release_request=RELEASE, clearance="internal")
    line = next(m.value for m in at.markdown if "Hazards in this release" in m.value)
    assert "2 past fires" in line and "hazard map" not in line
    assert at.checkbox(key="territory-fire").value and not at.checkbox(key="territory-zones").value
    layers = [lay["id"] for el in at.get("deck_gl_json_chart") for lay in json.loads(el.proto.json)["layers"]]
    assert any(i.startswith("fire-") for i in layers)
    at.checkbox(key="territory-zones").check().run()
    assert any("no wildfire hazard map" in c.value for c in at.caption)
    assert_deck_specs_are_valid(at)
    st.cache_data.clear()


def test_risk_page_hides_results_of_a_real_territory_at_public_clearance(testland):
    at = page("views/risk.py", clearance="public")
    assert not at.get("deck_gl_json_chart")
    assert any("internal" in w.value for w in at.warning) or any("No run" in i.value for i in at.info)


def test_ops_console_renders():
    page("views/ops_console.py", timeout=60)


def test_review_page_renders():
    page("views/review.py", timeout=60)


def test_data_page_renders():
    at = page("views/data.py")
    assert_deck_specs_are_valid(at)
    assert any("QA" in str(m.label) for m in at.metric)


@pytest.mark.usefixtures("small_run")
def test_network_page_renders_and_shows_dependencies():
    at = page("views/network.py")
    assert_deck_specs_are_valid(at)
    assert any("Relies on" in m.value or "Relied on by" in m.value for m in at.markdown)


@pytest.mark.usefixtures("small_run")
def test_network_page_opens_on_a_clicked_asset():
    from resilink.io.results import ResultsStore

    store = ResultsStore()
    run = next(r["run_id"] for r in store.list_runs() if store.has_table(r["run_id"], "dependencies"))
    rid = store.read(run, "dependencies")["dependent_rid"].iloc[0]
    at = page("views/network.py", network_asset=rid)
    assert at.selectbox(key="network-asset").value == rid


def test_knowledge_page_shows_assumptions_and_reads_a_document(monkeypatch, tmp_path):
    import streamlit as st

    from resilink.knowledge import corpus
    from resilink.knowledge.store import KnowledgeStore

    monkeypatch.setenv("RESILINK_DATA", str(tmp_path))
    monkeypatch.setattr(corpus, "external_entries", lambda path=corpus.CORPUS_FILE: [])  # lab documents only
    corpus.ingest(KnowledgeStore())
    st.cache_data.clear()
    at = page("views/knowledge.py", timeout=60)
    assert at.selectbox(key="knowledge-assumption").value == "A-DEP-03"
    assert at.selectbox(key="knowledge-doc").value.startswith("lab.")
    assert any("invariant I5" in c.value for c in at.caption)
    assert at.selectbox(key="knowledge-rule").value == "R-TEL-01"  # dependency rules and their evidence (DEP1)
    assert not at.error, [e.value for e in at.error]  # rules, assumptions and accepted evidence agree
    text = " ".join(m.value for m in at.markdown)
    assert "fitted from `telecom.mobile_site.backup_h`" in text and "Cross-check, share with at least 1 h" in text


def test_fire_weather_page_shows_the_day_the_stations_and_past_fires(testland, portal, tmp_path):
    """Fire weather staged for the 'real' test territory from the mock portal (W3)."""
    import streamlit as st

    import resilink.etl.adapters  # noqa: F401  (registers the adapters)
    from resilink.etl.contracts import load_sources
    from resilink.etl.snapshot import fetch_snapshot
    from resilink.etl.staging import stage
    from tests.etl_fixtures import FIRE_WEATHER_SOURCES, TERR, TERRITORY_SOURCES

    land = TERR.model_copy(update={"id": "testland"})
    specs = load_sources()
    for sid in TERRITORY_SOURCES:
        fetch_snapshot(specs[sid], land, root=tmp_path)
    stage("ign.admin_express", land, root=tmp_path)
    for sid in ("effis.burnt_areas", *FIRE_WEATHER_SOURCES):
        fetch_snapshot(specs[sid], land, root=tmp_path)
    for a in ("effis.burnt_areas", "meteofrance.fire_weather", "meteofrance.fire_danger", "fire_weather.events"):
        stage(a, land, root=tmp_path)
    st.cache_data.clear()
    at = page("views/fire_weather.py", release_request=testland, clearance="internal")
    assert at.title[0].value == "Fire weather"
    assert at.metric[0].value == "2020-07-12" and at.metric[3].value == "out of season"
    assert_deck_specs_are_valid(at)
    stations, fires = (d.value for d in at.dataframe)
    assert len(stations) == 2 and list(fires["scenario_id"]) == ["effis_101", "effis_102"]
    st.cache_data.clear()


def test_fire_weather_page_shows_the_forecast_first(testland, portal, tmp_path):
    """With an AROME forecast staged (W3b), the page opens on the next days, then the observed day."""
    import streamlit as st

    import resilink.etl.adapters  # noqa: F401  (registers the adapters)
    from resilink.etl.contracts import load_sources
    from resilink.etl.snapshot import fetch_snapshot
    from resilink.etl.staging import stage
    from tests.etl_fixtures import FIRE_WEATHER_SOURCES, FORECAST_SOURCES, TERR, TERRITORY_SOURCES

    land = TERR.model_copy(update={"id": "testland"})
    specs = load_sources()
    for sid in TERRITORY_SOURCES:
        fetch_snapshot(specs[sid], land, root=tmp_path)
    stage("ign.admin_express", land, root=tmp_path)
    for sid in (*FIRE_WEATHER_SOURCES, *FORECAST_SOURCES):
        fetch_snapshot(specs[sid], land, root=tmp_path)
    for a in ("meteofrance.fire_weather", "meteofrance.fire_forecast"):
        stage(a, land, root=tmp_path)
    st.cache_data.clear()
    at = page("views/fire_weather.py", release_request=testland, clearance="internal")
    assert [m.label for m in at.metric[:2]] == ["Observed 2020-07-12", "2020-07-13"]
    assert any("out of date" in w.value for w in at.warning)  # 2020: the page asks for a refresh
    assert at.radio(key="fw-forecast-day").value == "2020-07-13" and at.metric[2].value == "2020-07-12"
    assert_deck_specs_are_valid(at)
    assert len(at.dataframe[0].value) == 2  # the two stations' forecast
    st.cache_data.clear()


def test_fire_weather_page_explains_when_nothing_is_staged(testland):
    at = page("views/fire_weather.py", release_request=testland)
    assert any("No fire weather staged for testland" in i.value for i in at.info)


def test_hover_card_gives_readable_plain_text():
    """The card under the pointer: readable values, one line each, nothing for missing ones, no markup of its own."""
    from lib.objects import CARD_TOOLTIP, hover_card

    card = hover_card("Asset", {"layer": "elec", "class": "sub_mv_lv", "voltage_kv": 63.0, "operator": None,
                                "is_source": True, "p": 0.42, "commune": "Arles\n" + "x" * 60})
    labels, values = card["card_labels"].split("\n"), card["card_values"].split("\n")
    assert labels == ["system", "class", "voltage", "supply source", "link probability", "commune"]
    assert values[:5] == ["Electricity", "MV/LV substation", "63 kV", "yes", "42%"] and len(values[5]) <= 34
    assert all("{" + k + "}" in CARD_TOOLTIP["html"] for k in card) and "<" not in "".join(card.values())


def test_explorer_object_and_lineage_pages(small_run):
    """ADR-0010: the Explorer lists a set with counts and a map, the Object page shows an asset with its links and
    map, and the Lineage page draws a run's provenance."""
    at = page("views/explorer.py")
    assert at.selectbox(key="explorer-type").value == "asset"
    assert len(at.dataframe[0].value) > 0 and any("asset objects" in m.value for m in at.markdown)
    assert_deck_specs_are_valid(at)
    site = at.dataframe[0].value["id"].iloc[0]
    at = page("views/object.py", object={"type": "asset", "id": site, "release": "synthetic-2026.11.0"})
    assert any(f"`{site}`" in c.value for c in at.caption) and at.tabs
    assert_deck_specs_are_valid(at)
    at = page("views/lineage.py", object={"type": "run", "id": small_run.run_id, "release": None})
    assert at.selectbox(key="lineage-type").value == "run" and at.get("graphviz_chart")
