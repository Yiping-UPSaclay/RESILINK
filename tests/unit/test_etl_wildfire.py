"""W1 wildfire data: EFFIS burnt areas as an event catalogue, BDIFF fire records (session-bound export checked against
the request), the DDTM 13 aléa subi map. Offline, against the mock portal."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from resilink.etl.adapters.wildfire import FIRST_SEASON, last_complete_season
from resilink.etl.contracts import load_sources
from resilink.etl.snapshot import fetch_snapshot
from resilink.etl.staging import stage
from tests.etl_fixtures import TERR, TERRITORY_SOURCES, fetch_all


def staged(root: Path, table: str) -> pd.DataFrame:
    import geopandas as gpd

    path = root / "staging" / TERR.id / f"{table}.parquet"
    try:
        return gpd.read_parquet(path)
    except ValueError:  # not a geo table
        return pd.read_parquet(path)


def qa(root: Path, table: str) -> dict:
    return json.loads((root / "staging" / TERR.id / f"{table}.json").read_text(encoding="utf-8"))["qa"]


def test_a_season_counts_once_it_is_over():
    assert last_complete_season(pd.Timestamp("2026-10-31T23:00Z")) == 2025
    assert last_complete_season(pd.Timestamp("2026-11-01T00:00Z")) == 2026
    assert last_complete_season(pd.Timestamp("2027-03-01T00:00Z")) == 2026


def test_effis_fires_become_events_of_a_catalogue(portal, tmp_path: Path):
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    snap, _ = fetch_snapshot(load_sources()["effis.burnt_areas"], TERR, root=tmp_path)
    req = next(s for s in portal.seen if s["path"].endswith("/effis") and s.get("REQUEST") == "GetFeature"
               and "BBOX" in s)
    assert req["OUTPUTFORMAT"] == "geojson" and req["SRSNAME"] == "EPSG:4326" and req["SORTBY"] == "id"
    lat0, lon0 = (float(v) for v in req["BBOX"].split(",")[:2])
    assert 43 < lat0 < 44 and 5 < lon0 < 7  # WFS 2.0 order for EPSG:4326: latitude first
    raw = json.loads(Path(snap.path).read_text(encoding="utf-8"))
    assert raw["crs"]["properties"]["name"] == "urn:ogc:def:crs:OGC:1.3:CRS84"  # recorded although EFFIS sends none

    stage("effis.burnt_areas", TERR, root=tmp_path)
    scen = staged(tmp_path, "stg_wildfire_scenarios").set_index("scenario_id")
    foot = staged(tmp_path, "stg_wildfire_footprints")
    seasons = last_complete_season(snap.retrieved_at) - FIRST_SEASON + 1
    assert sorted(scen.index) == ["effis_101", "effis_102"]  # 103 lies beyond the buffer's rounded corner
    assert set(scen["set_kind"]) == {"event_catalogue"} and set(scen["hazard"]) == {"wildfire"}
    assert scen["annual_rate"].tolist() == pytest.approx([1 / seasons] * 2)
    assert scen["return_period_y"].tolist() == [float(seasons)] * 2
    assert scen.loc["effis_101", "core_area_ha"] == pytest.approx(200, rel=1e-3)  # wholly inside the core
    assert scen.loc["effis_102", "core_area_ha"] == pytest.approx(25, rel=1e-2)  # half of 50 ha
    assert scen.loc["effis_101", "fire_start"] == "2020-07-10T14:00" and scen.loc["effis_101", "season"] == 2020
    assert foot.crs.to_epsg() == 2154 and set(foot["im_max"]) == {1.0} and set(foot["band"]) == {"burnt"}
    q = qa(tmp_path, "stg_wildfire_footprints")
    assert q["dropped_outside_buffer"] == 1 and q["seasons"] == seasons and q["by_season"]["2020"]["events"] == 1


def test_bdiff_export_is_checked_against_the_request(portal, tmp_path: Path):
    snap, _ = fetch_snapshot(load_sources()["bdiff.incendies_13"], TERR, root=tmp_path)
    form = next(s for s in portal.seen if s["path"] == "/incendies")
    assert form["if[deprts][value]"] == "13" and form["if[periodeAnnees][anneeDeb]"] == "1973"
    assert snap.rows == 4 and snap.metadata.raw["selection"]["Département(s)"] == "13"
    assert "Surface parcourue (m2)" in {f.name for f in snap.metadata.fields}

    stage("bdiff.incendies", TERR, root=tmp_path)
    rec = staged(tmp_path, "stg_wildfire_records")
    assert list(rec["campaign"]) == [1975, 1990, 2020, 2024] and rec["area_m2"].iloc[2] == 1_800_000
    assert rec["cause"].tolist()[:2] == ["Malveillance", ""]
    reg = qa(tmp_path, "stg_wildfire_records")["regime"]
    # fires of 30 ha and more: 60 + 200 + 180 ha over campaigns 1975-2024 (50 years), 180 ha over 2016-2024 (9)
    assert reg["all"]["ha_per_year"] == pytest.approx(440 / 50) and reg["window"]["ha_per_year"] == pytest.approx(20)
    assert reg["historical_to_window_area_ratio"] == pytest.approx(0.44, abs=1e-3)


def test_a_lost_bdiff_session_is_refused(portal, tmp_path: Path):
    portal.bdiff_lose_session = True  # the export then holds the site's default selection
    with pytest.raises(ValueError, match="session was probably lost"):
        fetch_snapshot(load_sources()["bdiff.incendies_13"], TERR, root=tmp_path)


def test_alea_subi_becomes_hazard_zones(portal, tmp_path: Path):
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    fetch_snapshot(load_sources()["ddtm13.alea_subi"], TERR, root=tmp_path)
    stage("ddtm13.alea_subi", TERR, root=tmp_path)
    zones = staged(tmp_path, "stg_wildfire_hazard_zones").set_index("zone_id")
    assert list(zones.index) == ["1", "2", "3"] and list(zones["class_code"]) == [1, 4, 6]
    assert list(zones["class"]) == ["very_low", "high", "exceptional"] and zones.loc["2", "class_label"] == "Fort"
    assert qa(tmp_path, "stg_wildfire_hazard_zones")["km2_by_class"] == {"exceptional": 1.0, "high": 4.0, "very_low": 4.0}


def test_a_changed_alea_class_is_refused(portal, tmp_path: Path):
    portal.alea_wrong_label = True
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)
    fetch_snapshot(load_sources()["ddtm13.alea_subi"], TERR, root=tmp_path)
    with pytest.raises(ValueError, match="aléa subi classes changed"):
        stage("ddtm13.alea_subi", TERR, root=tmp_path)
