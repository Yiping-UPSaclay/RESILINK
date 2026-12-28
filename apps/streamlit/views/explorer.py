"""Explorer (ADR-0010 rule 3): choose a kind of object, search and filter it down to a set, see the set as a table,
counts and a map, then open one object. Everything comes from the objects.* ops, as for an agent."""

from __future__ import annotations

import pandas as pd
import pydeck as pdk
import streamlit as st

from lib import style
from lib.context import get_context
from lib.objects import CARD_TOOLTIP, clicked, hover_card, open_object, run_op

LIMIT = 200

st.title("Explorer")
st.caption("Find anything the lab knows - assets, lines, hazard scenarios, releases, runs, sources, documents, "
           "evidence, rules, assumptions, proposals - then open it.")
ctx = get_context()
onto = run_op("objects.types", {}, ctx)
types = {t["id"]: t for t in onto.types}
order = list(types)
c1, c2 = st.columns([1, 2])
type_id = c1.selectbox("Kind of object", order, index=order.index("asset"), key="explorer-type",
                       format_func=lambda i: types[i]["label"])
t = types[type_id]
query = c2.text_input("Search", key=f"explorer-q-{type_id}",
                      placeholder="text in " + ", ".join(t["search"] or ["the title"]))
release = ctx.release_id if t["scope"] == "release" else None
st.caption(t["description"] + (f" In release **{release}** (sidebar)." if release else ""))

base = run_op("objects.search", {"type": type_id, "release": release, "query": query, "limit": 1}, ctx)
if base is None:
    st.stop()
filters: dict[str, list[str]] = {}
if t["filters"]:
    cols = st.columns(min(len(t["filters"]), 5))
    for col, prop in zip(cols, t["filters"][:5], strict=False):
        values = [f["value"] for f in base.facets.get(prop, [])]
        counts = {f["value"]: f["count"] for f in base.facets.get(prop, [])}
        chosen = col.multiselect(prop.replace("_", " "), values, key=f"explorer-f-{type_id}-{prop}",
                                 format_func=lambda v, c=counts: f"{v or '(empty)'} ({c.get(v, 0):,})")
        if chosen:
            filters[prop] = chosen
res = run_op("objects.search", {"type": type_id, "release": release, "query": query, "filters": filters,
                                 "limit": LIMIT, "with_geometry": bool(t["geometry"])}, ctx)
if res is None:
    st.stop()

st.markdown(f"**{res.total:,} {t['label'].lower()} objects**" + (f" · showing the first {LIMIT}" if res.total > LIMIT
                                                                   else ""))
if not res.objects:
    st.info("Nothing matches. Clear a filter or change the search.")
    st.stop()
rows = pd.DataFrame([{"title": o["title"], "id": o["id"], **o["summary"]} for o in res.objects])
left, right = st.columns([3, 2]) if t["geometry"] else (st.container(), None)
with left:
    event = st.dataframe(rows, hide_index=True, on_select="rerun", selection_mode="single-row",
                         key=f"explorer-table-{type_id}", height=420)
    picked = event.selection.rows[0] if event and event.selection and event.selection.rows else None
    if picked is not None:
        obj = res.objects[picked]
        if st.button(f"Open {obj['title'][:60]}", key="explorer-open", type="primary"):
            open_object(type_id, obj["id"], obj.get("release"))
    else:
        st.caption("Select a row to open the object.")
if right is not None:
    with right:
        pts = pd.DataFrame([{"lon": o.get("lon"), "lat": o.get("lat"), "title": o["title"], "id": o["id"],
                             "release": o.get("release"), "layer": o["summary"].get("layer"),
                             **hover_card(t["label"], o["summary"])}
                            for o in res.objects]).dropna(subset=["lon", "lat"])
        if len(pts):
            pts["color"] = [[*style.SYSTEM_COLORS.get(str(x), style.COMMUNE_COLOR), 220] for x in pts["layer"]]
            view = pdk.ViewState(latitude=float(pts["lat"].mean()), longitude=float(pts["lon"].mean()), zoom=8)
            layers = [pdk.Layer("ScatterplotLayer", id="explorer-points", data=pts, get_position=["lon", "lat"],
                                get_fill_color="color", radius_min_pixels=4, pickable=True, auto_highlight=True)]
            if picked is not None and res.objects[picked].get("lon") is not None:  # the row selected in the table
                sel = pd.DataFrame([{"lon": res.objects[picked]["lon"], "lat": res.objects[picked]["lat"]}])
                layers.append(pdk.Layer("ScatterplotLayer", id="explorer-selected", data=sel,
                                        get_position=["lon", "lat"], get_fill_color=[0, 0, 0, 0], stroked=True,
                                        get_line_color=[20, 20, 20, 255], line_width_min_pixels=3,
                                        radius_min_pixels=11))
            ev_map = st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=view, map_style=None,
                                              tooltip=CARD_TOOLTIP),
                                     on_select="rerun", selection_mode="single-object",
                                     key=f"explorer-map-{type_id}")
            hit = clicked(ev_map)
            if hit and hit.get("id") and st.button(f"Open {str(hit['title'])[:60]}", key="explorer-map-open",
                                                   type="primary"):
                open_object(type_id, hit["id"], hit.get("release"))
            st.caption(f"The {len(pts):,} objects listed, coloured by system. Point at one for its main information, click to open it; the row "
                       "selected in the table is ringed.")
facet = next((p for p in t["filters"] if base.facets.get(p)), None)
if facet:
    chosen = filters.get(facet)  # the facets are the choices: keep those of the set
    counts = pd.DataFrame([f for f in res.facets[facet] if f["count"] and (not chosen or f["value"] in chosen)],
                          columns=["value", "count"]).rename(columns={"value": facet})
    st.markdown(f"**By {facet.replace('_', ' ')}** (all {res.total:,} objects)")
    st.bar_chart(counts, x=facet, y="count", horizontal=True, height=min(60 + 26 * len(counts), 420))
