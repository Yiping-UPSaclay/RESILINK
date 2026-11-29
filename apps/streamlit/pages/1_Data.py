"""Canonical view 1 (blueprint §8): what a release holds - tables, sources with date, licence and tier, QA gates,
and its layers on the map (vector tiles when built)."""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from lib.render import render_view, served_tilesets
from lib.session import allowed, clearance
from resilink.etl.contracts import load_sources
from resilink.etl.tiles import load_manifest
from resilink.io.release import list_releases, load_release
from resilink.synthetic import ensure_synthetic_release
from resilink.views import MapLayerSpec, ViewSpec

st.set_page_config(page_title="RESILINK · Data", layout="wide")
st.title("Data")
viewer = clearance()
ensure_synthetic_release()
releases = [m.release_id for m in list_releases()]
real = [i for i, r in enumerate(releases) if not r.startswith("synthetic-")]
release_id = st.selectbox("Release", releases, index=real[-1] if real else len(releases) - 1)
rel = load_release(release_id)
m = rel.manifest
qa = m.qa or {}

c1, c2, c3, c4 = st.columns(4)
c1.metric("Territory", m.territory.get("name", m.territory.get("id", "")))
c2.metric("QA", str(qa.get("status", "-")).upper())
c3.metric("Nodes", f"{m.tables['nodes'].rows:,}" if "nodes" in m.tables else "-")
c4.metric("Edges", f"{m.tables['edges'].rows:,}" if "edges" in m.tables else "-")
code = m.code
st.caption(f"content hash `{m.content_hash()[:16]}` · code {code.get('git_sha', '')[:8]}"
           f"{' (uncommitted changes)' if code.get('dirty') else ''} · schema {m.schema_version}")

st.subheader("Tables")
st.dataframe(pd.DataFrame([{"table": k, "rows": v.rows, "tier": v.sensitivity, "kind": v.kind, "sha256": v.sha256[:12]}
                           for k, v in sorted(m.tables.items())]), hide_index=True)


def snapshot_date(snapshot_id: str) -> str:
    hit = re.search(r"@(\d{4})(\d{2})(\d{2})T", snapshot_id)
    return f"{hit.group(1)}-{hit.group(2)}-{hit.group(3)}" if hit else ""


def feeds(staged: list[str]) -> str:
    """Release tables a source reaches, from the staged tables it fed (display only)."""
    out: set[str] = set()
    for t in staged:
        if t in m.tables:
            out.add(t)
        elif t == "stg_elec_enedis_totals":
            out.add("QA only")
        elif t == "stg_gas_distribution_lines":
            out.add("service_links")
        elif t.startswith("stg_hazard"):
            out.add("hazard footprints QA")
        elif t.startswith("stg_"):
            out.update({"nodes", "edges", "entity_xref"})
    return ", ".join(sorted(out))


st.subheader("Sources")
specs = load_sources()
rows = []
for snap in m.snapshots:
    source = snap.get("source", snap["id"].split("@", 1)[0])
    spec = specs.get(source)
    rows.append({"source": source, "provider": spec.provider if spec else "", "retrieved": snapshot_date(snap["id"]),
                 "licence": snap.get("licence", ""), "tier": spec.sensitivity if spec else "",
                 "feeds": feeds(snap.get("staged_tables", [])), "snapshot": snap["id"]})
st.dataframe(pd.DataFrame(rows), hide_index=True)

if qa.get("gates"):
    st.subheader("QA gates")
    gates = pd.DataFrame(qa["gates"])
    gates["result"] = gates["pass"].map({True: "pass", False: "FAIL"})
    st.dataframe(gates[["result", "id", "value", "minimum", "maximum", "text"]], hide_index=True)
    with st.expander("QA report"):
        st.json(qa.get("report", {}), expanded=False)

st.subheader("Map")
tiles = served_tilesets(release_id)
built = load_manifest(release_id)
if built and not tiles:
    st.caption("Tiles are built but Martin does not answer: docker compose -f docker/compose.yaml --profile tiles up -d")
if tiles:
    st.caption("Vector tiles: " + ", ".join(f"{n} ({t['tier']})" for n, t in sorted(tiles.items())
                                           if allowed(t["tier"], viewer)))
scenarios = sorted(rel.read("hazard_scenarios")["scenario_id"]) if rel.has("hazard_scenarios") else []
flood = st.selectbox("Flood scenario", ["none", *scenarios])
layers = [MapLayerSpec(layer_id="communes"), MapLayerSpec(layer_id="infrastructure_edges"),
          MapLayerSpec(layer_id="infrastructure_nodes")]
if flood != "none":
    layers.insert(1, MapLayerSpec(layer_id="flood_footprints", scenario_id=flood))
render_view(ViewSpec(title=f"{release_id}", release=release_id, map_layers=layers), key="datamap", viewer=viewer)
