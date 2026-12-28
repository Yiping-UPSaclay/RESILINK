"""Objects in the UI (ADR-0010): open any object from any page, through the same ops agents use (invariant I7).

``open_object`` remembers the object and switches to the Object page; ``current_object`` reads it back. Pages call
the ``objects.*`` and ``lineage.graph`` ops as the signed-in human, at the clearance of the context bar.
"""

from __future__ import annotations

import getpass
from typing import Any

import streamlit as st

from lib import style
from lib.context import Context
from resilink.domain.vocab import Tier
from resilink.objects import load_ontology
from resilink.ops import OpDenied, SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context

OBJECT_PAGE = "views/object.py"
KEY = "object"


def ops_context(ctx: Context) -> Any:
    load_builtin_ops()
    return make_context(f"human:{getpass.getuser()}", tier=Tier.parse(ctx.clearance), autonomy=SideEffect.READ)


def run_op(name: str, payload: dict[str, Any], ctx: Context) -> Any | None:
    """An op's output, or None after a warning when the clearance does not allow it."""
    try:
        return call(name, payload, ops_context(ctx)).output
    except OpDenied as exc:
        st.warning(f"Hidden at your clearance: {exc}")
        return None


def open_object(type_id: str, object_id: str, release: str | None = None) -> None:
    st.session_state[KEY] = {"type": type_id, "id": str(object_id), "release": release}
    st.switch_page(OBJECT_PAGE)


def current_object() -> dict[str, Any] | None:
    return st.session_state.get(KEY)


def clicked(event: Any) -> dict[str, Any] | None:
    """The object clicked on a map drawn with ``on_select="rerun"`` (its data row), or None."""
    try:
        objects = event.selection["objects"]
    except (AttributeError, KeyError, TypeError):
        return None
    for objs in (objects or {}).values():
        if objs and isinstance(objs[0], dict):
            return dict(objs[0].get("properties", objs[0]))
    return None


# The hover card of a map point, a pydeck tooltip. The markup is here and the rows give plain text (``hover_card``):
# Streamlit escapes every value it puts in, so a name from open data can never become markup (invariant I5).
_MUTED = "color:#5f6b7c"
CARD_TOOLTIP = {"html": (
    '<div style="font-weight:600;font-size:13px">{title}</div>'
    f'<div style="{_MUTED};margin-bottom:6px">{{card_kind}}</div>'
    f'<div style="display:flex;gap:14px;white-space:pre;line-height:1.5"><div style="{_MUTED}">{{card_labels}}</div>'
    "<div>{card_values}</div></div>"
    f'<div style="{_MUTED};margin-top:6px">{{card_hint}}</div>'), "style": {
    "backgroundColor": "#ffffff", "color": "#1c2127", "padding": "10px 12px", "borderRadius": "4px",
    "boxShadow": "0 2px 10px rgba(17, 20, 24, 0.35)", "fontSize": "12px"}}
_CARD_LABELS = {"layer": "system", "is_source": "supply source", "voltage_kv": "voltage", "p": "link probability",
                "rule_id": "rule", "distance_m": "distance", "length_m": "length"}
_CARD_WIDTH = 34  # characters: a card stays readable beside the pointer


def _card_value(name: str, value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if name == "layer":
        return style.SYSTEM_LABELS.get(str(value), str(value))
    if name == "class":
        return load_ontology().class_label(value)
    if name == "voltage_kv":
        return f"{float(value):g} kV"
    if name in ("distance_m", "length_m"):
        return f"{float(value):,.0f} m"
    if name == "p":
        return f"{float(value):.0%}"
    text = str(value).replace("_", " ") if name == "status" else " ".join(str(value).split())
    return text if len(text) <= _CARD_WIDTH else text[:_CARD_WIDTH - 1] + "\u2026"


def hover_card(kind: str, fields: dict[str, Any], hint: str = "Click to select") -> dict[str, str]:
    """An object's main information for ``CARD_TOOLTIP``, as columns of its map row; missing values are left out."""
    shown = {k: v for k, v in fields.items() if v not in (None, "", [])}
    return {"card_kind": kind, "card_hint": hint,
            "card_labels": "\n".join(_CARD_LABELS.get(k, k.replace("_", " ")) for k in shown),
            "card_values": "\n".join(_card_value(k, v) for k, v in shown.items())}


def open_button(label: str, type_id: str, object_id: str, release: str | None, key: str, **kw: Any) -> None:
    if st.button(label, key=key, **kw):
        open_object(type_id, object_id, release)
