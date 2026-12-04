"""The Lab Copilot as a side panel on every page (ADR-0009, decision D-UI of 2026-11-29).

A switch in the sidebar opens the panel beside whatever page is open, and the conversation follows the user from page
to page (one session per clearance). Each question carries the page, release and run on screen, so "this run" means
the run being looked at. Every number in an answer comes from the deterministic core: answers are grounding-checked
and traced (invariants I1, I6). With AI off (RESILINK_AI=off or no key) the switch is disabled and every page works as
before (I7).
"""

from __future__ import annotations

import json
import os

import streamlit as st

from lib.context import Context, get_context
from resilink.domain.vocab import Tier
from resilink_ai.policy import ai_enabled

OPEN = "copilot_open"


def available() -> bool:
    """AI is on and a key is configured (RESILINK_AI_FORCE=1 stands in for a key in tests)."""
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY")) or os.environ.get("RESILINK_AI_FORCE") == "1"
    return ai_enabled() and has_key


def switch() -> bool:
    """The sidebar switch, on every page; open by default when AI is on. Returns whether to draw the panel."""
    on = available()
    if OPEN not in st.session_state:  # set before the widget exists, never after
        st.session_state[OPEN] = on
    with st.sidebar:
        st.toggle("Copilot panel", key=OPEN, disabled=not on,
                  help="The lab's AI assistant, beside the page you are on.")
        if not on:
            st.caption("AI is off: the Copilot needs an Anthropic key (`ANTHROPIC_API_KEY`). Every page works "
                       "without it.")
    return on and bool(st.session_state[OPEN])


def with_context(prompt: str, page: str, ctx: Context) -> str:
    """The question as sent: prefixed with what is on screen (volatile context goes in messages, not the system)."""
    where = [f"page {page}", f"clearance {ctx.clearance}"]
    if ctx.release_id:
        where.append(f"release {ctx.release_id}")
    if ctx.run_id:
        where.append(f"run {ctx.run_id}")
    obj = st.session_state.get("object")  # the object on screen (ADR-0010 rule 4): objects.get type and id
    if page == "Object" and obj:
        where.append(f"object {obj['type']} {obj['id']}")
    return f"[Lab context: {'; '.join(where)}]\n{prompt}"


def panel(page: str) -> None:
    """The chat: past turns (answer, grounding check, generated views, trace), then the input."""
    from lib.render import render_view
    from resilink_ai.gateway import AgentSession

    ctx = get_context()
    ss = st.session_state
    if "session" not in ss or ss.get("session_clearance") != ctx.clearance:
        ss.session = AgentSession("copilot", user_clearance=Tier.parse(ctx.clearance), principal="agent:copilot")
        ss.session_clearance = ctx.clearance
        ss.turns = []
    session: AgentSession = ss.session

    st.subheader("Copilot", anchor=False)
    st.caption(f"Tier `{session.tier.label}` · `{session.role.model}` on `{session.provider.name}` · spent "
               f"${session.spent_usd:.3f}. Every number comes from the lab's computations; answers are "
               "grounding-checked and traced.")
    if session.tier < Tier.parse(ctx.clearance):  # the AI policy withholds the tiers above (I4, decision D24)
        above = min(t for t in Tier if t > session.tier)
        route = session.policy.routing.get(above, "none")
        why = (f"{above.label} data never goes to an external model" if route == "none" else
               f"{above.label} data may only go to {route}, which is not set up here")
        st.info(f"The Copilot sees {session.tier.label} data only: {why}.", icon=":material/shield:")
    history = st.container(height=560, border=False)
    with history:
        if not ss.turns:
            st.caption(f"Ask about what is on this page ({page}), e.g. 'Which mobile sites fail most often in the "
                       "100-year flood, and why?'")
        for n, (question, turn) in enumerate(ss.turns):
            with st.chat_message("user"):
                st.markdown(question)
            with st.chat_message("assistant"):
                st.markdown(turn.text)
                g = turn.grounding
                if g.ok:
                    st.success(f"Grounded: {g.checked} numbers checked against tool outputs", icon=":material/verified:")
                else:
                    st.error(f"Ungrounded numbers: {', '.join(g.ungrounded)} - do not rely on them",
                             icon=":material/warning:")
                for k, view in enumerate(turn.views):
                    render_view(view, key=f"copilot-{n}-{k}", viewer=ctx.clearance)
                with st.expander(f"Trace: {len(turn.tool_calls)} tool calls · ${turn.cost_usd:.4f} · {turn.provenance_id}"):
                    for c in turn.tool_calls:
                        st.markdown(f"- `{c.op}` → `{c.call_id or 'error'}` {'' if c.ok else '- ' + (c.error or '')}")
                        st.code(json.dumps(c.input, ensure_ascii=False)[:1500], language="json")
    if prompt := st.chat_input("Ask the lab…", key="copilot_input"):
        with history, st.spinner("Working with the lab tools…"):
            turn = session.ask(with_context(prompt, page, ctx))
        ss.turns.append((prompt, turn))
        st.rerun()
