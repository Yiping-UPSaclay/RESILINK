"""Streamlit AppTest smoke tests (pages render without exceptions; AI-off home degrades gracefully)."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[2] / "apps" / "streamlit"


def test_home_without_ai(monkeypatch):
    monkeypatch.setenv("RESILINK_AI", "off")
    at = AppTest.from_file(str(APP / "Home.py"), default_timeout=60).run()
    assert not at.exception
    assert any("AI is off" in w.value for w in at.warning)


@pytest.mark.usefixtures("small_run")
def test_risk_page_renders():
    at = AppTest.from_file(str(APP / "pages" / "5_Risk.py"), default_timeout=120).run()
    assert not at.exception, at.exception


def test_ops_console_renders():
    at = AppTest.from_file(str(APP / "pages" / "11_Ops_console.py"), default_timeout=60).run()
    assert not at.exception, at.exception


def test_review_page_renders():
    at = AppTest.from_file(str(APP / "pages" / "9_Review.py"), default_timeout=60).run()
    assert not at.exception, at.exception


def test_data_page_renders():
    at = AppTest.from_file(str(APP / "pages" / "1_Data.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    assert any("QA" in str(m.label) for m in at.metric)


@pytest.mark.usefixtures("small_run")
def test_network_page_renders_and_shows_dependencies():
    at = AppTest.from_file(str(APP / "pages" / "2_Network.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    assert any("Relies on" in m.value or "Relied on by" in m.value for m in at.markdown)
