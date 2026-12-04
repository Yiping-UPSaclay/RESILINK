"""The lab's one map component (ADR-0009 rule 4): base map, layer panel by group, legend with units, zoom hints,
layers above the viewer's tier listed as hidden, and an asset card when an asset is clicked.

Layers come from vector tiles when the release has them (Martin), else from the release table for small releases
(``GEOJSON_MAX_COORDS``). The tilesets, their zoom ranges and classes are read from ``configs/layers.yaml``, so the
panel and the tiles cannot drift apart. Values shown on the map come from stored results only (invariant I1).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pydeck as pdk
import shapely
import streamlit as st

from lib import style
from lib.context import Context
from lib.render import GEOJSON_MAX_COORDS, _mvt, geo, grid_corners, served_tilesets, view_state
from resilink.experiments.runner import get_release
from resilink.io.paths import load_yaml

GROUPS = ("Context", "Networks", "Hazard", "Results")


@dataclass(frozen=True)
class Item:
    id: str
    group: str
    label: str
    tier: str
    kind: str  # outline | network | flood | fire | zones | grid
    tileset: str | None = None
    table: str | None = None
    select: dict[str, tuple[str, ...]] | None = None
    minzoom: int = 0
    color: tuple[int, int, int] = (120, 120, 120)


@st.cache_data(show_spinner=False)
def items() -> list[Item]:
    ts = load_yaml("configs/layers.yaml")["tilesets"]

    def net(i: str, label: str, system: str) -> Item:
        sel = {k: tuple(v) for k, v in ts[i]["select"].items()}
        return Item(i, "Networks", label, ts[i]["tier"], "network", tileset=i, select=sel, minzoom=ts[i]["zooms"][0],
                    color=style.SYSTEM_COLORS[system])

    return [
        Item("communes", "Context", "Communes", ts["admin"]["tier"], "outline", tileset="admin", table="admin_areas",
             minzoom=ts["admin"]["zooms"][0], color=style.COMMUNE_COLOR),
        Item("grid", "Context", "Population, 200 m cells", "public", "grid"),
        net("elec_hv", "Electricity, high voltage", "elec"),
        net("elec_mv", "Electricity, MV lines", "elec"),
        net("elec_mvlv", "Electricity, MV/LV substations", "elec"),
        net("gas_tx", "Gas transmission", "gas"),
        net("telecom", "Mobile telecom", "telecom"),
        Item("flood", "Hazard", "Flood scenario", ts["hazard_flood"]["tier"], "flood", tileset="hazard_flood",
             table="hazard_footprints", minzoom=ts["hazard_flood"]["zooms"][0], color=style.FLOOD_COLOR),
        Item("fire", "Hazard", "Past fires (EFFIS)", ts["hazard_wildfire"]["tier"], "fire", tileset="hazard_wildfire",
             table="hazard_footprints", minzoom=ts["hazard_wildfire"]["zooms"][0], color=style.FIRE_COLOR),
        Item("zones", "Hazard", "Wildfire hazard map (DDTM 13)", ts["wildfire_zones"]["tier"], "zones",
             tileset="wildfire_zones", table="hazard_zones", minzoom=ts["wildfire_zones"]["zooms"][0],
             color=style.ZONE_STOPS[4][1]),
        Item("results", "Results", "Run result per cell", "internal", "grid"),
    ]


def _fallback(release: str, it: Item, i: int, notes: list[str]) -> list[pdk.Layer]:
    """The item drawn from the release table (small releases without tiles)."""
    out: list[pdk.Layer] = []
    if it.kind == "outline":
        g = geo(release, "admin_areas")
        g = g[g["level"] == "commune"] if "level" in g else g
        frames = [(g, "outline")]
    else:
        frames = []
        for table, classes in (it.select or {}).items():
            g = geo(release, table)
            frames.append((g[g["class"].isin(classes)], table))
    for g, kind in frames:
        coords = int(shapely.get_num_coordinates(g.geometry.to_numpy()).sum())
        if coords > GEOJSON_MAX_COORDS:
            notes.append(f"{it.label}: {len(g):,} features need vector tiles (`resilink tiles build {release}`).")
            continue
        if kind == "outline":
            out.append(pdk.Layer("GeoJsonLayer", id=f"{it.id}-{i}", data=g[["name", "geometry"]].__geo_interface__,
                                 filled=False, get_line_color=[*it.color, 200], line_width_min_pixels=1))
        elif kind == "edges":
            df = pd.DataFrame({"rid": g["rid"], "class": g["class"],
                               "path": [list(map(list, ls.coords)) for ls in g.geometry]})
            out.append(pdk.Layer("PathLayer", id=f"{it.id}-e{i}", data=df, get_path="path",
                                 get_color=[*it.color, 230], width_min_pixels=2, pickable=True))
        else:
            df = pd.DataFrame({"rid": g["rid"], "name": g["name"].fillna(""), "class": g["class"],
                               "lon": g.geometry.x, "lat": g.geometry.y})
            out.append(pdk.Layer("ScatterplotLayer", id=f"{it.id}-n{i}", data=df, get_position=["lon", "lat"],
                                 get_fill_color=[*it.color, 230], get_radius=60, radius_min_pixels=3, pickable=True))
    return out


def _flood_fallback(release: str, scenario: str, i: int, notes: list[str]) -> list[pdk.Layer]:
    g = geo(release, "hazard_footprints")
    g = g[g["scenario_id"] == scenario]
    if int(shapely.get_num_coordinates(g.geometry.to_numpy()).sum()) > GEOJSON_MAX_COORDS:
        notes.append(f"Flood {scenario}: too detailed without vector tiles (`resilink tiles build {release}`).")
        return []
    return [pdk.Layer("GeoJsonLayer", id=f"flood-{i}", data=g[["band", "im_max", "geometry"]].__geo_interface__,
                      filled=True, get_fill_color=style.flood_color_js(), get_line_color=[*style.FLOOD_COLOR, 160],
                      line_width_min_pixels=0.5, pickable=True)]


def _fire_fallback(release: str, scenario: str | None, i: int, notes: list[str]) -> list[pdk.Layer]:
    """Burnt areas of the release's wildfire events from the table (releases without tiles)."""
    rel = get_release(release)
    if not rel.has("hazard_scenarios"):
        return []
    hz = rel.read("hazard_scenarios")
    g = geo(release, "hazard_footprints")
    g = g[g["scenario_id"].isin(hz.loc[hz["hazard"] == "wildfire", "scenario_id"])]
    if not len(g):
        notes.append("This release has no wildfire events.")
        return []
    if int(shapely.get_num_coordinates(g.geometry.to_numpy()).sum()) > GEOJSON_MAX_COORDS:
        notes.append(f"Past fires: too detailed without vector tiles (`resilink tiles build {release}`).")
        return []
    return [pdk.Layer("GeoJsonLayer", id=f"fire-{i}", data=g[["scenario_id", "geometry"]].__geo_interface__,
                      filled=True, get_fill_color=style.fire_color_js(scenario), get_line_color=[*style.FIRE_COLOR, 200],
                      line_width_min_pixels=0.5, pickable=True)]


