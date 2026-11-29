"""Knowledge (blueprint §8, ADR-0009 Governance): the lab's assumptions and the evidence behind them, the document
corpus, and search. Every value here comes from curated files in git or from human-reviewed evidence; document text
is shown as data (invariant I5)."""

from __future__ import annotations

import getpass

import pandas as pd
import streamlit as st

from lib.context import get_context
from resilink.domain.vocab import Tier
from resilink.io.paths import load_yaml
from resilink.ops import SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context

st.title("Knowledge")
st.caption("Assumptions, the evidence behind them, and the documents it quotes. Evidence enters only through the "
           "Review queue, with a quote checked word for word against the page.")
load_builtin_ops()
clearance = get_context().clearance
ctx = make_context(f"human:{getpass.getuser()}", tier=Tier.parse(clearance), autonomy=SideEffect.READ)
assumptions = load_yaml("knowledge/assumptions.yaml")["assumptions"]
quantities = load_yaml("knowledge/ontology.yaml")["evidence_quantities"]
evidence = pd.DataFrame(call("evidence.list", {}, ctx).output.evidence)
by_assumption: dict[str, list[str]] = {}
for q, spec in quantities.items():
    for a in spec.get("assumptions", []):
        by_assumption.setdefault(a, []).append(q)

tab_a, tab_d, tab_s = st.tabs(["Assumptions and evidence", "Documents", "Search"])

with tab_a:
    rows = []
    for a in assumptions:
        qs = by_assumption.get(a["id"], [])
        ev = evidence[evidence["quantity"].isin(qs)] if len(evidence) else evidence
        rows.append({"id": a["id"], "title": a["title"], "grade": a.get("grade", ""),
                     "sensitivity": "yes" if a.get("sensitivity") else "",
                     "evidence quantities": ", ".join(qs),
                     "accepted": int((ev["status"] == "accepted").sum()) if len(ev) else 0,
                     "proposed": int((ev["status"] == "proposed").sum()) if len(ev) else 0})
    st.dataframe(pd.DataFrame(rows), hide_index=True, key="assumptions-table")
    st.caption("Grade A: evidence-backed and validated · B: evidence-backed · C: engineering placeholder. "
               "Accepted evidence moves an assumption up only through a reviewed change to knowledge/assumptions.yaml.")
    pick = st.selectbox("Assumption", [a["id"] for a in assumptions], key="knowledge-assumption",
                        format_func=lambda i: f"{i} - {next(a['title'] for a in assumptions if a['id'] == i)}")
    a = next(x for x in assumptions if x["id"] == pick)
    st.markdown(f"**{a['id']} · {a['title']}** · grade {a.get('grade', '-')}")
    st.markdown(a["statement"])
    if a.get("rationale"):
        st.caption(a["rationale"])
    qs = by_assumption.get(pick, [])
    if not qs:
        st.caption("No evidence quantity informs this assumption yet (knowledge/ontology.yaml).")
    for q in qs:
        st.markdown(f"`{q}` - {quantities[q]['text']} ({quantities[q]['unit']})")
        ev = evidence[evidence["quantity"] == q] if len(evidence) else evidence
        if not len(ev):
            st.caption("No evidence recorded.")
        for e in ev.itertuples():
            value = e.value if pd.notna(e.value) else f"{e.low if pd.notna(e.low) else '…'} to {e.high if pd.notna(e.high) else '…'}"
            st.markdown(f"> {e.quote}\n\n**{value} {e.unit}** · {e.status} · {e.doc_title or e.doc_id}, p. {e.page}"
                        + (f" · {e.conditions}" if e.conditions else ""))

with tab_d:
    docs = pd.DataFrame(call("docs.list", {}, ctx).output.documents)
    if not len(docs):
        st.info("The corpus is not ingested yet: `uv run resilink knowledge ingest`.")
    else:
        ext = docs[docs["kind"] == "external"]
        st.markdown(f"**{len(ext)} external documents** (knowledge/corpus.yaml) and {len(docs) - len(ext)} lab documents")
        st.dataframe(docs[["doc_id", "kind", "title", "publisher", "published", "licence", "tier", "pages"]],
                     hide_index=True, key="docs-table")
        c1, c2 = st.columns([3, 1])
        doc_id = c1.selectbox("Read a document", docs["doc_id"], key="knowledge-doc")
        n = int(docs.set_index("doc_id").at[doc_id, "pages"] or 1)
        page = c2.number_input("Page", 1, n, 1, key="knowledge-page")
        out = call("docs.read_page", {"doc_id": doc_id, "page": int(page)}, ctx).output
        st.caption(f"{out.title} · {out.publisher or ''} {out.published or ''} · {out.label} of {out.pages} · "
                   f"[source]({out.url}) · {out.note}")
        with st.container(border=True, height=420):
            st.text(out.text)

with tab_s:
    q = st.text_input("Search", key="knowledge-query", placeholder="e.g. batteries antennes coupure électrique")
    scope = st.radio("In", ["Lab knowledge (assumptions, rules, lab docs)", "Documents"], horizontal=True,
                     key="knowledge-scope")
    if q:
        if scope.startswith("Lab"):
            hits = call("knowledge.search", {"query": q, "limit": 10}, ctx).output.hits
            for h in hits:
                st.markdown(f"**{h['label']}** · `{h['kind']}`  \n{str(h['text'])[:400]}")
        else:
            hits = call("docs.search", {"query": q, "limit": 10}, ctx).output.hits
            for h in hits:
                st.markdown(f"**{h['title']}**, p. {h['page']} · `{h['doc_id']}`")
                st.caption(str(h["text"])[:500])
        if not hits:
            st.caption("Nothing found.")
