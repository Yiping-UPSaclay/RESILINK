"""Shared rendering helpers: ViewSpec -> pydeck + Altair; cached release/geo loaders (UI only, no analytics).

Map layers come from vector tiles (PMTiles served by Martin, P1c) when the release has them and Martin answers;
otherwise from the release table as GeoJSON, which only small releases can afford (``GEOJSON_MAX`` features). A
layer above the viewer's clearance is never drawn. Run values (e.g. disruption probability per cell) colour the
200 m grid, sent with its id and value only. The base map is CARTO's (Positron or Dark Matter, following the
Streamlit theme; free for research up to 5 million requests a month, attribution kept): ``map_style=None``.
"""

from __future__ import annotations

import json
import math
import os
import urllib.request

import altair as alt
import geopandas as gpd
import numpy as np
import pandas as pd
import pydeck as pdk
import shapely
import streamlit as st

from lib.session import allowed
from resilink.etl.tiles import load_manifest
from resilink.experiments.runner import get_release
from resilink.io.paths import load_yaml
from resilink.views import ViewSpec, resolve

LAYER_COLORS = {"elec": [230, 159, 0], "gas": [0, 114, 178], "telecom": [204, 121, 167], "facility": [120, 120, 120]}
# pydeck turns every plain string argument into a deck.gl expression (it adds "@@=" itself); a literal string
# must be quoted, e.g. "'pixels'".
SYSTEM_COLOR_JS = ("properties.layer === 'elec' ? [230, 159, 0, 230] : properties.layer === 'gas' ? "
                   "[0, 114, 178, 230] : properties.layer === 'telecom' ? [204, 121, 167, 230] : [120, 120, 120, 230]")
MARTIN = os.environ.get("RESILINK_TILES_URL", "http://127.0.0.1:3000")
GEOJSON_MAX_COORDS = 300_000  # above this a layer is sent to the browser as vector tiles only


@st.cache_data(show_spinner=False)
def geo(release_id: str, table: str) -> gpd.GeoDataFrame:
    gdf = get_release(release_id).read(table)
    return gdf.to_crs(4326)


@st.cache_data(show_spinner=False)
def grid_corners(release_id: str) -> pd.DataFrame:
    """Each 200 m cell as its south-west corner in WGS84 (GridCellLayer draws the square): a few bytes per cell."""
    g = get_release(release_id).read("grid_cells")
    c = g.geometry.centroid
    corners = gpd.GeoSeries(gpd.points_from_xy(c.x - 100, c.y - 100), crs=g.crs).to_crs(4326)
    return pd.DataFrame({"cell_id": g["cell_id"].to_numpy(), "pop": g["pop"].to_numpy(),
                         "lon": corners.x.round(6).to_numpy(), "lat": corners.y.round(6).to_numpy()})


@st.cache_data(ttl=30, show_spinner=False)
def served_tilesets(release_id: str) -> dict[str, dict]:
    """Tilesets of the release that Martin serves now (empty when none were built or Martin is down)."""
    manifest = load_manifest(release_id)
    if not manifest:
        return {}
    try:
        with urllib.request.urlopen(f"{MARTIN}/catalog", timeout=1.0) as r:
            served = set(json.loads(r.read())["tiles"])
    except (OSError, ValueError, KeyError):
        return {}
    return {n: t for n, t in manifest["tilesets"].items() if f"{release_id}__{n}" in served}


def _ramp(values: np.ndarray) -> list[list[int]]:
    v = np.clip(np.nan_to_num(values.astype(float)), 0, None)
    v = v / v.max() if v.max() > 0 else v
    return [[int(255 * x), int(80 * (1 - x)), int(60 + 120 * (1 - x)), 200] for x in v]


def view_state(gdf: gpd.GeoDataFrame) -> pdk.ViewState:
    minx, miny, maxx, maxy = gdf.total_bounds
    span = max(maxx - minx, (maxy - miny) * 1.4, 1e-3)
    return pdk.ViewState(latitude=(miny + maxy) / 2, longitude=(minx + maxx) / 2,
                         zoom=float(np.clip(math.log2(360 / span) - 0.8, 4, 14)))


def _mvt(release_id: str, name: str, info: dict, i: int, **style) -> pdk.Layer:
    style.setdefault("pickable", True)
    return pdk.Layer("MVTLayer", id=f"mvt-{name}-{i}", data=f"{MARTIN}/{release_id}__{name}/{{z}}/{{x}}/{{y}}",
                     min_zoom=info["zooms"][0], max_zoom=info["zooms"][1], binary=False, **style)


