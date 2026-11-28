"""P1e observed events, offline against the mock portal: CatNat decrees per commune batch (Géorisques API) and a
dated series of ARCEP outage files (data.gouv.fr API v2), staged with their repairs."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd

import resilink.etl.adapters  # noqa: F401  (registers the adapters)
from resilink.etl.contracts import load_sources
from resilink.etl.snapshot import fetch_snapshot
from resilink.etl.staging import stage
from tests.etl_fixtures import TERR, TERRITORY_SOURCES, fetch_all


def _territory(tmp_path: Path) -> None:
    fetch_all(tmp_path, TERRITORY_SOURCES)
    stage("ign.admin_express", TERR, root=tmp_path)


def test_catnat_decrees_are_fetched_for_the_core_communes_and_staged(portal, tmp_path: Path):
    _territory(tmp_path)
    snap, _ = fetch_snapshot(load_sources()["georisques.catnat"], TERR, root=tmp_path)
    calls = [q for q in portal.seen if q["path"].endswith("/gaspar/catnat") and q.get("code_insee") != "75056"]
    assert [c["code_insee"] for c in calls] == ["13001,13002"]  # the core's communes, in one request
    assert snap.rows == 2 and snap.metadata.fields  # the describe probe gave the record fields (drift gate)
    stage("georisques.catnat", TERR, root=tmp_path)
    df = pd.read_parquet(tmp_path / "staging" / "tst" / "stg_catnat_decrees.parquet")
    assert list(df["code_insee"]) == ["13002", "13001"]  # by event start
    flood = df[df["catnat_id"] == "INTE2628736A"].iloc[0]
    assert flood["start"] == pd.Timestamp("2026-10-18") and flood["jo_published"] == pd.Timestamp("2026-10-28")


def test_outage_days_are_merged_repaired_and_staged(portal, tmp_path: Path):
    _territory(tmp_path)
    spec = load_sources()["arcep.outages_2026_10"]
    snap, _ = fetch_snapshot(spec, TERR, root=tmp_path)
    raw = snap.metadata.raw
    assert snap.rows == 6 and raw["checksum_changed"] == []
    assert len(raw["missing_days"]) == 29 - 3 and "2026-10-14" not in raw["missing_days"]  # recorded, not invented
    assert {f.name for f in snap.metadata.fields} >= {"jour", "station_anfr", "raison", "departement"}
    rec = stage("arcep.outages_2026_10", TERR, root=tmp_path)[0]
    out = gpd.read_parquet(tmp_path / "staging" / "tst" / "obs_mobile_outages_2026_10.parquet")
    assert len(out) == 5 and rec.qa["departement_codes_with_spaces_repaired"] == 4  # the 84 record is left out
    assert set(out["rid"].dropna()) == {"telecom.mobile_site:anfr:0132290004-20801",
                                        "telecom.mobile_site:anfr:0132290006-20815",  # "Free" is Free Mobile
                                        "telecom.mobile_site:anfr:0042290001-20820"}  # leading zeros restored
    assert out["rid"].isna().sum() == 1 and rec.qa["records_without_anfr_id"] == 1
    assert out.crs.to_epsg() == 2154 and out["in_core"].all()
    assert sorted(out["day"].dt.strftime("%m-%d").unique()) == ["10-13", "10-14", "10-15"]
