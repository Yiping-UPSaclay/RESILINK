"""RESILINK lab (ADR-0009): the router. One page config, the navigation by section, the shared context bar
(clearance, territory release, run) in the sidebar, and the Copilot as a side panel beside every page when AI is on
(decision D-UI); the pages themselves are in ``views/``.

Run: ``uv run streamlit run apps/streamlit/Home.py``. Maps need the tiles for large releases (Martin, P1c)."""

from __future__ import annotations

import streamlit as st

from lib import copilot
from lib.context import context_bar
from resilink.io.paths import load_env_file

load_env_file()  # keys in .env (git-ignored): the Copilot panel needs ANTHROPIC_API_KEY
st.set_page_config(page_title="RESILINK lab", page_icon=":material/hub:", layout="wide")

PAGES = {
    "Lab": [
        st.Page("views/overview.py", title="Overview", icon=":material/public:", default=True),
        st.Page("views/explorer.py", title="Explorer", icon=":material/travel_explore:"),
        st.Page("views/object.py", title="Object", icon=":material/category:"),
    ],
    "Territory": [
        st.Page("views/territory.py", title="Territory overview", icon=":material/map:"),
        st.Page("views/data.py", title="Data & QA", icon=":material/dataset:"),
        st.Page("views/network.py", title="Network", icon=":material/hub:"),
        st.Page("views/fire_weather.py", title="Fire weather", icon=":material/local_fire_department:"),
    ],
    "Analysis": [
        st.Page("views/risk.py", title="Risk", icon=":material/monitoring:"),
    ],
    "Governance": [
        st.Page("views/review.py", title="Review", icon=":material/fact_check:"),
        st.Page("views/knowledge.py", title="Knowledge", icon=":material/menu_book:"),
        st.Page("views/lineage.py", title="Lineage", icon=":material/account_tree:"),
        st.Page("views/ops_console.py", title="Ops console", icon=":material/terminal:"),
    ],
}

nav = st.navigation(PAGES)
context_bar()
if copilot.switch():
    main, side = st.columns([7, 3], gap="large")
    with side:  # drawn first: a page may stop its own script (st.stop) and must not take the panel with it
        copilot.panel(nav.title)
    with main:
        nav.run()
else:
    nav.run()
