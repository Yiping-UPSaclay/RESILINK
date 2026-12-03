"""Territory overview (ADR-0009): the release in figures, its latest campaign (tier-aware), and the map."""

from __future__ import annotations

import json

import streamlit as st

from lib import style
from lib.context import get_context
from lib.mapview import hazard_defaults, hazards_of, map_view
from resilink.io.paths import data_root
from resilink.io.release import load_release
from resilink.io.results import ResultsStore

ctx = get_context()
if ctx.release_id is None:
    st.info("No release yet.")
    st.stop()
rel = load_release(ctx.release_id)
m = rel.manifest
qa = (m.qa or {}).get("status", "-")
st.title(m.territory.get("name", ctx.release_id))
st.markdown(f"`{ctx.release_id}` · QA **{str(qa).upper()}** · content hash `{m.content_hash()[:12]}`")


@st.cache_data(show_spinner=False)
def figures(release_id: str) -> dict:
    r = load_release(release_id)
    nodes = r.read("nodes")
    grid = r.read("grid_cells")
    return {"by_system": nodes["layer"].value_counts().to_dict(), "cells": len(grid), "pop": float(grid["pop"].sum())}


f = figures(ctx.release_id)
cols = st.columns(5)
for col, system in zip(cols, ("elec", "gas", "telecom"), strict=False):
    col.metric(style.SYSTEM_LABELS[system] + " assets", f"{f['by_system'].get(system, 0):,}")
cols[3].metric("Inhabited 200 m cells", f"{f['cells']:,}")
cols[4].metric("Population", style.fmt_number(f["pop"]))
hz_counts = hazards_of(ctx.release_id)
parts = []
if hz_counts.get("flood"):
    parts.append(f"{hz_counts['flood']} flood scenarios (Floods Directive TRI)")
if hz_counts.get("wildfire"):
    parts.append(f"{hz_counts['wildfire']} past fires (EFFIS, since 2016)")
if hz_counts.get("zones"):
    parts.append(f"the wildfire hazard map ({hz_counts['zones']:,} zones, DDTM 13)")
if parts:
    st.markdown("**Hazards in this release:** " + " · ".join(parts) + ". On the map below: *Layers → Hazard*.")
if hz_counts.get("wildfire"):
    st.page_link("views/fire_weather.py", label="Fire weather - today, tomorrow and past days", icon="🔥")

st.subheader("Latest campaign")
if ctx.run_id is None:
    st.caption("No run on this release yet.")
elif not (ctx.allows("internal") or not ctx.real_territory):
    st.caption("Risk results are internal: raise your clearance to see them.")
else:
    store = ResultsStore()
    man = store.manifest(ctx.run_id)
    met = store.read(ctx.run_id, "metrics")
    eal = met[(met["metric"] == "eal")].set_index("sector")
    st.caption(f"`{ctx.run_id}` · {man['config']['experiment']} · {man['cascade_simulations']:,} simulated worlds")
    cs = st.columns(4)
    for col, sector in zip(cs, ("all", "elec", "gas", "telecom"), strict=False):
        if sector in eal.index:
            r = eal.loc[sector]
            col.metric(f"Expected annual loss · {sector}", style.fmt_number(r["value"]),
                       help=f"people-hours a year; 5-95 %: {style.fmt_band(r['value'], r['p05'], r['p95'])}")
    bench = sorted((data_root() / "benchmarks").glob(f"*/{ctx.run_id}.json"))
    if bench:
        b = json.loads(bench[-1].read_text(encoding="utf-8"))
        aucs = [v["all"].get("auc") for v in b["scenarios"].values() if v["all"].get("auc") is not None]
        st.caption(f"Scored against **{b['event']['name']}**: {b['truth']['observed']} sites observed down; "
                   f"AUC {min(aucs):.2f}-{max(aucs):.2f} across scenarios (0.5 = chance)." if aucs else "")

st.subheader("Map")
hz = rel.read("hazard_scenarios") if rel.has("hazard_scenarios") else None
scen = sorted(hz.loc[hz["hazard"] == "flood", "scenario_id"]) if hz is not None else []  # the flood layer's choice
map_view(ctx, "territory", default=("communes", "elec_hv", "gas_tx", "telecom", *hazard_defaults(ctx.release_id)),
         scenarios=scen)

st.subheader("More")
c1, c2, c3 = st.columns(3)
c1.page_link("views/data.py", label="Data & QA - tables, sources, quality gates", icon="🗂️")
c2.page_link("views/network.py", label="Network - an asset and its dependencies", icon="🔗")
c3.page_link("views/risk.py", label="Risk - losses and disruption by scenario", icon="📈")