def deck_layers(spec: ViewSpec, viewer: str = "internal") -> tuple[list[pdk.Layer], gpd.GeoDataFrame, list[str]]:
    """pydeck layers for the view, the frame to centre on, and notes on what could not be drawn."""
    layers: list[pdk.Layer] = []
    notes: list[str] = []
    config = load_yaml("configs/layers.yaml")["map_layers"]
    tiles = served_tilesets(spec.release)
    anchor = geo(spec.release, "grid_cells")
    drawn_tilesets: set[str] = set()
    for i, ml in enumerate(spec.map_layers):
        cfg = config[ml.layer_id]
        if not allowed(cfg["tier"], viewer) and not spec.release.startswith("synthetic-"):
            notes.append(f"{ml.layer_id} is {cfg['tier']}: not shown at clearance {viewer}")
            continue
        values = resolve(ml.color_by) if ml.color_by is not None else None
        col = ml.color_by.column if ml.color_by is not None else None
        if ml.layer_id == "population_grid":
            cells = grid_corners(spec.release)
            if values is not None:
                cells = cells.merge(values[["cell_id", col]], on="cell_id", how="left")
            raw = np.nan_to_num(cells[col if values is not None else "pop"].to_numpy(dtype=float))
            top = raw.max() if raw.max() > 0 else 1.0
            # short keys and the colour computed in the browser: 32,864 cells of Bouches-du-Rhône in ~2 MB
            data = pd.DataFrame({"id": cells["cell_id"], "x": cells["lon"], "y": cells["lat"],
                                 "value": np.round(raw, 4), "v": np.round(raw / top, 3)})
            layers.append(pdk.Layer("GridCellLayer", id=f"grid-{i}", data=data, get_position=["x", "y"], cell_size=200,
                                    extruded=False, get_fill_color="[255 * v, 80 * (1 - v), 60 + 120 * (1 - v), 200]",
                                    pickable=True, opacity=0.55))
            continue
        names = [f"hazard_flood_{ml.scenario_id}"] if ml.layer_id == "flood_footprints" and ml.scenario_id \
            else cfg.get("tilesets", [])
        if tiles and all(n in tiles for n in names):
            for n in names:
                if n in drawn_tilesets or not allowed(tiles[n]["tier"], viewer):
                    continue
                drawn_tilesets.add(n)
                if ml.layer_id == "flood_footprints":
                    layers.append(_mvt(spec.release, n, tiles[n], i, filled=True, get_fill_color=[30, 120, 220, 70],
                                       get_line_color=[30, 120, 220, 160], line_width_min_pixels=0.5))
                elif ml.layer_id == "communes":
                    layers.append(_mvt(spec.release, n, tiles[n], i, filled=False, get_line_color=[150, 150, 150, 200],
                                       line_width_min_pixels=1, pickable=False))
                else:
                    layers.append(_mvt(spec.release, n, tiles[n], i, get_line_color=SYSTEM_COLOR_JS,
                                       get_fill_color=SYSTEM_COLOR_JS, line_width_min_pixels=1.5,
                                       point_radius_min_pixels=3, point_radius_units="'pixels'"))
            continue
        table = cfg["table"]
        g = geo(spec.release, table)
        if ml.layer_id == "flood_footprints" and ml.scenario_id:
            g = g[g["scenario_id"] == ml.scenario_id]
        coords = int(shapely.get_num_coordinates(g.geometry.to_numpy()).sum())
        if coords > GEOJSON_MAX_COORDS:
            notes.append(f"{ml.layer_id}: {len(g):,} features ({coords:,} points) need vector tiles - run "
                         f"`resilink tiles build {spec.release}` and start Martin "
                         "(docker compose -f docker/compose.yaml --profile tiles up -d)")
            continue
        if ml.layer_id == "flood_footprints":
            layers.append(pdk.Layer("GeoJsonLayer", id=f"flood-{i}", data=g[["band", "geometry"]].__geo_interface__,
                                    pickable=True, filled=True, get_fill_color=[30, 120, 220, 70],
                                    get_line_color=[30, 120, 220, 160]))
        elif ml.layer_id == "communes":
            layers.append(pdk.Layer("GeoJsonLayer", id=f"communes-{i}", data=g[["name", "geometry"]].__geo_interface__,
                                    filled=False, get_line_color=[150, 150, 150, 200], line_width_min_pixels=1))
        elif ml.layer_id == "infrastructure_edges":
            g = g.assign(path=[list(map(list, ls.coords)) for ls in g.geometry],
                         color=[LAYER_COLORS.get(lyr, [100, 100, 100]) for lyr in g["layer"]])
            layers.append(pdk.Layer("PathLayer", id=f"edges-{i}", data=pd.DataFrame(g[["rid", "layer", "path", "color"]]),
                                    get_path="path", get_color="color", width_min_pixels=2, pickable=True))
        elif ml.layer_id == "infrastructure_nodes":
            df = pd.DataFrame({"rid": g["rid"], "name": g["name"], "layer": g["layer"], "class": g["class"],
                               "lon": g.geometry.x, "lat": g.geometry.y})
            if values is not None and "rid" in values.columns:
                df = df.merge(values[["rid", col]], on="rid", how="left")
                df["color"] = _ramp(df[col].to_numpy())
            else:
                df["color"] = [[*LAYER_COLORS.get(lyr, [100, 100, 100]), 220] for lyr in df["layer"]]
            layers.append(pdk.Layer("ScatterplotLayer", id=f"nodes-{i}", data=df, get_position=["lon", "lat"],
                                    get_fill_color="color", get_radius=90, radius_min_pixels=4, pickable=True))
    return layers, anchor, notes


def render_view(spec: ViewSpec, key: str, viewer: str = "internal") -> None:
    st.markdown(f"#### {spec.title}")
    if spec.narrative_md:
        st.markdown(spec.narrative_md)
    if spec.map_layers:
        layers, anchor, notes = deck_layers(spec, viewer)
        for note in notes:
            st.caption(note)
        st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=view_state(anchor), map_style=None,
                                 tooltip={"text": "{name} {rid} {class} {id} {value} {band}"}), key=f"deck-{key}")
    for j, ch in enumerate(spec.charts):
        df = resolve(ch.data)
        if ch.kind == "table":
            st.dataframe(df[[ch.x, ch.y]], hide_index=True)
            continue
        mark = alt.Chart(df).mark_bar() if ch.kind == "bar" else alt.Chart(df).mark_line(point=True)
        st.altair_chart(mark.encode(x=alt.X(ch.x, sort=None), y=ch.y, tooltip=[ch.x, ch.y]).properties(title=ch.title),
                        key=f"chart-{key}-{j}")
