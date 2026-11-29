"""Session-wide choices shared by every page (UI only)."""

from __future__ import annotations

import streamlit as st

from resilink.domain.vocab import Tier

TIERS = ["public", "internal", "restricted"]


def clearance() -> str:
    """The viewer's clearance, chosen in the sidebar and kept for the whole session (all pages)."""
    st.session_state.setdefault("clearance", "internal")
    return st.sidebar.selectbox("Your clearance", TIERS, key="clearance")


def allowed(tier: str, viewer: str) -> bool:
    return Tier.parse(tier) <= Tier.parse(viewer)
