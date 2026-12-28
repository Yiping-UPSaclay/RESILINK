"""One context for every page (ADR-0009 rule 1): clearance, territory release and run, chosen once in the sidebar.

``context_bar()`` draws the choices (the router calls it on every page); ``get_context()`` reads them, with defaults
when a page runs alone (tests). A page asks for another release or run with ``request()``: the request is applied
at the start of the next run, before the widgets exist (Streamlit forbids changing a widget's value afterwards).
"""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

from lib.session import TIERS, allowed
from resilink.domain.vocab import Tier
from resilink.io.paths import data_root
from resilink.io.release import list_releases
from resilink.io.results import ResultsStore
from resilink.synthetic import ensure_synthetic_release

NO_RUN = "(none)"


@dataclass(frozen=True)
class Context:
    clearance: str
    release_id: str | None
    run_id: str | None

    def allows(self, tier: str) -> bool:
        return allowed(tier, self.clearance)

    @property
    def real_territory(self) -> bool:
        return bool(self.release_id) and not self.release_id.startswith("synthetic-")


@st.cache_resource(show_spinner=False)
def _synthetic_ready(root: str) -> bool:  # keyed by the data root
    ensure_synthetic_release()
    return True


@st.cache_data(ttl=30, show_spinner=False)
def releases() -> list[str]:
    """Release ids, real territories first (latest first), the synthetic test territory last."""
    _synthetic_ready(str(data_root()))
    ids = [m.release_id for m in list_releases()]
    real = sorted((r for r in ids if not r.startswith("synthetic-")), reverse=True)
    return real + [r for r in ids if r.startswith("synthetic-")]


@st.cache_data(ttl=30, show_spinner=False)
def runs_of(release_id: str, clearance: str) -> list[dict]:
    """Finished runs on a release that may be named at this clearance, latest first."""
    runs = [r for r in ResultsStore().visible_runs(Tier.parse(clearance)) if r["release"] == release_id]
    return sorted(runs, key=lambda r: r["created"] or "", reverse=True)


def request(release_id: str | None = None, run_id: str | None = None) -> None:
    """Ask for another release (and run) from inside a page; applied on the next run."""
    if release_id:
        st.session_state["release_request"] = release_id
    if run_id:
        st.session_state["run_request"] = run_id


def _settle() -> None:
    """Apply requests and fill or repair the choices, before any widget is drawn."""
    ss = st.session_state
    ss.setdefault("clearance", "internal")
    opts = releases()
    if "release_request" in ss:
        ss["release"] = ss.pop("release_request")
        ss.pop("run", None)
    # values change only when they must: after the widgets exist (a page calling get_context), Streamlit refuses it
    if ss.get("release") not in opts and ss.get("release") != (want := opts[0] if opts else None):
        ss["release"] = want
    runs = [r["run_id"] for r in runs_of(ss["release"], ss["clearance"])] if ss.get("release") else []
    if "run_request" in ss:
        ss["run"] = ss.pop("run_request")
    if ss.get("run") not in [*runs, NO_RUN]:
        ss["run"] = runs[0] if runs else NO_RUN


def get_context() -> Context:
    _settle()
    ss = st.session_state
    return Context(clearance=ss["clearance"], release_id=ss["release"], run_id=None if ss["run"] == NO_RUN else ss["run"])


def context_bar() -> Context:
    """The sidebar choices shared by all pages."""
    _settle()
    opts = releases()
    with st.sidebar:
        st.selectbox("Your clearance", TIERS, key="clearance",
                     help="Layers and results above your clearance are hidden, and listed as hidden.")
        st.selectbox("Territory release", opts, key="release",
                     format_func=lambda r: f"{r} (test territory)" if r.startswith("synthetic-") else r)
        runs = runs_of(st.session_state["release"], st.session_state["clearance"]) if st.session_state["release"] else []
        labels = {r["run_id"]: f"{r['run_id']} · {r['experiment']}" for r in runs}
        st.selectbox("Run", [*labels, NO_RUN], key="run", format_func=lambda r: labels.get(r, r),
                     help="The experiment whose results the analysis pages show.")
    return get_context()
