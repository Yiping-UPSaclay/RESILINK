"""Document corpus (P1d): registration, pinned fetch (drift gate), extraction, chunks, BM25, verbatim quotes, and the
docs.* / evidence.* operations with their tier checks and the human gate."""

from __future__ import annotations

import hashlib

import httpx
import pytest

from resilink.domain.vocab import Tier
from resilink.knowledge import corpus
from resilink.knowledge.corpus import CorpusEntry, chunk, markdown_pages, normalise, quote_found
from resilink.knowledge.store import KnowledgeStore
from resilink.ops import SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context
from resilink.ops.registry import OpDenied
from tests.corpus_fixtures import tiny_pdf

load_builtin_ops()
REPORT = tiny_pdf(["Les sites mobiles disposent de batteries d'une autonomie de 2 heures en moyenne.",
                   "En cas d'inondation, les postes sont coupes par precaution."])
SECRET = tiny_pdf(["Internal operator note: exchange generators hold 72 hours of fuel."])


def _entry(doc_id: str, body: bytes, tier: str = "public", pin: bool = True) -> CorpusEntry:
    return CorpusEntry(doc_id=doc_id, title=doc_id, publisher="Test", url=f"https://docs.example/{doc_id}.pdf",
                       licence="test", tier=tier, sha256=hashlib.sha256(body).hexdigest() if pin else None)


