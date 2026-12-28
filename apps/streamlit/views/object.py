"""Object (ADR-0010 rule 3): one page for every kind of object - its properties, every link it has (each linked
object opens here too), a map for geographic objects, its lineage, and what can be done with it."""

from __future__ import annotations

import json

import pandas as pd
import pydeck as pdk
import streamlit as st

from lib import style
from lib.context import get_context, request
from lib.objects import CARD_TOOLTIP, clicked, current_object, hover_card, open_object, run_op

ctx = get_context()
obj = current_object()
if not obj:
    st.title("Object")
    st.info("Open an object from the Explorer, from a map (click an asset) or from a link on another object.")
    if st.button("Go to the Explorer", type="primary"):
        st.switch_page("views/explorer.py")
    st.stop()

release = obj.get("release") or ctx.release_id
out = run_op("objects.get", {"type": obj["type"], "id": obj["id"], "release": release}, ctx)
if out is None:
    st.stop()
st.title(out.title)
st.caption(f"{out.label} · `{out.id}`" + (f" · release {out.release}" if out.release else "") + " · "
           + style.TIER_BADGES.get(out.tier, out.tier))
st.markdown(out.description)

props = pd.DataFrame([{"property": k.replace("_", " "),
                       "value": ", ".join(map(str, v)) if isinstance(v, list) else str(v)}
                      for k, v in out.properties.items() if v not in (None, "", [])])
if out.geometry and out.geometry.get("lon") is not None:
    left, right = st.columns([3, 2])
else:
    left, right = st.container(), None
with left:
    st.dataframe(props, hide_index=True, key="object-props", height=min(38 + 35 * len(props), 460))
if right is not None:
    with right:  # the object, and what it relies on or supports, with links weighted by probability
        g = out.geometry
        pts = [{"lon": g["lon"], "lat": g["lat"], "title": out.title, "color": [20, 20, 20, 255], "r": 7,
                "id": out.id, "type": out.type, "release": out.release,
                **hover_card(f"{out.label} (this object)", dict(list(out.properties.items())[:6]), "")}]
        lines = []
        for link in out.links:
            if link["link"] != "relies_on" or not link.get("count"):
                continue
            rel = run_op("objects.links", {"type": out.type, "id": out.id, "release": release,
                                           "link": "relies_on", "direction": link["direction"], "limit": 25}, ctx)
            for o in (rel.objects if rel else []):
                if o.get("lon") is None:
                    continue
                pts.append({"lon": o["lon"], "lat": o["lat"], "title": o["title"], "r": 5,
                            "color": [*style.SYSTEM_COLORS.get(str(o["summary"].get("layer")), style.COMMUNE_COLOR),
                                      220], "id": o["id"], "type": o["type"], "release": o.get("release"),
                            **hover_card(f"{link['target_label']} · {link['label']}",
                                         {**{k: o.get(k) for k in ("p", "distance_m", "rule_id")}, **o["summary"]})})
                lines.append({"from": [g["lon"], g["lat"]], "to": [o["lon"], o["lat"]],
                              "w": 1 + 5 * float(o.get("p") or 0.0)})
        layers = [pdk.Layer("LineLayer", id="object-links", data=pd.DataFrame(lines), get_source_position="from",
                            get_target_position="to", get_color=[90, 90, 90, 160], get_width="w")] if lines else []
        layers.append(pdk.Layer("ScatterplotLayer", id="object-points", data=pd.DataFrame(pts),
                                get_position=["lon", "lat"], get_fill_color="color", get_radius="r",
                                radius_units="'pixels'", pickable=True, auto_highlight=True))
        ev_map = st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(latitude=g["lat"],
                                                                                           longitude=g["lon"], zoom=13),
                                          map_style=None, tooltip=CARD_TOOLTIP),
                                 on_select="rerun", selection_mode="single-object", key="object-map")
        hit = clicked(ev_map)
        if hit and hit.get("id") and hit["id"] != out.id and st.button(
                f"Open {str(hit['title'])[:60]}", key="object-map-open", type="primary"):
            open_object(hit["type"], hit["id"], hit.get("release"))
        if lines:
            st.caption("Lines: what it relies on and what it supports, thicker for a likelier link. Point at one for "
                       "its main information, click to open it.")

