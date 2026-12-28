"""Lab overview (ADR-0009 rule 2): France, with every territory that has a release, coloured by status; selecting one
sets the context and opens its overview. Below, the lab's status: releases, runs, scores, proof-of-concept criteria."""

from __future__ import annotations

import json

import geopandas as gpd
import pandas as pd
import pydeck as pdk
import shapely
import streamlit as st

from lib import style
from lib.context import get_context, releases, request, runs_of
from lib.mapview import hazards_of
from resilink.io.paths import data_root
from resilink.io.release import load_release

FRANCE = pdk.ViewState(latitude=46.4, longitude=2.6, zoom=4.6)

st.title("RESILINK lab")
st.caption("Risk and resilience of interdependent infrastructures - electricity, gas, telecom - on open data.")


@st.cache_data(ttl=60, show_spinner=False)
def scored_releases() -> set[str]:
    out = set()
    for p in (data_root() / "benchmarks").glob("*/*.json"):
        try:
            out.add(json.loads(p.read_text(encoding="utf-8"))["release_id"])
        except (OSError, ValueError, KeyError):
            continue
    return out


@st.cache_data(ttl=60, show_spinner=False)
def territories(clearance: str) -> pd.DataFrame:
    rows = []
    scored = scored_releases()
    for rid in releases():
        if rid.startswith("synthetic-"):
            continue
        rel = load_release(rid)
        runs = runs_of(rid, clearance)
        status = "scored" if rid in scored else "campaign" if runs else "release"
        name = rel.manifest.territory.get("name", rid)
        if rel.has("territory_extent"):
            ext = rel.read("territory_extent").to_crs(4326)
            for kind, geom in zip(ext["kind"], ext.geometry, strict=True):
                rows.append({"release_id": rid, "name": name, "kind": kind, "status": status, "runs": len(runs),
                             "geometry": shapely.simplify(geom, 0.003)})
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=4326) if rows else gpd.GeoDataFrame(
        columns=["release_id", "name", "kind", "status", "runs", "geometry"], geometry="geometry", crs=4326)


t = territories(get_context().clearance)
left, right = st.columns([3, 1])
with left:
    layers = []
    if len(t):
        for kind, alpha, width in (("buffer", 25, 1), ("core", 120, 2)):
            g = t[t["kind"] == kind].copy()
            g["fill"] = [[*style.STATUS_COLORS[s], alpha] for s in g["status"]]
            g["line"] = [[*style.STATUS_COLORS[s], 230] for s in g["status"]]
            layers.append(pdk.Layer("GeoJsonLayer", id=f"territories-{kind}", data=g.__geo_interface__,
                                    get_fill_color="properties.fill", get_line_color="properties.line",
                                    line_width_min_pixels=width, pickable=kind == "core"))
    event = st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=FRANCE, map_style=None,
                                     tooltip={"text": "{name}\n{release_id}"}),
                            on_select="rerun", selection_mode="single-object", key="france")
    try:
        picked = next((o[0] for o in event.selection["objects"].values() if o), None)
    except (AttributeError, KeyError, TypeError):
        picked = None
    if picked:
        request(release_id=picked.get("properties", picked).get("release_id"))
        st.switch_page("views/territory.py")
with right:
    st.markdown("**Territories**")
    st.html("".join(style.swatch(c, style.STATUS_LABELS[s]) for s, c in style.STATUS_COLORS.items()))
    if not len(t):
        st.caption("No real territory yet - only the synthetic test territory.")
    for rid, g in t.groupby("release_id", sort=False):
        row = g.iloc[0]
        hz = [h for h in ("flood", "wildfire") if hazards_of(rid).get(h)]
        st.markdown(f"**{row['name']}**  \n`{rid}` · {style.STATUS_LABELS[row['status']]}"
                    + (f"  \nhazards: {', '.join(hz)}" if hz else ""))
        if st.button("Open", key=f"open-{rid}"):
            request(release_id=rid)
            st.switch_page("views/territory.py")

st.divider()
progress = data_root() / "progress" / "progress.json"
crit = []
if progress.exists():
    crit = [c for c in json.loads(progress.read_text(encoding="utf-8")).get("acceptance", [])
            if c["id"].startswith("POC/")]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Real territories", t["release_id"].nunique() if len(t) else 0)
c2.metric("Runs on them", int(t.drop_duplicates("release_id")["runs"].sum()) if len(t) else 0)
c3.metric("Releases scored against an event", len(scored_releases()))
c4.metric("Proof-of-concept criteria met", f"{sum(c['status'] == 'met' for c in crit)} / {len(crit)}" if crit else "-")
if crit:
    with st.expander("Proof-of-concept criteria"):
        for c in crit:
            st.markdown(f"{'✅' if c['status'] == 'met' else '⬜'} **{c['id']}** {c['text']}")
