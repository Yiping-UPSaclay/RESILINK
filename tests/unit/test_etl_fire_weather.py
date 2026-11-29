"""W3 fire weather staging: noon weather from hourly observations, the FWI System per station, the official levels in
their three yearly formats, and past fires linked to the weather of their start day. Offline, against the mock portal."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from resilink.etl import fwi as fw
from resilink.etl.adapters.fire_weather import compare_levels, noon_weather
from resilink.etl.staging import read_staged, stage
from tests.etl_fixtures import FIRE_WEATHER_SOURCES, TERR, TERRITORY_SOURCES, fetch_all


def qa(root: Path, table: str) -> dict:
    return json.loads((root / "staging" / TERR.id / f"{table}.json").read_text(encoding="utf-8"))["qa"]


def test_noon_is_11_utc_and_rain_is_the_24_hours_to_noon():
    hours = pd.date_range("2020-07-07 12:00", "2020-07-09 11:00", freq="h")
    h = pd.DataFrame({"NUM_POSTE": "s", "AAAAMMJJHH": hours.strftime("%Y%m%d%H"), "RR1": "0.0",
                      "FF": "5.0", "T": np.where(hours.hour == 11, "30.0", "20.0"), "U": "40"})
    h.loc[hours == pd.Timestamp("2020-07-08 11:00"), "RR1"] = "2.0"  # last hour of 07-08's rain window
    h.loc[hours == pd.Timestamp("2020-07-08 12:00"), "RR1"] = "3.0"  # first hour of 07-09's
    h = h.drop(index=h.index[(hours >= "2020-07-08 13:00") & (hours <= "2020-07-08 17:00")])  # 5 hours missing
    w = noon_weather(h).set_index("date")
    assert list(w.index.strftime("%Y-%m-%d")) == ["2020-07-08", "2020-07-09"]
    assert w.loc["2020-07-08", "rain"] == 2.0 and w.loc["2020-07-08", "temp"] == 30.0
    assert w.loc["2020-07-08", "ws"] == pytest.approx(18.0)  # 5 m/s
    assert np.isnan(w.loc["2020-07-09", "rain"])  # 19 of 24 hourly values: rain unknown, the day is incomplete


def test_stations_get_their_daily_fire_weather(portal, tmp_path: Path):
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    fetch_all(tmp_path, FIRE_WEATHER_SOURCES[:3])
    stage("meteofrance.fire_weather", TERR, root=tmp_path)
    st = read_staged(TERR.id, "stg_weather_stations", tmp_path).set_index("station_id")
    assert st.loc["13000001", "in_core"] and not st.loc["84000002", "in_core"] and st.crs.to_epsg() == 2154
    daily = read_staged(TERR.id, "stg_fire_weather_daily", tmp_path)
    a = daily[daily["station_id"] == "13000001"].set_index("date")
    assert list(a.index) == ["2020-07-08", "2020-07-09", "2020-07-10", "2020-07-11", "2020-07-12"]
    assert a["complete"].all() and a.loc["2020-07-09", "rain"] == 5.0 and a.loc["2020-07-08", "ws"] == pytest.approx(21.6)
    expected = fw.daily(pd.DataFrame({"station": "a", "date": pd.date_range("2020-07-08", periods=5), "temp": 30.0,
                                      "rh": 30.0, "ws": 21.6, "rain": [0, 5, 0, 0, 0]}))
    np.testing.assert_allclose(a["fwi"], expected["fwi"], rtol=1e-3)
    assert qa(tmp_path, "stg_fire_weather_daily")["noon_utc"] == 11


def test_official_levels_of_three_formats_are_one_table(portal, tmp_path: Path):
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    fetch_all(tmp_path, FIRE_WEATHER_SOURCES)
    stage("meteofrance.fire_weather", TERR, root=tmp_path)
    stage("meteofrance.fire_danger", TERR, root=tmp_path)
    lv = read_staged(TERR.id, "stg_fire_danger_levels", tmp_path)
    assert len(lv) == 18 and set(lv["departement"]) == {"13", "84"}  # 2024-2025 wrote "84" unpadded, 2026 padded
    first = lv[(lv["issue_date"] == "2025-06-01") & (lv["departement"] == "13")].iloc[0]
    assert first["j1_date"] == "2025-06-02" and first["level_j1"] == 2 and first["name"] == "Bouches-du-Rhône"
    q = qa(tmp_path, "stg_fire_danger_levels")
    assert q["seasons"] == ["2024", "2025", "2026"] and q["check"] == [{"departement": "13", "days": 0}]


def test_levels_are_compared_with_the_core_fwi_of_their_day():
    dates = pd.date_range("2025-07-01", periods=12).strftime("%Y-%m-%d")
    level = [1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4]
    levels = pd.DataFrame({"departement": "13", "j1_date": dates, "level_j1": level})
    stations = pd.DataFrame({"station_id": ["a", "b", "far"], "in_core": [True, True, False]})
    daily = pd.concat([pd.DataFrame({"station_id": s, "date": dates, "complete": True,
                                     "fwi": [10.0 * x + off for x in level]}) for s, off in (("a", 0), ("b", 2), ("far", 90))])
    c = compare_levels(levels, daily, stations, "13")
    assert c["days"] == 12 and c["spearman_level_vs_core_median_fwi"] == pytest.approx(1.0)
    assert c["by_level"][3] == {"days": 3, "core_median_fwi": 31.0, "core_max_fwi": 32.0}  # the far station is ignored
    assert c["high_levels_with_core_median_fwi_high_or_above"] == 1.0


def test_past_fires_get_the_weather_of_their_start_day(portal, tmp_path: Path):
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    fetch_all(tmp_path, ("effis.burnt_areas", *FIRE_WEATHER_SOURCES[:3]))
    for a in ("effis.burnt_areas", "meteofrance.fire_weather", "fire_weather.events"):
        stage(a, TERR, root=tmp_path)
    ev = read_staged(TERR.id, "stg_wildfire_event_weather", tmp_path).set_index("scenario_id")
    assert ev.loc["effis_101", "station_id"] == "13000001" and ev.loc["effis_101", "date"] == "2020-07-10"
    assert ev.loc["effis_101", "distance_km"] == pytest.approx(4.6, abs=0.1)  # centre of the burnt area to station A
    assert np.isnan(ev.loc["effis_102", "fwi"])  # 2024: no weather observed in the fixture
    q = qa(tmp_path, "stg_wildfire_event_weather")
    assert q["linked"] == 1 and q["unlinked"] == 1