@st.cache_data(show_spinner=False)
def hazards_of(release: str) -> dict[str, int]:
    """How many scenarios of each hazard the release holds, and its hazard-map zones (key ``zones``)."""
    rel = get_release(release)
    out: dict[str, int] = {}
    if rel.has("hazard_scenarios"):
        hz = rel.read("hazard_scenarios")
        if "hazard" in hz.columns:
            out.update({str(k): int(v) for k, v in hz["hazard"].value_counts().items()})
    if rel.has("hazard_zones"):
        out["zones"] = rel.manifest.tables["hazard_zones"].rows
    return out


def hazard_defaults(release: str) -> tuple[str, ...]:
    """Hazard layers drawn by default: the past fires when the release has a wildfire catalogue."""
    return ("fire",) if hazards_of(release).get("wildfire") else ()


def _zones_fallback(release: str, i: int, notes: list[str]) -> list[pdk.Layer]:
    """Hazard zones from the table (releases without tiles; a département's map needs its tiles)."""
    rel = get_release(release)
    if not rel.has("hazard_zones"):
        notes.append("This release has no wildfire hazard map.")
        return []
    g = geo(release, "hazard_zones")
    if int(shapely.get_num_coordinates(g.geometry.to_numpy()).sum()) > GEOJSON_MAX_COORDS:
        notes.append(f"Wildfire hazard map: {len(g):,} zones need vector tiles (`resilink tiles build {release}`).")
        return []
    return [pdk.Layer("GeoJsonLayer", id=f"zones-{i}", data=g[["class", "class_code", "geometry"]].__geo_interface__,
                      filled=True, get_fill_color=style.zone_color_js(), stroked=False, pickable=True)]