st.subheader("Links")
tabs = [lk for lk in out.links if lk.get("count") or lk.get("hidden")]
empty = [lk for lk in out.links if not lk.get("count") and not lk.get("hidden")]
if tabs:
    for tab, link in zip(st.tabs([f"{lk['label']} ({lk['count']:,})" if lk.get("count") is not None
                                  else f"{lk['label']} (hidden)" for lk in tabs]), tabs, strict=True):
        with tab:
            if link.get("hidden"):
                st.caption(link["hidden"])
                continue
            res = run_op("objects.links", {"type": out.type, "id": out.id, "release": release,
                                           "link": link["link"], "direction": link["direction"], "limit": 100}, ctx)
            if res is None:
                continue
            extra = [c for c in ("p", "rule_id", "distance_m", "role") if res.objects and c in res.objects[0]]
            df = pd.DataFrame([{"title": o["title"], **{c: o.get(c) for c in extra}, "id": o["id"],
                                **{k: v for k, v in o["summary"].items() if k not in extra}} for o in res.objects])
            ev = st.dataframe(df, hide_index=True, on_select="rerun", selection_mode="single-row",
                              key=f"object-link-{link['link']}-{link['direction']}")
            sel = ev.selection.rows[0] if ev and ev.selection and ev.selection.rows else None
            if res.total > len(res.objects):
                st.caption(f"The first {len(res.objects)} of {res.total:,} {link['target_label'].lower()} objects.")
            if sel is not None:
                target = res.objects[sel]
                if st.button(f"Open {target['title'][:60]}", key=f"open-{link['link']}-{link['direction']}",
                             type="primary"):
                    open_object(res.target_type, target["id"], target.get("release"))
if empty:
    st.caption("No " + ", ".join(sorted({lk["label"] for lk in empty})) + ".")

with st.expander("Lineage: where it comes from, and what comes from it"):
    lin = run_op("lineage.graph", {"type": out.type, "id": out.id, "release": release, "depth": 2}, ctx)
    if lin is not None and len(lin.nodes) > 1:
        from lib.lineage import dot

        st.graphviz_chart(dot(lin.nodes, lin.edges, lin.root))
        if st.button("Open in the Lineage page", key="object-lineage"):
            st.switch_page("views/lineage.py")
    else:
        st.caption("No lineage recorded for this object.")

st.subheader("Actions")
acts = st.columns(3)
if out.type == "asset" and acts[0].button("Dependencies on the Network page", key="act-network"):
    st.session_state["network_asset"] = out.id
    st.switch_page("views/network.py")
if out.type == "run" and acts[0].button("Results on the Risk page", key="act-risk"):
    request(release_id=out.properties.get("release"), run_id=out.id)
    st.switch_page("views/risk.py")
if out.type == "release" and acts[0].button("Territory overview", key="act-territory"):
    request(release_id=out.id)
    st.switch_page("views/territory.py")
if out.type in ("rule", "assumption", "evidence", "document") and acts[0].button("See it on the Knowledge page",
                                                                                   key="act-knowledge"):
    st.switch_page("views/knowledge.py")
if out.type in ("evidence", "proposal") and out.properties.get("status") == "proposed" and acts[1].button(
        "Decide in the Review queue", key="act-review", type="primary"):
    st.switch_page("views/review.py")
if out.type == "rule" and (out.properties.get("status") == "evidence_backed"):
    acts[1].caption("Its backup prior is recomputed from its evidence by `resilink knowledge check`.")
with acts[2]:
    st.caption("Ask the Copilot about this object: it receives the object with your question.")
st.download_button("Download as JSON", json.dumps(out.model_dump(), ensure_ascii=False, indent=2, default=str),
                   file_name=f"{out.type}-{out.id.replace(':', '_')[:60]}.json", mime="application/json",
                   key="object-json")
