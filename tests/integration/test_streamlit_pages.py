"""Streamlit AppTest smoke tests (pages render without exceptions; AI-off home degrades gracefully)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[2] / "apps" / "streamlit"
LITERAL_PROPS = {"pointRadiusUnits", "lineWidthUnits", "radiusUnits", "widthUnits"}


def assert_deck_specs_are_valid(at: AppTest) -> None:
    """pydeck prefixes '@@=' to plain strings: a doubled prefix, or a unit sent as an expression, breaks the map in
    the browser while the page itself runs fine (seen 2026-11-28: 'Unexpected "@" at character 0')."""
    charts = at.get("deck_gl_json_chart")
    assert charts, "no map on the page"
    for el in charts:
        assert "@@=@@=" not in el.proto.json
        for layer in json.loads(el.proto.json)["layers"]:
            for prop in LITERAL_PROPS & set(layer):
                assert not str(layer[prop]).startswith("@@="), (layer["id"], prop, layer[prop])


def test_home_without_ai(monkeypatch):
    monkeypatch.setenv("RESILINK_AI", "off")
    at = AppTest.from_file(str(APP / "Home.py"), default_timeout=60).run()
    assert not at.exception
    assert any("AI is off" in w.value for w in at.warning)


@pytest.mark.usefixtures("small_run")
def test_risk_page_renders():
    at = AppTest.from_file(str(APP / "pages" / "5_Risk.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    assert_deck_specs_are_valid(at)


def test_ops_console_renders():
    at = AppTest.from_file(str(APP / "pages" / "11_Ops_console.py"), default_timeout=60).run()
    assert not at.exception, at.exception


def test_review_page_renders():
    at = AppTest.from_file(str(APP / "pages" / "9_Review.py"), default_timeout=60).run()
    assert not at.exception, at.exception


def test_data_page_renders():
    at = AppTest.from_file(str(APP / "pages" / "1_Data.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    assert_deck_specs_are_valid(at)
    assert any("QA" in str(m.label) for m in at.metric)


@pytest.mark.usefixtures("small_run")
def test_network_page_renders_and_shows_dependencies():
    at = AppTest.from_file(str(APP / "pages" / "2_Network.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    assert_deck_specs_are_valid(at)
    assert any("Relies on" in m.value or "Relied on by" in m.value for m in at.markdown)
