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
from resilink.knowledge.evidence import RULES_FILE, check, load_ledger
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
ledger = load_ledger()
in_git = [{**e.model_dump(), "quantity": q, "status": "accepted", "doc_title": None, "in_git": True}
          for q, f in ledger.items() for e in f.evidence]
if in_git:  # the ledger in git is the record; the store adds what is proposed, or accepted but not exported yet
    exported = {e["evidence_id"] for e in in_git}
    store_only = evidence[~evidence["evidence_id"].isin(exported)] if len(evidence) else evidence
    evidence = pd.concat([pd.DataFrame(in_git), store_only], ignore_index=True)
if len(evidence):
    evidence["in_git"] = evidence["in_git"].fillna(False).astype(bool) if "in_git" in evidence else False
by_assumption: dict[str, list[str]] = {}
for q, spec in quantities.items():
    for a in spec.get("assumptions", []):
        by_assumption.setdefault(a, []).append(q)

tab_a, tab_r, tab_d, tab_s = st.tabs(["Assumptions and evidence", "Dependency rules", "Documents", "Search"])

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
            status = "accepted, in git" if e.in_git else e.status
            st.markdown(f"> {e.quote}\n\n**{value} {e.unit}** · {status} · `{e.evidence_id}` · "
                        f"{e.doc_title or e.doc_id}, p. {e.page}" + (f" · {e.conditions}" if e.conditions else ""))

with tab_r:
    rules = load_yaml(RULES_FILE)["rules"]
    report = check(ledger=ledger)
    ledger_rows = {r["evidence_id"]: r for r in in_git}

    def _backup(b: dict) -> str:
        if b.get("family") == "gamma":
            return f"gamma, mean {b.get('mean')} h, cv {b.get('cv')}"
        return f"{b.get('value') or 0} h"

    st.dataframe(pd.DataFrame([{
        "rule": r["id"], "dependent": r["dependent"], "supporter": r["supporter"], "mechanism": r["mechanism"],
        "backup": _backup(r.get("backup_h") or {}), "status": r.get("status", "placeholder"),
        "evidence": len(r.get("evidence_ids", [])), "assumptions": ", ".join(r.get("assumption_ids", []))}
        for r in rules]), hide_index=True, key="rules-table")
    st.caption("Which asset class relies on which, through which mechanism, with what backup autonomy "
               "(knowledge/dependency_rules.yaml). An evidence-backed rule cites accepted evidence in git; a fitted "
               "backup is recomputed from its evidence and weights (A-EVD-01) and must match.")
    for problem in report.problems:
        st.error(problem)
    pick_r = st.selectbox("Rule", [r["id"] for r in rules], key="knowledge-rule")
    rule = next(x for x in rules if x["id"] == pick_r)
    st.markdown(f"**{rule['id']}** · `{rule['dependent']}` relies on `{rule['supporter']}` ({rule['mechanism']}) · "
                f"{rule.get('status', 'placeholder')}")
    if rule.get("rationale"):
        st.caption(rule["rationale"])
    fit = (rule.get("backup_h") or {}).get("fit")
    st.markdown(f"Backup autonomy: **{_backup(rule.get('backup_h') or {})}**" + (
        f" · fitted from `{fit['quantity']}` ({fit.get('method', 'interval_mixture@1')})" if fit
        else " · engineering placeholder"))
    if fit and pick_r in report.fits:
        st.caption(f"Recomputed from the evidence: {report.fits[pick_r]}")
    for c in report.cross.get(pick_r, []):
        stated = "; ".join(f"{e['value']:.0%} ({e['doc_id']} p. {e['page']})" if e["value"] is not None
                           else f"{e['doc_id']} p. {e['page']}" for e in c["evidence"]) or "no accepted evidence yet"
        st.markdown(f"Cross-check, share with at least {c['at_least']:g} {c['unit']}: **{c['prior']:.0%}** under this prior · "
                    f"evidence: {stated}")
    for eid in rule.get("evidence_ids", []):
        ev = ledger_rows.get(eid)
        if ev is None:
            st.warning(f"{eid} is not in the ledger (knowledge/evidence/accepted/)")
            continue
        stated = ev["value"] if ev["value"] is not None else f"{ev['low'] if ev['low'] is not None else '…'} to {ev['high']}"
        weight = f" · weight {fit['weights'][eid]}" if fit and eid in fit.get("weights", {}) else ""
        st.markdown(f"> {ev['quote']}\n\n**{ev['quantity']} = {stated} {ev['unit']}**{weight} · `{eid}` · "
                    f"`{ev['doc_id']}` p. {ev['page']}" + (f" · {ev['conditions']}" if ev["conditions"] else "")
                    + f" · accepted by {ev['reviewer']} on {ev['reviewed_on']}")
    if not rule.get("evidence_ids"):
        st.caption("No accepted evidence cited yet.")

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
