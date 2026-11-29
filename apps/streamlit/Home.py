"""RESILINK lab (ADR-0009): the router. One page config, the navigation by section, and the shared context bar
(clearance, territory release, run) in the sidebar; the pages themselves are in ``views/``.

Run: ``uv run streamlit run apps/streamlit/Home.py``. Maps need the tiles for large releases (Martin, P1c)."""

from __future__ import annotations

import streamlit as st

from lib.context import context_bar

st.set_page_config(page_title="RESILINK lab", page_icon=":material/hub:", layout="wide")

PAGES = {
    "Lab": [
        st.Page("views/overview.py", title="Overview", icon=":material/public:", default=True),
        st.Page("views/copilot.py", title="Copilot", icon=":material/forum:"),
    ],
    "Territory": [
        st.Page("views/territory.py", title="Territory overview", icon=":material/map:"),
        st.Page("views/data.py", title="Data & QA", icon=":material/dataset:"),
        st.Page("views/network.py", title="Network", icon=":material/hub:"),
    ],
    "Analysis": [
        st.Page("views/risk.py", title="Risk", icon=":material/monitoring:"),
    ],
    "Governance": [
        st.Page("views/review.py", title="Review", icon=":material/fact_check:"),
        st.Page("views/knowledge.py", title="Knowledge", icon=":material/menu_book:"),
        st.Page("views/ops_console.py", title="Ops console", icon=":material/terminal:"),
    ],
}

nav = st.navigation(PAGES)
context_bar()
nav.run()