@pytest.fixture
def served(monkeypatch):
    """The documents the mock web serves, by URL (changeable by a test), and the registered entries."""
    web = {"https://docs.example/rep.pdf": REPORT, "https://docs.example/sec.pdf": SECRET}
    registered = [_entry("rep", REPORT), _entry("sec", SECRET, tier="internal")]

    def handler(req: httpx.Request) -> httpx.Response:
        body = web.get(str(req.url))
        return httpx.Response(200, content=body) if body is not None else httpx.Response(404)

    monkeypatch.setattr(corpus, "http_client", lambda timeout=120: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(corpus, "external_entries", lambda path=corpus.CORPUS_FILE: registered)
    adr = [e for e in corpus.lab_entries() if e.doc_id == "lab.adr.0006-ai-native-architecture"]
    monkeypatch.setattr(corpus, "lab_entries", lambda root=None: adr)
    return web, registered


@pytest.fixture
def store(tmp_path):
    return KnowledgeStore(tmp_path / "knowledge.duckdb")


def test_quotes_are_compared_verbatim_after_normalisation():
    page = "L’autonomie des infrastruc-\ntures   est « courte »."
    assert normalise(page) == "L'autonomie des infrastructures est \" courte \"."
    assert quote_found("l'autonomie des infrastructures".capitalize(), page)
    assert not quote_found("L'autonomie des réseaux", page)  # a paraphrase is not a quote
    assert not quote_found("est", page)  # too short to support anything


def test_markdown_sections_and_overlapping_chunks():
    pages = markdown_pages("# Title\nintro\n## A\n" + "word " * 500 + "\n## B\nlast")
    assert [p.label for p in pages] == ["Introduction", "A", "B"]
    chunks = chunk("d", pages, size=300, overlap=50)
    a = [c for c in chunks if c.page == 2]
    assert len(a) > 5 and all(len(c.text) <= 300 for c in a)
    assert a[0].text[-20:].strip().split()[-1] in a[1].text  # consecutive chunks overlap
    assert len({c.chunk_id for c in chunks}) == len(chunks)


def test_registered_corpus_is_valid():
    entries = corpus.external_entries()
    assert entries and all(e.sha256 and e.licence and e.url.startswith("https://") for e in entries)
    assert {e.doc_id for e in corpus.lab_entries()} >= {"lab.architecture.blueprint", "lab.adr.0006-ai-native-architecture"}


def test_ingest_pins_drift_and_removal(served, store):
    web, registered = served
    r = corpus.ingest(store)
    assert sorted(r.ingested) == ["lab.adr.0006-ai-native-architecture", "rep", "sec"] and not r.failed
    assert store.page("rep", 1)["text"].startswith("Les sites mobiles")
    assert corpus.ingest(store).unchanged  # same file, nothing re-extracted
    # the publisher replaces the file at the same URL: the fetch fails and keeps both files for a human
    web["https://docs.example/rep.pdf"] = tiny_pdf(["A different report."])
    corpus.local_path(registered[0]).unlink()
    r = corpus.ingest(store, ["rep"])
    assert "CorpusDrift" in r.failed["rep"]
    assert corpus.local_path(registered[0]).with_suffix(".pdf.new").exists()
    assert store.page("rep", 1)["text"].startswith("Les sites mobiles")  # the stored version is untouched
    registered.pop(1)  # "sec" is no longer registered
    assert corpus.ingest(store).dropped == ["sec"]


def test_unpinned_document_is_reported_with_its_hash(served, store):
    _, registered = served
    registered[0] = _entry("rep", REPORT, pin=False)
    r = corpus.ingest(store, ["rep"])
    assert r.unpinned == {"rep": hashlib.sha256(REPORT).hexdigest()}


def test_docs_ops_respect_tiers_and_evidence_needs_a_verbatim_quote(served, store, tmp_path):
    corpus.ingest(store)
    public = make_context("agent:curator", tier=Tier.PUBLIC, autonomy=SideEffect.PROPOSE, data=tmp_path, record=False)
    public.extras["knowledge"] = store
    hits = call("docs.search", {"query": "batteries autonomie"}, public).output.hits
    assert hits and hits[0]["doc_id"] == "rep" and all(h["doc_id"] != "sec" for h in hits)
    page = call("docs.read_page", {"doc_id": "rep", "page": 1}, public).output
    assert "invariant I5" in page.note and "2 heures" in page.text
    with pytest.raises(Exception, match="internal"):
        call("docs.read_page", {"doc_id": "sec", "page": 1}, public)
    ev = {"quantity": "telecom.mobile_site.backup_h", "value": 2.0, "unit": "h", "doc_id": "rep", "page": 1,
          "quote": "batteries d’une autonomie de 2 heures en moyenne"}
    with pytest.raises(Exception, match="not on page"):
        call("evidence.propose", {**ev, "quote": "batteries d'une autonomie de 4 heures"}, public)
    with pytest.raises(Exception, match="unknown quantity"):
        call("evidence.propose", {**ev, "quantity": "telecom.mobile_site.battery"}, public)
    out = call("evidence.propose", ev, public).output
    assert out.quote_verified and out.status == "proposed" and out.assumptions == ["A-TEL-01"]
    assert call("evidence.list", {"status": "proposed"}, public).output.evidence[0]["evidence_id"] == out.evidence_id
    human = make_context("human:test", tier=Tier.INTERNAL, autonomy=SideEffect.ADMIN, data=tmp_path, record=False)
    human.extras["knowledge"] = store
    with pytest.raises(OpDenied):  # agents cannot decide (I2)
        call("proposals.decide", {"proposal_id": out.proposal_id, "approve": True}, public)
    call("proposals.decide", {"proposal_id": out.proposal_id, "approve": True}, human)
    accepted = call("evidence.list", {"status": "accepted"}, public).output.evidence
    assert [e["evidence_id"] for e in accepted] == [out.evidence_id] and accepted[0]["reviewer"] == "human:test"


def test_knowledge_search_adds_lab_documents_but_never_external_text(served, store, tmp_path):
    corpus.ingest(store)
    ctx = make_context("agent:copilot", tier=Tier.INTERNAL, autonomy=SideEffect.COMPUTE, data=tmp_path, record=False)
    ctx.extras["knowledge"] = store
    hits = call("knowledge.search", {"query": "Operation Registry projected to agents", "limit": 10}, ctx).output.hits
    assert any(h["kind"] == "lab_document" for h in hits)
    hits = call("knowledge.search", {"query": "batteries autonomie heures", "limit": 10}, ctx).output.hits
    assert all(not str(h["kid"]).startswith(("rep:", "sec:")) for h in hits)  # I5: no external text here
