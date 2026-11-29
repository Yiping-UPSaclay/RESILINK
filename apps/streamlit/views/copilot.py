"""Lab Copilot (ADR-0009: its own page in the Lab section): intent -> tools -> grounded answer + generated views.
With AI off (RESILINK_AI=off or no credentials) the same capabilities are on the other pages and the Ops console."""

from __future__ import annotations

import json
import os

import streamlit as st

from lib.context import get_context
from resilink.domain.vocab import Tier
from resilink_ai.policy import ai_enabled

st.title("Lab Copilot")
st.caption("Every number comes from the deterministic core; answers are grounding-checked and fully traced.")
ctx = get_context()
has_key = bool(os.environ.get("ANTHROPIC_API_KEY")) or os.environ.get("RESILINK_AI_FORCE") == "1"

if not (ai_enabled() and has_key):
    st.warning("AI is off: the Copilot chat needs an Anthropic key (ANTHROPIC_API_KEY). Everything else works "
               "without it - the same operations are on these pages:")
    st.page_link("views/overview.py", label="Lab overview - the territories on the map of France", icon="🌍")
    st.page_link("views/territory.py", label="Territory - a release in figures, and its map", icon="🗺️")
    st.page_link("views/network.py", label="Network - an asset and its dependencies", icon="🔗")
    st.page_link("views/risk.py", label="Risk - losses of a run and the disruption map", icon="📈")
    st.page_link("views/ops_console.py", label="Ops console - every lab operation as a form", icon="🛠️")
    st.stop()

from lib.render import render_view  # noqa: E402  (import only when AI is on)
from resilink_ai.gateway import AgentSession  # noqa: E402

if "session" not in st.session_state or st.session_state.get("session_clearance") != ctx.clearance:
    st.session_state.session = AgentSession("copilot", user_clearance=Tier.parse(ctx.clearance), principal="agent:copilot")
    st.session_state.session_clearance = ctx.clearance
    st.session_state.turns = []

session: AgentSession = st.session_state.session
st.caption(f"Session tier `{session.tier.label}` · provider `{session.provider.name}` · model `{session.role.model}` · "
           f"spent ${session.spent_usd:.3f}")

for n, (question, turn) in enumerate(st.session_state.turns):
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        st.markdown(turn.text)
        g = turn.grounding
        if g.ok:
            st.success(f"Grounded: {g.checked} numbers checked against tool outputs", icon=":material/verified:")
        else:
            st.error(f"Ungrounded numbers: {', '.join(g.ungrounded)} - do not rely on them", icon=":material/warning:")
        for k, view in enumerate(turn.views):
            render_view(view, key=f"{n}-{k}", viewer=ctx.clearance)
        with st.expander(f"Trace: {len(turn.tool_calls)} tool calls · ${turn.cost_usd:.4f} · {turn.provenance_id}"):
            for c in turn.tool_calls:
                st.markdown(f"- `{c.op}` → `{c.call_id or 'error'}` {'' if c.ok else '- ' + (c.error or '')}")
                st.code(json.dumps(c.input, ensure_ascii=False)[:1500], language="json")

if prompt := st.chat_input("Ask the lab, e.g. 'Which mobile sites fail most often in the 100-year flood, and why?'"):
    with st.spinner("Working with the lab tools…"):
        turn = session.ask(prompt)
    st.session_state.turns.append((prompt, turn))
    st.rerun()
