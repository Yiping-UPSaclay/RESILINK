"""Data & QA (blueprint §8, ADR-0009): what the territory release holds - tables, sources with date, licence and
tier, QA gates - and its layers on the lab map."""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from lib import style
from lib.context import get_context
from lib.mapview import hazard_defaults, map_view
from lib.render import served_tilesets
from resilink.etl.contracts import load_sources
from resilink.etl.tiles import load_manifest
from resilink.io.release import load_release

ctx = get_context()
st.title("Data & QA")
if ctx.release_id is None:
    st.info("No release yet.")
    st.stop()
rel = load_release(ctx.release_id)
m = rel.manifest
qa = m.qa or {}

c1, c2, c3, c4 = st.columns(4)
c1.metric("Territory", m.territory.get("name", m.territory.get("id", "")))
c2.metric("QA", str(qa.get("status", "-")).upper())
c3.metric("Nodes", f"{m.tables['nodes'].rows:,}" if "nodes" in m.tables else "-")
c4.metric("Edges", f"{m.tables['edges'].rows:,}" if "edges" in m.tables else "-")
code = m.code
st.caption(f"`{ctx.release_id}` · content hash `{m.content_hash()[:16]}` · code {code.get('git_sha', '')[:8]}"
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
tiles = served_tilesets(ctx.release_id)
built = load_manifest(ctx.release_id)
if built and not tiles:
    st.caption("Tiles are built but Martin does not answer: `docker compose -f docker/compose.yaml --profile tiles up -d`")
elif tiles:
    st.caption("Vector tiles: " + ", ".join(f"{n} {style.TIER_BADGES.get(t['tier'], t['tier'])}"
                                           for n, t in sorted(tiles.items())))
hz = rel.read("hazard_scenarios") if rel.has("hazard_scenarios") else None
scen = sorted(hz.loc[hz["hazard"] == "flood", "scenario_id"]) if hz is not None else []  # the flood layer's choice
map_view(ctx, "data", default=("communes", "elec_hv", "gas_tx", "telecom", *hazard_defaults(ctx.release_id)),
         scenarios=scen)
