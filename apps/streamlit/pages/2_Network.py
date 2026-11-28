"""Canonical view 2 (blueprint §8): one asset and its dependencies - what it relies on in other systems and what
relies on it, with the rule, mechanism and probability of each link (from a run's ``dependencies`` table), drawn as
arcs over the network. Asset-level: internal tier on real territories."""

from __future__ import annotations

import time

import pandas as pd
import pydeck as pdk
import streamlit as st

from lib.render import LAYER_COLORS, deck_layers, geo, view_state
from lib.session import allowed, clearance
from resilink.io.release import list_releases
from resilink.io.results import ResultsStore
from resilink.synthetic import ensure_synthetic_release
from resilink.views import MapLayerSpec, ViewSpec

st.set_page_config(page_title="RESILINK · Network", layout="wide")
st.title("Network")
viewer = clearance()
ensure_synthetic_release()
store = ResultsStore()
runs = [r for r in store.list_runs() if store.has_table(r["run_id"], "dependencies")]
releases = sorted({r["release"] for r in runs} & {m.release_id for m in list_releases()})
if not releases:
    st.info("No run with dependencies yet. Run `uv run resilink demo` (or an experiment on a real release).")
    st.stop()
real = [i for i, r in enumerate(releases) if not r.startswith("synthetic-")]
release_id = st.selectbox("Release", releases, index=real[-1] if real else len(releases) - 1)
if not release_id.startswith("synthetic-") and not allowed("internal", viewer):
    st.warning("Assets and their dependencies are internal on real territories: raise your clearance to see them.")
    st.stop()
run = sorted((r for r in runs if r["release"] == release_id), key=lambda r: r["created"] or "")[-1]
st.caption(f"dependencies inferred by run `{run['run_id']}` ({run['experiment']})")


@st.cache_data(show_spinner=False)
def nodes_of(release: str) -> pd.DataFrame:
    g = geo(release, "nodes")
    return pd.DataFrame({"rid": g["rid"], "name": g["name"].fillna(""), "layer": g["layer"], "class": g["class"],
                         "operator": g["operator"].fillna(""), "lon": g.geometry.x, "lat": g.geometry.y})


@st.cache_data(show_spinner=False)
def dependencies_of(run_id: str) -> pd.DataFrame:
    return store.read(run_id, "dependencies")


nodes = nodes_of(release_id)
deps = dependencies_of(run["run_id"])
involved = set(deps["dependent_rid"]) | set(deps["supporter_rid"])
c1, c2 = st.columns([2, 1])
query = c1.text_input("Find an asset (name or id)", "")
classes = sorted(nodes.loc[nodes["rid"].isin(involved), "class"].unique())
cls = c2.selectbox("Class", ["any", *classes])
pool = nodes[nodes["rid"].isin(involved)]
if cls != "any":
    pool = pool[pool["class"] == cls]
if query:
    q = query.lower()
    pool = pool[pool["rid"].str.lower().str.contains(q, regex=False) | pool["name"].str.lower().str.contains(q, regex=False)]
if pool.empty:
    st.info("No asset with dependencies matches.")
    st.stop()
pool = pool.head(500)
rid = st.selectbox(f"Asset ({len(pool)} shown)", pool["rid"], format_func=lambda r: f"{r} {nodes.set_index('rid').at[r, 'name']}")

t0 = time.perf_counter()
asset = nodes.set_index("rid").loc[rid]
cols = ["dependent_rid", "supporter_rid", "rule_id", "mechanism", "p", "distance_m"]
supporters = deps[deps["dependent_rid"] == rid][cols].sort_values("p", ascending=False)
dependents = deps[deps["supporter_rid"] == rid][cols].sort_values("p", ascending=False)
st.markdown(f"**{rid}** · {asset['layer']} · {asset['class']} · {asset['name']} {asset['operator']}")
left, right = st.columns(2)
left.markdown(f"**Relies on** ({len(supporters)} candidate links)")
left.dataframe(supporters.drop(columns="dependent_rid").rename(columns={"supporter_rid": "supporter"}), hide_index=True)
right.markdown(f"**Relied on by** ({len(dependents)} candidate links)")
right.dataframe(dependents.drop(columns="supporter_rid").rename(columns={"dependent_rid": "dependent"}), hide_index=True)

links = pd.concat([supporters, dependents], ignore_index=True)
xy = nodes.set_index("rid")[["lon", "lat", "layer"]]
arcs = pd.DataFrame({
    "src": [list(xy.loc[s, ["lon", "lat"]]) for s in links["supporter_rid"]],
    "dst": [list(xy.loc[d, ["lon", "lat"]]) for d in links["dependent_rid"]],
    "color": [[*LAYER_COLORS.get(xy.at[s, "layer"], [100, 100, 100]), int(60 + 195 * p)]
              for s, p in zip(links["supporter_rid"], links["p"], strict=True)],
    "label": [f"{s} -> {d} p={p:.2f}" for s, d, p in zip(links["supporter_rid"], links["dependent_rid"], links["p"], strict=True)],
})
ends = xy.loc[sorted(set(links["supporter_rid"]) | set(links["dependent_rid"]) | {rid})].reset_index()
ends["color"] = [[*LAYER_COLORS.get(lyr, [100, 100, 100]), 240] for lyr in ends["layer"]]
st.caption(f"dependency tree in {1000 * (time.perf_counter() - t0):.0f} ms")

base, _, notes = deck_layers(ViewSpec(title="", release=release_id, map_layers=[
    MapLayerSpec(layer_id="communes"), MapLayerSpec(layer_id="infrastructure_edges")]), viewer)
for note in notes:
    st.caption(note)
layers = [*base,
          pdk.Layer("ArcLayer", id="arcs", data=arcs, get_source_position="src", get_target_position="dst",
                    get_source_color="color", get_target_color="color", get_width=3, pickable=True),
          pdk.Layer("ScatterplotLayer", id="ends", data=ends, get_position=["lon", "lat"], get_fill_color="color",
                    radius_min_pixels=5, pickable=True)]
state = view_state(geo(release_id, "grid_cells"))
state.latitude, state.longitude, state.zoom = float(asset["lat"]), float(asset["lon"]), 13.0
st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=state, map_provider=None,
                         tooltip={"text": "{label} {rid} {name}"}), key="netmap")