def _grid(release: str, values: pd.Series | None, i: int) -> tuple[pdk.Layer, float, float]:
    cells = grid_corners(release)
    raw = (cells["cell_id"].map(values) if values is not None else cells["pop"]).fillna(0.0).to_numpy(dtype=float)
    top = raw.max() if raw.max() > 0 else 1.0
    data = pd.DataFrame({"id": cells["cell_id"], "x": cells["lon"], "y": cells["lat"],
                         "value": np.round(raw, 4), "v": np.round(raw / top, 3)})
    if values is not None:
        data = data[data["value"] > 0]  # cells without any result stay clear
    layer = pdk.Layer("GridCellLayer", id=f"grid-{i}", data=data, get_position=["x", "y"], cell_size=200,
                      extruded=False, get_fill_color=style.result_color_js(), pickable=True, opacity=0.6)
    return layer, float(raw.min()), float(top)


def map_view(ctx: Context, key: str, *, default: Sequence[str] = ("communes", "elec_hv", "gas_tx"),
             scenarios: Sequence[str] = (), scenario: str | None = None, results: pd.Series | None = None,
             results_label: str = "Run result", focus: tuple[float, float, float] | None = None,
             extra_layers: Sequence[pdk.Layer] = (), extra_legend: str = "") -> dict[str, Any] | None:
    """Draw the map with its panel; return the properties of the clicked asset, if any."""
    release = ctx.release_id
    if release is None:
        st.info("No release yet.")
        return None
    tiles = served_tilesets(release)
    synthetic = release.startswith("synthetic-")
    state = view_state(geo(release, "grid_cells"))
    if focus is not None:
        state.longitude, state.latitude, state.zoom = focus
    left, panel = st.columns([4, 1])
    chosen: list[Item] = []
    hidden: list[str] = []
    legend: list[str] = []
    zoom_hints: list[str] = []
    with panel:
        st.markdown("**Layers**")
        for group in GROUPS:
            group_items = [it for it in items() if it.group == group and (it.id != "results" or results is not None)]
            if not group_items:
                continue
            st.caption(group)
            for it in group_items:
                ok = synthetic or ctx.allows(it.tier)
                label = results_label if it.id == "results" else it.label
                on = st.checkbox(label, value=ok and it.id in default, key=f"{key}-{it.id}", disabled=not ok)
                if not ok:
                    hidden.append(f"{it.label} ({it.tier})")
                elif on:
                    chosen.append(it)
                    if it.tileset and it.tileset in tiles_or_split(tiles) and it.minzoom > state.zoom:
                        zoom_hints.append(f"{it.label}: zoom in to see it (from zoom {it.minzoom})")
        flood_on = any(it.id == "flood" for it in chosen)
        if flood_on and scenarios:
            scenario = st.selectbox("Scenario", list(scenarios), key=f"{key}-scenario",
                                    index=list(scenarios).index(scenario) if scenario in scenarios else 0)
    notes: list[str] = []
    layers: list[pdk.Layer] = []
    for i, it in enumerate(chosen):
        if it.kind == "grid":
            layer, lo, hi = _grid(release, results if it.id == "results" else None, i)
            layers.insert(0, layer)
            legend.append(style.ramp_legend(lo, hi, results_label if it.id == "results" else "People per 200 m cell"))
        elif it.kind == "flood":
            if not scenario:
                continue
            name = f"hazard_flood_{scenario}"
            if name in tiles:
                layers.append(_mvt(release, name, tiles[name], i, filled=True, get_fill_color=style.flood_color_js(),
                                   get_line_color=[*style.FLOOD_COLOR, 160], line_width_min_pixels=0.5))
            else:
                layers += _flood_fallback(release, scenario, i, notes)
            legend.append(style.flood_legend(scenario))
        elif it.kind == "fire":
            if it.tileset in tiles:
                layers.append(_mvt(release, it.tileset, tiles[it.tileset], i, filled=True,
                                   get_fill_color=style.fire_color_js(scenario),
                                   get_line_color=[*style.FIRE_COLOR, 200], line_width_min_pixels=0.5))
            else:
                layers += _fire_fallback(release, scenario, i, notes)
            legend.append(style.fire_legend(scenario))
        elif it.kind == "zones":
            if it.tileset in tiles:
                layers.insert(0, _mvt(release, it.tileset, tiles[it.tileset], i, filled=True,
                                      get_fill_color=style.zone_color_js(), stroked=False))
            else:
                layers += _zones_fallback(release, i, notes)
            legend.append(style.zone_legend())
        elif it.tileset in tiles:
            if it.kind == "outline":
                layers.append(_mvt(release, it.tileset, tiles[it.tileset], i, filled=False,
                                   get_line_color=[*it.color, 200], line_width_min_pixels=1, pickable=False))
            else:
                layers.append(_mvt(release, it.tileset, tiles[it.tileset], i, get_line_color=style.system_color_js(),
                                   get_fill_color=style.system_color_js(), line_width_min_pixels=1.5,
                                   point_radius_min_pixels=3, point_radius_units="'pixels'"))
            legend.append(style.swatch(it.color, it.label, "line" if it.kind == "outline" else "square"))
        else:
            layers += _fallback(release, it, i, notes)
            legend.append(style.swatch(it.color, it.label, "line" if it.kind == "outline" else "square"))
    layers += list(extra_layers)
    with panel:
        if legend or extra_legend:
            st.markdown("**Legend**")
            st.html("".join(legend) + extra_legend)
        for h in zoom_hints:
            st.caption(f"↘ {h}")
        if hidden:
            st.caption("Hidden at your clearance: " + "; ".join(hidden))
    with left:
        for n in notes:
            st.caption(n)
        deck = pdk.Deck(layers=layers, initial_view_state=state, map_style=None,
                        tooltip={"text": "{name} {rid} {class} {id} {value} {band}"})
        event = st.pydeck_chart(deck, on_select="rerun", selection_mode="single-object", key=f"deck-{key}")
    picked = _picked(event)
    if picked and picked.get("rid") and (synthetic or ctx.allows("internal")):
        _asset_card(picked)
    return picked


