"""W3b fire-weather forecast: AROME through Météo-France's WCS (mock), observed hours before forecast ones, each station
continued from its own observed codes (A-FW-04). Offline."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from resilink.etl import connectors as conn_mod
from resilink.etl import fwi as fw
from resilink.etl.adapters.fire_forecast import forecast_weather, start_codes
from resilink.etl.contracts import load_sources
from resilink.etl.snapshot import DriftError, fetch_snapshot
from resilink.etl.staging import read_staged, stage
from tests.etl_fixtures import FIRE_WEATHER_SOURCES, FORECAST_SOURCES, TERR, TERRITORY_SOURCES, fetch_all


def observed(tmp_path: Path) -> None:
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    fetch_all(tmp_path, FIRE_WEATHER_SOURCES[:3])
    stage("meteofrance.fire_weather", TERR, root=tmp_path)


def test_the_forecast_continues_each_station_from_its_observed_codes(portal, tmp_path: Path):
    observed(tmp_path)
    fetch_all(tmp_path, FORECAST_SOURCES)
    stage("meteofrance.fire_forecast", TERR, root=tmp_path)
    fc = read_staged(TERR.id, "stg_fire_forecast", tmp_path).set_index("station_id")
    a = fc.loc["13000001"]
    # observations end at noon on 07-12: the 00 UTC run of 07-12 reaches the noon of 07-13 (+35 h), not 07-14 (+59 h)
    assert set(fc["date"]) == {"2020-07-13"} and a["lead_day"] == 1 and a["codes_from"] == "2020-07-12"
    assert a["rain"] == 3.0 and (a["rain_hours_observed"], a["rain_hours_forecast"]) == (0, 24)
    assert a["ws"] == pytest.approx(21.6) and a["run"] == "2020-07-12T00:00Z"
    # the same as running the observed days and the forecast day in one go
    whole = fw.daily(pd.DataFrame({"station": "a", "date": pd.date_range("2020-07-08", periods=6), "temp": 30.0,
                                   "rh": 30.0, "ws": 21.6, "rain": [0, 5, 0, 0, 0, 3]}))
    assert a["fwi"] == pytest.approx(whole["fwi"].iloc[-1], rel=1e-3)
    assert a["dc"] == pytest.approx(whole["dc"].iloc[-1], rel=1e-3)
    rec = json.loads((tmp_path / "staging" / TERR.id / "stg_fire_forecast.json").read_text(encoding="utf-8"))
    assert rec["qa"]["run"] == "2020-07-12T00:00:00Z" and rec["qa"]["observed_until"] == "2020-07-12T11:00Z"
    assert [d["date"] for d in rec["qa"]["core"]] == ["2020-07-13"] and rec["qa"]["skipped"] == {}
    # the key went in the header only: never in a URL, a snapshot or its record
    arome = [s for s in portal.seen if "/public/arome/" in s["path"]]
    assert arome and all("apikey" not in s for s in arome)
    raw = tmp_path / "raw" / "meteofrance.arome_fire"
    assert not any("test-key" in p.read_text(encoding="utf-8") for p in raw.glob("*/snapshot.json"))


def test_an_older_run_is_used_when_the_latest_is_missing(portal, tmp_path: Path):
    observed(tmp_path)
    portal.arome_runs = {"2020-07-11T00.00.00Z"}
    snap, _ = fetch_snapshot(load_sources()["meteofrance.arome_fire"], TERR, root=tmp_path)
    assert snap.metadata.modified == "2020-07-11T00:00:00Z"
    # its last noon (07-12, +35 h) is already observed: nothing to forecast, and the adapter says so
    with pytest.raises(ValueError, match="reaches no noon after the observations"):
        stage("meteofrance.fire_forecast", TERR, root=tmp_path)


def test_a_run_after_the_observations_is_refused(portal, tmp_path: Path, monkeypatch):
    observed(tmp_path)
    portal.arome_runs = {"2020-07-13T00.00.00Z"}
    monkeypatch.setattr(conn_mod, "_utcnow", lambda: pd.Timestamp("2020-07-13T05:00:00Z").to_pydatetime())
    fetch_all(tmp_path, FORECAST_SOURCES)
    with pytest.raises(ValueError, match="before the AROME run"):  # the night of 07-12 to 07-13 would be unknown
        stage("meteofrance.fire_forecast", TERR, root=tmp_path)


def test_a_unit_that_changes_is_drift_and_a_missing_key_is_explained(portal, tmp_path: Path, monkeypatch):
    observed(tmp_path)
    spec = load_sources()["meteofrance.arome_fire"]
    first, _ = fetch_snapshot(spec, TERR, root=tmp_path)
    assert {f.name: f.type for f in first.metadata.fields} == {"rain": "[kg/(m^2*s)]", "rh": "[%]", "temp": "[C]",
                                                               "ws": "[m/s]"}
    portal.arome_units["T__HEIGHT"] = "[K]"
    with pytest.raises(DriftError):
        fetch_snapshot(spec, TERR, root=tmp_path)
    monkeypatch.delenv("METEOFRANCE_API_KEY")
    with pytest.raises(ValueError, match="METEOFRANCE_API_KEY"):
        fetch_snapshot(spec, TERR, root=tmp_path)


def test_observed_hours_come_before_forecast_ones_in_the_rain_window():
    run = pd.Timestamp("2026-08-03 00:00")
    hours = pd.date_range("2026-08-02 12:00", "2026-08-03 03:00", freq="h")  # observed to 03:00 on 08-03
    obs = pd.DataFrame({"NUM_POSTE": "s", "AAAAMMJJHH": hours.strftime("%Y%m%d%H"), "RR1": "0.5"})
    obs.loc[hours == pd.Timestamp("2026-08-02 15:00"), "RR1"] = ""  # a missing observed hour, before the run
    steps = pd.date_range(run + pd.Timedelta(hours=1), run + pd.Timedelta(hours=51), freq="h")
    arome = pd.concat([pd.DataFrame({"station_id": "s", "field": "rain", "time": steps, "value": 0.25}),
                       *(pd.DataFrame({"station_id": "s", "field": f, "time": [run + pd.Timedelta(hours=11),
                                                                               run + pd.Timedelta(hours=35)],
                                       "value": v}) for f, v in (("temp", 31.0), ("rh", 25.0), ("ws", 5.0)))])
    w = forecast_weather(obs, arome, run).set_index("date")
    d0, d1 = w.loc[pd.Timestamp("2026-08-03")], w.loc[pd.Timestamp("2026-08-04")]
    # 08-03: 15 observed hours (one missing, before the run: no forecast for it) and 8 forecast hours (04-11 UTC)
    assert (d0["rain_hours_observed"], d0["rain_hours_forecast"]) == (15, 8)
    assert d0["rain"] == pytest.approx(15 * 0.5 + 8 * 0.25) and d0["ws"] == pytest.approx(18.0)
    assert (d1["rain_hours_observed"], d1["rain_hours_forecast"], d1["rain"]) == (0, 24, pytest.approx(6.0))
    assert d1["temp"] == 31.0 and d1["rh"] == 25.0 and len(w) == 2  # 08-05 noon is 59 h after the run
    obs.loc[obs.index[:5], "RR1"] = ""  # 10 known hours of 24 on 08-03: its rain is unknown
    assert np.isnan(forecast_weather(obs, arome, run).set_index("date").loc[pd.Timestamp("2026-08-03"), "rain"])


def test_codes_carry_over_at_most_two_incomplete_days():
    daily = pd.DataFrame({"station_id": ["a", "a", "b"], "date": ["2026-08-01", "2026-08-02", "2026-07-28"],
                          "complete": [True, False, True], "ffmc": [90.0, np.nan, 88.0], "dmc": [40.0, np.nan, 30.0],
                          "dc": [300.0, np.nan, 280.0]})
    first = pd.Series({"a": pd.Timestamp("2026-08-04"), "b": pd.Timestamp("2026-08-04")})
    codes, skipped = start_codes(daily, first)
    assert codes.loc["a", "codes_from"] == "2026-08-01" and codes.loc["a", "dc"] == 300.0  # 08-02, 08-03 carried
    assert list(codes.index) == ["a"] and "6 days before the forecast" in skipped["b"]
