"""Exposure: the only place where hazard geometry meets asset geometry (rule R3).

Output contract (one row per exposed asset and scenario):
``scenario_id, asset_rid, asset_kind (node|edge), im_type, im_value, method, exposed_length_m``.

* A node takes the highest intensity of the footprints containing it (``point_in_polygon``).
* An edge takes the highest intensity of the footprints it meets (``max_along_line``, exact test).
* An edge's exposed length is measured on points every ``STEP_M`` metres along it: the share of points inside any
  footprint of the scenario times its length. Footprints of one scenario overlap (TRI depth classes of several
  rivers, D5); a point counts once however many cover it, so overlaps are never counted twice. The error is at
  most one step per flood boundary crossed.

Footprints are the query side of every spatial search, so GEOS prepares each polygon once (some TRI polygons
have 100,000 vertices); cutting lines by such polygons took minutes on Bouches-du-Rhône, sampling takes seconds.
Edge classes in ``skip_edge_classes`` (logical links, which no flood damages) are left out.

Plugin module: imports only ``resilink.plugin_api`` from the core (ADR-0008, import contract).
"""

from __future__ import annotations

from collections.abc import Collection

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from resilink.plugin_api import NetworkView, ReleaseView

COLUMNS = ["scenario_id", "asset_rid", "asset_kind", "im_type", "im_value", "method", "exposed_length_m"]
STEP_M = 10.0


def _exposed_lengths(geoms: np.ndarray, polys: np.ndarray, scen: np.ndarray) -> pd.DataFrame:
    """Per (scenario, edge index): exposed length from points every STEP_M along each line."""
    lengths = shapely.length(geoms)
    n = np.maximum(1, np.ceil(lengths / STEP_M)).astype(np.int64)
    owner = np.repeat(np.arange(len(geoms)), n)
    first = np.repeat(np.cumsum(n) - n, n)
    frac = (np.arange(len(owner)) - first + 0.5) / n[owner]
    pts = shapely.line_interpolate_point(geoms[owner], frac, normalized=True)
    pi, qi = shapely.STRtree(pts).query(polys, predicate="intersects")
    inside = pd.DataFrame({"scenario_id": scen[pi], "point": qi}).drop_duplicates()
    inside["edge"] = owner[inside["point"].to_numpy()]
    count = inside.groupby(["scenario_id", "edge"]).size().rename("inside").reset_index()
    count["exposed_length_m"] = count["inside"] / n[count["edge"]] * lengths[count["edge"]]
    return count[["scenario_id", "edge", "exposed_length_m"]]


def compute_exposure(release: ReleaseView, scenario_ids: list[str] | None = None,
                     skip_edge_classes: Collection[str] = ()) -> pd.DataFrame:
    scenarios = release.read("hazard_scenarios")
    foot: gpd.GeoDataFrame = release.read("hazard_footprints")
    if scenario_ids is not None:
        scenarios = scenarios[scenarios["scenario_id"].isin(scenario_ids)]
        foot = foot[foot["scenario_id"].isin(scenario_ids)]
    im_type = dict(zip(scenarios["scenario_id"], scenarios["im_type"], strict=True))
    nodes: gpd.GeoDataFrame = release.read("nodes")[["rid", "geometry"]]
    edges: gpd.GeoDataFrame = release.read("edges")[["rid", "class", "geometry"]]
    edges = edges[~edges["class"].isin(list(skip_edge_classes))]
    polys = foot.geometry.to_numpy()
    scen = foot["scenario_id"].to_numpy()
    im = foot["im_max"].to_numpy(dtype=float)

    out: list[pd.DataFrame] = []
    pi, ni = shapely.STRtree(nodes.geometry.to_numpy()).query(polys, predicate="intersects")
    if len(ni):
        hits = pd.DataFrame({"scenario_id": scen[pi], "asset_rid": nodes["rid"].to_numpy()[ni], "im_value": im[pi]})
        agg = hits.groupby(["scenario_id", "asset_rid"], as_index=False)["im_value"].max()
        out.append(agg.assign(asset_kind="node", method="point_in_polygon", exposed_length_m=0.0))

    egeom = edges.geometry.to_numpy()
    pi, ei = shapely.STRtree(egeom).query(polys, predicate="intersects")
    if len(ei):
        hits = pd.DataFrame({"scenario_id": scen[pi], "edge": ei, "im_value": im[pi]})
        agg = hits.groupby(["scenario_id", "edge"], as_index=False)["im_value"].max()
        touched = np.unique(ei)
        lengths = _exposed_lengths(egeom[touched], polys, scen)
        lengths["edge"] = touched[lengths["edge"].to_numpy()]
        agg = agg.merge(lengths, on=["scenario_id", "edge"], how="left").fillna({"exposed_length_m": 0.0})
        agg["exposed_length_m"] = agg["exposed_length_m"].round(1)
        agg["asset_rid"] = edges["rid"].to_numpy()[agg["edge"].to_numpy()]
        out.append(agg.drop(columns="edge").assign(asset_kind="edge", method="max_along_line"))
    if not out:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.concat(out, ignore_index=True)
    df["im_type"] = df["scenario_id"].map(im_type)
    df["im_value"] = df["im_value"].astype(float)
    return df[COLUMNS].sort_values(["scenario_id", "asset_rid"]).reset_index(drop=True)


def exposure_arrays(exposure: pd.DataFrame, net: NetworkView, scenario_id: str) -> tuple[np.ndarray, np.ndarray]:
    node_im = np.zeros(net.n)
    edge_im = np.zeros(net.e)
    ex = exposure[exposure["scenario_id"] == scenario_id]
    nodes = ex[ex["asset_kind"] == "node"]
    edges = ex[ex["asset_kind"] == "edge"]
    node_im[[net.index[r] for r in nodes["asset_rid"]]] = nodes["im_value"].to_numpy()
    edge_im[[net.edge_index[r] for r in edges["asset_rid"]]] = edges["im_value"].to_numpy()
    return node_im, edge_im
