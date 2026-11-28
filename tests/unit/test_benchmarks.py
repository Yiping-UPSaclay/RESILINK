"""Proving ground (P1e): observed truth, scores, and a run scored end to end on a small territory."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

from resilink.benchmarks import Benchmark, _metrics, list_scores, observed_down, score_benchmark
from resilink.io import geoparquet as gpq
from resilink.io.release import publish_release
from resilink.io.results import ResultsStore

TRUTH = {"table": "obs_mobile_outages_test", "node_class": "mobile_site", "reason": "INT",
         "baseline": [date(2026, 10, 11), date(2026, 10, 13)], "window": [date(2026, 10, 14), date(2026, 10, 15)]}


def test_scores_are_hand_checkable():
    m = _metrics(np.array([0.9, 0.1, 0.8, 0.2]), np.array([1, 0, 0, 1]))
    assert m["auc"] == 0.75  # positives ranked 4 and 2 of 4: (6 - 3) / (2 x 2)
    assert m["brier"] == pytest.approx(0.325) and m["brier_skill"] == pytest.approx(-0.3)  # base rate 0.5
    assert m["predicted"] == 2.0 and m["observed"] == 2
    assert _metrics(np.zeros(3), np.zeros(3, dtype=int))["auc"] is None  # nothing went down: no ranking to score


def obs(rows: list[tuple[str, str, str]]) -> pd.DataFrame:
    return pd.DataFrame([{"day": pd.Timestamp(d), "rid": r, "reason": why, "code_insee": "13001"} for d, r, why in rows])


def test_a_site_counts_as_down_when_newly_down_in_the_window():
    o = obs([("2026-10-11", "a", "INT"), ("2026-10-12", "a", "INT"), ("2026-10-12", "b", "INT"),
             ("2026-10-13", "c", "INT"),                               # c down on the eve: not the event's
             ("2026-10-14", "c", "INT"), ("2026-10-14", "d", "INT"),   # d newly down
             ("2026-10-15", "e", "MAINT"),                             # maintenance is not an outage
             ("2026-10-15", "x", "INT")])                              # x is outside the population
    y, info = observed_down(o, Benchmark.model_validate({
        "id": "t", "event": {"name": "t", "start": "2026-10-14", "end": "2026-10-14"}, "territory": "t",
        "release": "t-2026.10.0", "run": {"experiment_prefix": "t"}, "truth": TRUTH, "scores": []}).truth,
        population={"a", "b", "c", "d", "e"})
    assert y.to_dict() == {"a": 0, "b": 0, "c": 0, "d": 1, "e": 0}
    assert info["already_down_on_eve"] == 1
    assert info["background_new_per_day"] == 1.0  # baseline: b new on the 12th, c new on the 13th
    assert info["expected_background"] == 2.0 and info["excess_over_background"] == -1.0


def test_a_run_is_scored_end_to_end_and_listed(tmp_path: Path):
    crs = "EPSG:2154"
    sites = [("telecom.mobile_site:anfr:0130000001-20801", 1000), ("telecom.mobile_site:anfr:0130000002-20801", 3000),
             ("telecom.mobile_site:anfr:0130000003-20810", 6000), ("telecom.mobile_site:anfr:0130000004-20810", 8000)]
    nodes = gpd.GeoDataFrame({"rid": [r for r, _ in sites], "k": np.arange(4, dtype=np.uint32), "layer": "telecom",
                              "class": "mobile_site", "in_core": True, "geometry": [Point(x, 500) for _, x in sites]},
                             crs=crs)
    communes = gpd.GeoDataFrame({"admin_id": ["admin.commune:cog2026:13001", "admin.commune:cog2026:13002"],
                                 "level": "commune", "code": ["13001", "13002"], "in_core": True,
                                 "geometry": [box(0, 0, 5000, 1000), box(5000, 0, 10000, 1000)]}, crs=crs)
    publish_release("tst-2026.10.0", {"nodes": (nodes, "internal"), "admin_areas": (communes, "public")},
                    territory={"id": "tst"}, root=tmp_path)
    store = ResultsStore(tmp_path)
    stats = pd.DataFrame({"scenario_id": "s_rp10", "rid": nodes["rid"], "p_down": [0.9, 0.1, 0.6, 0.0],
                          "mean_downtime_h": 1.0})
    exposure = pd.DataFrame({"scenario_id": ["s_rp10"], "asset_rid": [sites[0][0]], "asset_kind": ["node"],
                             "im_type": ["depth_m"], "im_value": [1.0], "method": ["point_in_polygon"],
                             "exposed_length_m": [0.0]})
    with store.writer("run-0000000000000001") as w:
        w.table("node_stats", stats)
        w.table("exposure", exposure)
        w.json("manifest", {"run_id": "run-0000000000000001", "release_id": "tst-2026.10.0",
                            "config": {"experiment": "tst_flood", "release": "tst-2026.10.0"},
                            "finished_at": "2026-10-20T00:00:00+00:00", "tables": w.tables})
    staging = tmp_path / "staging" / "tst"
    staging.mkdir(parents=True)
    o = gpd.GeoDataFrame({"day": pd.to_datetime(["2026-10-14", "2026-10-15"]), "rid": [sites[0][0], sites[2][0]],
                          "reason": "INT", "code_insee": ["13001", "13002"],
                          "geometry": [Point(1000, 500), Point(6000, 500)]}, crs=crs)
    gpq.write_canonical(o, staging / "obs_mobile_outages_test.parquet", table="obs", release_id="staging:tst",
                        schema_version="1.0.0")
    gpq.write_table(pd.DataFrame({"catnat_id": ["X1"], "code_insee": ["13001"]}), staging / "stg_catnat_decrees.parquet")
    bm = Benchmark.model_validate({
        "id": "tst_flood", "event": {"name": "test", "start": "2026-10-14", "end": "2026-10-15", "decrees": ["X1"]},
        "territory": "tst", "release": "tst-2026.10.0", "run": {"experiment_prefix": "tst_flood"}, "truth": TRUTH,
        "scores": ["auc"]})
    s = score_benchmark(bm, root=tmp_path)
    assert s.run_id == "run-0000000000000001" and s.truth["observed"] == 2
    assert s.truth["observed_in_decree_communes"] == 1
    a = s.scenarios["s_rp10"]["all"]
    assert a["auc"] == 1.0 and a["predicted"] == pytest.approx(1.6)  # both sites down ranked above the two up
    assert s.scenarios["s_rp10"]["in_mapped_flood_zone"]["sites"] == 1  # only the first site is exposed
    assert [x.release_id for x in list_scores(tmp_path)] == ["tst-2026.10.0"]
    assert "p_down" not in s.path.read_text(encoding="utf-8")  # aggregates only, never per-site values
