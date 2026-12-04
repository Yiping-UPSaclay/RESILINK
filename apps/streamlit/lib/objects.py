"""Objects in the UI (ADR-0010): open any object from any page, through the same ops agents use (invariant I7).

``open_object`` remembers the object and switches to the Object page; ``current_object`` reads it back. Pages call
the ``objects.*`` and ``lineage.graph`` ops as the signed-in human, at the clearance of the context bar.
"""

from __future__ import annotations

import getpass
from typing import Any

import streamlit as st

from lib.context import Context
from resilink.domain.vocab import Tier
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


def open_button(label: str, type_id: str, object_id: str, release: str | None, key: str, **kw: Any) -> None:
    if st.button(label, key=key, **kw):
        open_object(type_id, object_id, release)
