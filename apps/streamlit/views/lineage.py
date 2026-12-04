"""Lineage (ADR-0010 rule 3, Governance): where an object comes from and what comes from it - sources and documents,
releases and evidence, runs, rules, assumptions and scores - from the lineage.graph op."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from lib.context import get_context
from lib.lineage import dot
from lib.objects import current_object, open_object, run_op

LINEAGE_TYPES = ["run", "release", "benchmark_score", "rule", "assumption", "evidence", "document", "source"]

st.title("Lineage")
st.caption("Where things come from, and what comes from them: sources feed releases, releases feed runs, runs are "
           "scored; documents are quoted by evidence, which rules and assumptions cite. Upstream on the left.")
ctx = get_context()
types = {t["id"]: t for t in run_op("objects.types", {}, ctx).types}
obj = current_object()
if obj and obj["type"] in LINEAGE_TYPES:
    default_type, default_id = obj["type"], obj["id"]
elif ctx.run_id:
    default_type, default_id = "run", ctx.run_id
else:
    default_type, default_id = "release", ctx.release_id
c1, c2, c3 = st.columns([1, 3, 1])
type_id = c1.selectbox("Kind", LINEAGE_TYPES, index=LINEAGE_TYPES.index(default_type), key="lineage-type",
                       format_func=lambda i: types[i]["label"])
found = run_op("objects.search", {"type": type_id, "limit": 200}, ctx)
if found is None or not found.objects:
    st.info(f"No {types[type_id]['label'].lower()} objects at your clearance.")
    st.stop()
ids = [o["id"] for o in found.objects]
titles = {o["id"]: o["title"] for o in found.objects}
object_id = c2.selectbox("Object", ids, index=ids.index(default_id) if default_id in ids else 0, key=f"lineage-id-{type_id}",
                         format_func=lambda i: f"{titles[i]} ({i})" if titles[i] != i else i)
depth = c3.slider("Depth", 1, 4, 3, key="lineage-depth")
lin = run_op("lineage.graph", {"type": type_id, "id": object_id, "depth": depth}, ctx)
if lin is None:
    st.stop()
if len(lin.nodes) <= 1:
    st.info("No lineage recorded for this object.")
    st.stop()
st.graphviz_chart(dot(lin.nodes, lin.edges, lin.root), width="stretch")
st.caption("Blue: upstream (what it derives from) · black: the object · green: downstream (what derives from it). "
           "'+N more' stands for further objects of the same link.")
nodes = [n for n in lin.nodes if n.get("id") is not None]
table = pd.DataFrame([{"side": n["side"], "kind": n["label"], "title": n["title"], "id": n["id"],
                       "release": n.get("release")} for n in nodes])
ev = st.dataframe(table, hide_index=True, on_select="rerun", selection_mode="single-row", key="lineage-table")
sel = ev.selection.rows[0] if ev and ev.selection and ev.selection.rows else None
if sel is not None and st.button(f"Open {nodes[sel]['title'][:60]}", key="lineage-open", type="primary"):
    open_object(nodes[sel]["type"], nodes[sel]["id"], nodes[sel].get("release"))