def tiles_or_split(tiles: dict[str, dict]) -> set[str]:
    """Tileset names served, with split tilesets (hazard_flood_<scenario>) also under their base name."""
    return set(tiles) | {"hazard_flood" for n in tiles if n.startswith("hazard_flood_")}


def _picked(event: Any) -> dict[str, Any] | None:
    try:
        objects = event.selection["objects"]
    except (AttributeError, KeyError, TypeError):
        return None
    for objs in (objects or {}).values():
        if objs:
            obj = objs[0]
            return dict(obj.get("properties", obj)) if isinstance(obj, dict) else None
    return None


def _asset_card(p: dict[str, Any]) -> None:
    with st.container(border=True):
        st.markdown(f"**{p.get('name') or p['rid']}** · {style.SYSTEM_LABELS.get(p.get('layer', ''), p.get('layer', ''))}"
                    f" · `{p.get('class', '')}`")
        st.caption(p["rid"])
        a, b = st.columns(2)
        if a.button("Open object", key=f"card-object-{p['rid']}", type="primary"):
            from lib.objects import open_object

            kind = "line" if p.get("src_rid") or str(p.get("class", "")).startswith(("line_", "cable_", "pipeline_",
                                                                                     "backhaul_")) else "asset"
            open_object(kind, p["rid"], st.session_state.get("release"))
        if b.button("Its dependencies (Network)", key=f"card-{p['rid']}"):
            st.session_state["network_asset"] = p["rid"]
            st.switch_page("views/network.py")
