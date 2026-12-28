"""Network (blueprint §8, ADR-0009): one asset and its dependencies - what it relies on in other systems and what
relies on it, with the rule, mechanism and probability of each link (from a run's ``dependencies`` table), drawn as
arcs on the lab map. An asset clicked on any map opens here. Asset-level: internal tier on real territories."""

from __future__ import annotations

import time

import pandas as pd
import pydeck as pdk
import streamlit as st

from lib import style
from lib.context import get_context, runs_of
from lib.mapview import map_view
from lib.render import geo
from resilink.io.results import ResultsStore

ctx = get_context()
st.title("Network")
if ctx.release_id is None:
    st.info("No release yet.")
    st.stop()
if ctx.real_territory and not ctx.allows("internal"):
    st.warning("Assets and their dependencies are internal on real territories: raise your clearance to see them.")
    st.stop()
store = ResultsStore()
with_deps = [r["run_id"] for r in runs_of(ctx.release_id, ctx.clearance) if store.has_table(r["run_id"], "dependencies")]
if not with_deps:
    st.info("No run with dependencies on this release yet: run an experiment on it (`uv run resilink run <config>`).")
    st.stop()
run_id = ctx.run_id if ctx.run_id in with_deps else with_deps[0]
st.caption(f"dependencies inferred by run `{run_id}`" + ("" if run_id == ctx.run_id else " (the latest run with them)"))


@st.cache_data(show_spinner=False)
def nodes_of(release: str) -> pd.DataFrame:
    g = geo(release, "nodes")
    return pd.DataFrame({"rid": g["rid"], "name": g["name"].fillna(""), "layer": g["layer"], "class": g["class"],
                         "operator": g["operator"].fillna(""), "lon": g.geometry.x, "lat": g.geometry.y}).set_index("rid")


@st.cache_data(show_spinner=False)
def dependencies_of(run: str) -> pd.DataFrame:
    return ResultsStore().read(run, "dependencies")


nodes = nodes_of(ctx.release_id)
deps = dependencies_of(run_id)
involved = pd.Index(sorted(set(deps["dependent_rid"]) | set(deps["supporter_rid"])))
wanted = st.session_state.pop("network_asset", None)  # an asset clicked on another map
if wanted:  # widget values may be set before the widgets are drawn
    st.session_state["network-query"], st.session_state["network-class"] = wanted, "any"
c1, c2 = st.columns([2, 1])
query = c1.text_input("Find an asset (name or id)", key="network-query")
classes = sorted(nodes.loc[nodes.index.intersection(involved), "class"].unique())
cls = c2.selectbox("Class", ["any", *classes], key="network-class")
pool = nodes.loc[nodes.index.intersection(involved)]
if cls != "any":
    pool = pool[pool["class"] == cls]
if query:
    q = query.lower()
    pool = pool[pool.index.str.lower().str.contains(q, regex=False) | pool["name"].str.lower().str.contains(q, regex=False)]
if pool.empty:
    st.info("No asset with dependencies matches." if not wanted else f"`{wanted}` has no dependency in run `{run_id}`.")
    st.stop()
pool = pool.head(500)
if wanted in pool.index:
    st.session_state["network-asset"] = wanted
rid = st.selectbox(f"Asset ({len(pool)} shown)", pool.index, format_func=lambda r: f"{r} {nodes.at[r, 'name']}",
                   key="network-asset")

t0 = time.perf_counter()
asset = nodes.loc[rid]
cols = ["dependent_rid", "supporter_rid", "rule_id", "mechanism", "p", "distance_m"]
supporters = deps[deps["dependent_rid"] == rid][cols].sort_values("p", ascending=False)
dependents = deps[deps["supporter_rid"] == rid][cols].sort_values("p", ascending=False)
st.markdown(f"**{rid}** · {style.SYSTEM_LABELS.get(asset['layer'], asset['layer'])} · `{asset['class']}` · "
            f"{asset['name']} {asset['operator']}")
left, right = st.columns(2)
left.markdown(f"**Relies on** ({len(supporters)} candidate links)")
left.dataframe(supporters.drop(columns="dependent_rid").rename(columns={"supporter_rid": "supporter"}), hide_index=True)
right.markdown(f"**Relied on by** ({len(dependents)} candidate links)")
right.dataframe(dependents.drop(columns="supporter_rid").rename(columns={"dependent_rid": "dependent"}), hide_index=True)

links = pd.concat([supporters, dependents], ignore_index=True)
xy = nodes[["lon", "lat", "layer"]]
arcs = pd.DataFrame({
    "src": [list(xy.loc[s, ["lon", "lat"]]) for s in links["supporter_rid"]],
    "dst": [list(xy.loc[d, ["lon", "lat"]]) for d in links["dependent_rid"]],
    "color": [[*style.SYSTEM_COLORS.get(xy.at[s, "layer"], (100, 100, 100)), int(60 + 195 * p)]
              for s, p in zip(links["supporter_rid"], links["p"], strict=True)],
    "name": [f"{s} -> {d} p={p:.2f}" for s, d, p in zip(links["supporter_rid"], links["dependent_rid"], links["p"],
                                                       strict=True)],
})
ends = xy.loc[sorted(set(links["supporter_rid"]) | set(links["dependent_rid"]) | {rid})].reset_index()
ends["color"] = [[*style.SYSTEM_COLORS.get(lyr, (100, 100, 100)), 240] for lyr in ends["layer"]]
st.caption(f"dependency tree in {1000 * (time.perf_counter() - t0):.0f} ms")

extra = [pdk.Layer("ArcLayer", id="arcs", data=arcs, get_source_position="src", get_target_position="dst",
                   get_source_color="color", get_target_color="color", get_width=3, pickable=True),
         pdk.Layer("ScatterplotLayer", id="ends", data=ends[["rid", "lon", "lat", "color"]], get_position=["lon", "lat"],
                   get_fill_color="color", radius_min_pixels=5, pickable=True)]
legend = style.swatch((90, 90, 90), "Dependency arc, coloured by the supporter's system, opaque when probable")
map_view(ctx, "network", default=("communes", "elec_hv", "elec_mv", "elec_mvlv", "gas_tx", "telecom"), focus=(float(asset["lon"]), float(asset["lat"]), 13.0),
         extra_layers=extra, extra_legend=legend)
