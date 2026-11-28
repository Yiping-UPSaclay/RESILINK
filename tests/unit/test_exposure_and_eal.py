"""Exposure counts overlapping footprints once (D7); expected annual loss is integrated per scenario set."""

from __future__ import annotations

from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, box

from resilink.engine.episode import compute_metrics
from resilink.hazards.exposure import compute_exposure
from resilink.plugin_api import ScenarioInfo


class FakeRelease:
    def __init__(self, tables: dict) -> None:
        self.tables = tables

    def read(self, table: str):
        return self.tables[table].copy()


def release() -> FakeRelease:
    crs = "EPSG:2154"
    foot = gpd.GeoDataFrame({
        "scenario_id": ["s1", "s1", "s2"], "band": ["0-0.5", "1-2", "0-0.5"], "im_min": [0.0, 1.0, 0.0],
        "im_max": [0.5, 2.0, 0.5],
        "geometry": [box(0, -10, 600, 10), box(400, -10, 1000, 10), box(0, -10, 100, 10)],  # s1 overlaps 400-600
    }, crs=crs)
    return FakeRelease({
        "hazard_scenarios": pd.DataFrame({"scenario_id": ["s1", "s2"], "im_type": "depth_m"}),
        "hazard_footprints": foot,
        "nodes": gpd.GeoDataFrame({"rid": ["a.b:x:n1", "a.b:x:n2"], "geometry": [Point(500, 0), Point(5000, 0)]}, crs=crs),
        "edges": gpd.GeoDataFrame({"rid": ["a.c:x:e1", "a.l:x:e2"], "class": ["cable", "logical"],
                                   "geometry": [LineString([(0, 0), (2000, 0)]), LineString([(0, 5), (900, 5)])]}, crs=crs),
    })


def test_overlapping_footprints_count_once_and_intensity_is_the_deepest():
    ex = compute_exposure(release()).set_index(["scenario_id", "asset_rid"])
    e1 = ex.loc[("s1", "a.c:x:e1")]
    assert e1["im_value"] == 2.0 and e1["method"] == "max_along_line"
    assert e1["exposed_length_m"] == pytest.approx(1000, abs=10)  # union of 0-600 and 400-1000, not 1200
    assert ex.loc[("s2", "a.c:x:e1"), "exposed_length_m"] == pytest.approx(100, abs=10)
    assert ex.loc[("s1", "a.b:x:n1"), "im_value"] == 2.0  # inside both polygons: the deeper one
    assert ("s1", "a.b:x:n2") not in ex.index


def test_skipped_edge_classes_are_not_intersected():
    ex = compute_exposure(release(), skip_edge_classes=["logical"])
    assert "a.l:x:e2" not in set(ex["asset_rid"])
    assert "a.l:x:e2" in set(compute_exposure(release())["asset_rid"])


def test_eal_is_integrated_per_set_and_summed():
    scen = [ScenarioInfo("r10", 10.0, "river"), ScenarioInfo("r100", 100.0, "river"), ScenarioInfo("s100", 100.0, "sea")]
    loss = {"r10": 10.0, "r100": 100.0, "s100": 50.0}
    rows = [(s, o, i, "elec", loss[sc.scenario_id], loss[sc.scenario_id])
            for s, sc in enumerate(scen) for o in range(2) for i in range(2)]
    losses = pd.DataFrame(rows, columns=["s", "o", "i", "sector", "loss_total", "loss_direct"])
    m = compute_metrics(SimpleNamespace(scenarios=scen, outer=2, inner=2), losses)
    eal = m[(m["metric"] == "eal") & (m["sector"] == "all")]["value"]
    sets = m[(m["metric"] == "eal_set") & (m["sector"] == "all")].set_index("scenario_id")["value"]
    river = (0.1 - 0.01) * (10 + 100) / 2 + 0.01 * 100  # A-RISK-01 trapezoid + flat tail
    assert sets["river"] == pytest.approx(river) and sets["sea"] == pytest.approx(0.01 * 50)
    assert len(eal) == 1 and eal.iloc[0] == pytest.approx(river + 0.5)
    assert np.isclose(sets.sum(), eal.iloc[0])
