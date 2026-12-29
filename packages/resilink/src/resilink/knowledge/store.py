"""DuckDB-backed machine knowledge store.

Short-lived connections per call (DuckDB allows one writer process per file; short connections let the CLI,
Streamlit and the MCP server take turns). Curated knowledge stays in git (``knowledge/*.yaml``) and is
re-indexed here for search; proposals are the human-approval queue (invariant I2).
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
import pandas as pd
from pydantic import BaseModel, Field

from resilink.io.duck import load_extension
from resilink.io.hashing import canonical_json, stable_hash
from resilink.io.paths import data_root, load_yaml, resolve

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kg_entities (kid VARCHAR PRIMARY KEY, kind VARCHAR, ref VARCHAR, label VARCHAR,
    text VARCHAR, attrs_json VARCHAR, tier VARCHAR);
CREATE TABLE IF NOT EXISTS op_calls (call_id VARCHAR PRIMARY KEY, ts TIMESTAMP, principal VARCHAR,
    session_id VARCHAR, op VARCHAR, input_sha VARCHAR, output_sha VARCHAR, input_json VARCHAR, output_json VARCHAR);
ALTER TABLE op_calls ADD COLUMN IF NOT EXISTS tier VARCHAR;
CREATE TABLE IF NOT EXISTS proposals (proposal_id VARCHAR PRIMARY KEY, kind VARCHAR, title VARCHAR,
    payload_json VARCHAR, status VARCHAR, created_at TIMESTAMP, created_by VARCHAR, provenance_id VARCHAR,
    reviewer VARCHAR, decided_at TIMESTAMP, decision_note VARCHAR);
CREATE TABLE IF NOT EXISTS findings (finding_id VARCHAR PRIMARY KEY, statement VARCHAR, value_refs_json VARCHAR,
    run_ids_json VARCHAR, release_id VARCHAR, status VARCHAR, stale BOOLEAN, proposal_id VARCHAR);
CREATE TABLE IF NOT EXISTS evidence (evidence_id VARCHAR PRIMARY KEY, quantity VARCHAR, value DOUBLE, low DOUBLE,
    high DOUBLE, unit VARCHAR, conditions VARCHAR, doc_id VARCHAR, page INTEGER, quote VARCHAR,
    quote_verified BOOLEAN, status VARCHAR, reviewer VARCHAR, reviewed_at TIMESTAMP, provenance_id VARCHAR);
CREATE TABLE IF NOT EXISTS documents (doc_id VARCHAR PRIMARY KEY, title VARCHAR, url VARCHAR, licence VARCHAR,
    tier VARCHAR, sha256 VARCHAR, pages INTEGER);
CREATE TABLE IF NOT EXISTS chunks (chunk_id VARCHAR PRIMARY KEY, doc_id VARCHAR, page INTEGER, text VARCHAR);
CREATE TABLE IF NOT EXISTS doc_pages (doc_id VARCHAR, page INTEGER, label VARCHAR, text VARCHAR,
    PRIMARY KEY (doc_id, page));
CREATE TABLE IF NOT EXISTS ai_provenance (provenance_id VARCHAR PRIMARY KEY, session_id VARCHAR, role VARCHAR,
    provider VARCHAR, model VARCHAR, effort VARCHAR, prompt_sha VARCHAR, tool_calls_json VARCHAR,
    usage_json VARCHAR, cost_usd DOUBLE, stop_reason VARCHAR, started_at TIMESTAMP, ended_at TIMESTAMP,
    approved_by VARCHAR);
"""


_DOCUMENT_COLUMNS = ("publisher", "published", "language", "format", "kind", "ingested_at")
_TIERS = {"public": 0, "internal": 1, "restricted": 2}


def _visible(max_tier: str) -> list[str]:
    return [t for t, r in _TIERS.items() if r <= _TIERS[max_tier]]


def _in(values: list[str] | tuple[str, ...]) -> str:
    return ", ".join("?" * len(values))


class ValueRef(BaseModel):
    """The only way a generated view or answer may show a number (invariant I1)."""

    run_id: str | None = None
    call_id: str | None = None
    table: Literal["metrics", "cell_stats", "node_stats", "sample_losses", "exposure"] | None = None
    column: str | None = None
    filters: dict[str, str] = Field(default_factory=dict)
    agg: Literal["none", "sum", "mean", "max", "count"] = "none"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _connect(path: Path, attempts: int = 8, first_wait_s: float = 0.05) -> duckdb.DuckDBPyConnection:
    """Open the store, waiting while another process has it (the CLI or the MCP server beside the app): DuckDB lets one
    process in at a time, and the others fail at once with an IOException. Waits double, about 6 s in all."""
    for i in range(attempts):
        try:
            return duckdb.connect(str(path))
        except duckdb.IOException:
            if i == attempts - 1:
                raise
            time.sleep(first_wait_s * 2**i)
    raise AssertionError("unreachable")


@dataclass
class _Shared:
    con: duckdb.DuckDBPyConnection
    users: int = 0


_LOCK, _SCHEMA_LOCK = threading.Lock(), threading.Lock()
_OPEN: dict[str, _Shared] = {}  # by file: the connection this process has open now
_READY: set[str] = set()  # files whose tables this process has checked


class KnowledgeStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_root() / "knowledge" / "knowledge.duckdb")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        key = str(self.path.resolve())
        with _SCHEMA_LOCK:  # once per process and file: two threads changing tables at once would conflict
            if key in _READY and self.path.exists():
                return
            with self._con() as con:
                con.execute(_SCHEMA)
                for col in _DOCUMENT_COLUMNS:  # added in P1d; older stores get them here
                    con.execute(f"ALTER TABLE documents ADD COLUMN IF NOT EXISTS {col} VARCHAR")
            _READY.add(key)

    @contextmanager
    def _con(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """A connection for one call. Calls at the same moment in this process share the open file: opening it while
        another thread closes it fails. The last one closes it, so other processes get their turn."""
        key = str(self.path.resolve())
        with _LOCK:
            shared = _OPEN.get(key)
            if shared is None:
                shared = _OPEN[key] = _Shared(_connect(self.path))
            shared.users += 1
            con = shared.con.cursor()
        try:
            yield con
        finally:
            con.close()
            with _LOCK:
                shared.users -= 1
                if shared.users == 0:
                    del _OPEN[key]
                    shared.con.close()

    # ---- curated knowledge -> searchable entities ---------------------------------------------------
    def refresh_curated(self) -> int:
        rows: list[tuple[str, str, str, str, str, str, str]] = []
        rules = load_yaml("knowledge/dependency_rules.yaml")
        for r in rules["rules"]:
            text = f"{r['dependent']} depends on {r['supporter']} via {r['mechanism']} ({r.get('group_mode')}). {r.get('rationale', '')} backup {r.get('backup_h')}"
            rows.append((f"rule:{r['id']}", "dependency_rule", r["id"], f"{r['dependent']} <- {r['supporter']}", text, canonical_json(r), "public"))
        assumptions = load_yaml("knowledge/assumptions.yaml")
        for a in assumptions["assumptions"]:
            rows.append((f"assumption:{a['id']}", "assumption", a["id"], a["title"], f"{a['title']}. {a['statement']} {a.get('rationale', '')}", canonical_json(a), "public"))
        onto = load_yaml("knowledge/ontology.yaml")
        for layer, classes in onto["classes"].items():
            for cls, desc in classes.items():
                rows.append((f"class:{layer}.{cls}", "class", f"{layer}.{cls}", f"{layer}.{cls}", desc, "{}", "public"))
        frag = load_yaml("configs/fragility/v1.yaml")
        for c in frag["curves"]:
            rows.append((f"fragility:{c['asset_class']}", "fragility_curve", c["assumption_id"],
                         f"flood fragility of {c['asset_class']}",
                         f"flood depth fragility {c['asset_class']} median {c['median']} m beta {c['beta']} grade {c['grade']}",
                         canonical_json(c), "public"))
        from resilink.knowledge.evidence import load_ledger

        for q, f in load_ledger().items():  # accepted evidence in git (the approval ledger)
            for e in f.evidence:
                stated = e.value if e.value is not None else f"{e.low if e.low is not None else '…'}-{e.high if e.high is not None else '…'}"
                rows.append((f"evidence:{e.evidence_id}", "evidence", e.evidence_id, f"{q} = {stated} {e.unit}",
                             f"{q} {stated} {e.unit}. {e.conditions} \"{e.quote}\" ({e.doc_id} p. {e.page})",
                             canonical_json(e.model_dump()), "public"))
        with self._con() as con:
            con.execute("DELETE FROM kg_entities WHERE kind IN "
                        "('dependency_rule','assumption','class','fragility_curve','evidence')")
            con.executemany("INSERT INTO kg_entities VALUES (?,?,?,?,?,?,?)", rows)
            load_extension(con, "fts")
            con.execute("PRAGMA create_fts_index('kg_entities', 'kid', 'label', 'text', overwrite=1)")
        return len(rows)

    def search(self, query: str, limit: int = 8) -> pd.DataFrame:
        with self._con() as con:
            load_extension(con, "fts")
            try:
                return con.execute(
                    """SELECT kid, kind, ref, label, text, score FROM (
                         SELECT *, fts_main_kg_entities.match_bm25(kid, ?) AS score FROM kg_entities)
                       WHERE score IS NOT NULL ORDER BY score DESC LIMIT ?""",
                    [query, limit],
                ).df()
            except duckdb.Error:
                return pd.DataFrame(columns=["kid", "kind", "ref", "label", "text", "score"])

    def entity_count(self) -> int:
        with self._con() as con:
            return int(con.execute("SELECT count(*) FROM kg_entities").fetchone()[0])  # type: ignore[index]

    # ---- document corpus (P1d): pages for quote checks, chunks for BM25 -------------------------------
    def replace_document(self, meta: dict[str, Any], pages: list[tuple[int, str, str]],
                         chunks: list[tuple[str, int, str]]) -> None:
        """Store one document (metadata, page texts, chunks), replacing an earlier ingestion of it."""
        doc_id = meta["doc_id"]
        cols = ["doc_id", "title", "url", "licence", "tier", "sha256", "pages", *_DOCUMENT_COLUMNS]
        values = [meta.get(c) if c == "pages" or meta.get(c) is None else str(meta[c]) for c in cols]
        with self._con() as con:
            for table in ("documents", "doc_pages", "chunks"):
                con.execute(f"DELETE FROM {table} WHERE doc_id = ?", [doc_id])
            con.execute(f"INSERT INTO documents ({', '.join(cols)}) VALUES ({_in(cols)})", values)
            if pages:
                con.executemany("INSERT INTO doc_pages VALUES (?,?,?,?)", [(doc_id, n, lab, t) for n, lab, t in pages])
            if chunks:
                con.executemany("INSERT INTO chunks VALUES (?,?,?,?)", [(cid, doc_id, n, t) for cid, n, t in chunks])

    def drop_documents(self, keep: set[str]) -> list[str]:
        """Remove documents no longer registered; returns their ids."""
        with self._con() as con:
            gone = [r[0] for r in con.execute("SELECT doc_id FROM documents").fetchall() if r[0] not in keep]
            for doc_id in gone:
                for table in ("documents", "doc_pages", "chunks"):
                    con.execute(f"DELETE FROM {table} WHERE doc_id = ?", [doc_id])
        return gone

    def index_chunks(self) -> int:
        """(Re)build the BM25 index over the chunks (Porter stemming, accents stripped: English and French)."""
        with self._con() as con:
            load_extension(con, "fts")
            n = int(con.execute("SELECT count(*) FROM chunks").fetchone()[0])  # type: ignore[index]
            if n:
                con.execute("PRAGMA create_fts_index('chunks', 'chunk_id', 'text', overwrite=1)")
        return n

    def documents(self, max_tier: str = "restricted") -> pd.DataFrame:
        tiers = _visible(max_tier)
        with self._con() as con:
            return con.execute(f"""SELECT doc_id, kind, title, publisher, published, language, licence, tier, pages,
                                   sha256, url, ingested_at FROM documents WHERE tier IN ({_in(tiers)})
                                   ORDER BY kind, doc_id""", tiers).df()

    def search_chunks(self, query: str, limit: int = 8, max_tier: str = "public",
                      kinds: tuple[str, ...] = ("external", "lab")) -> pd.DataFrame:
        cols = ["chunk_id", "doc_id", "page", "text", "title", "kind", "tier", "score"]
        tiers = _visible(max_tier)
        with self._con() as con:
            load_extension(con, "fts")
            try:
                return con.execute(
                    f"""SELECT c.chunk_id, c.doc_id, c.page, c.text, d.title, d.kind, d.tier, c.score FROM (
                          SELECT *, fts_main_chunks.match_bm25(chunk_id, ?) AS score FROM chunks) c
                        JOIN documents d USING (doc_id)
                        WHERE c.score IS NOT NULL AND d.tier IN ({_in(tiers)}) AND d.kind IN ({_in(kinds)})
                        ORDER BY c.score DESC LIMIT ?""",
                    [query, *tiers, *kinds, limit],
                ).df()
            except duckdb.Error:
                return pd.DataFrame(columns=cols)

    def page(self, doc_id: str, page: int) -> dict[str, Any] | None:
        keys = ["text", "label", "title", "tier", "url", "kind", "pages", "publisher", "published"]
        with self._con() as con:
            row = con.execute(f"""SELECT {', '.join(('p.' if k in ('text', 'label') else 'd.') + k for k in keys)}
                                  FROM doc_pages p JOIN documents d USING (doc_id)
                                  WHERE p.doc_id = ? AND p.page = ?""", [doc_id, page]).fetchone()
        return None if row is None else dict(zip(keys, row, strict=True))

    # ---- evidence (verbatim quotes, human-approved) -------------------------------------------------------
    def add_evidence(self, row: dict[str, Any], created_by: str, provenance_id: str | None = None) -> tuple[str, str]:
        """Record proposed evidence and its proposal in the Review queue; returns (evidence_id, proposal_id)."""
        evidence_id = "ev-" + uuid.uuid4().hex[:10]
        with self._con() as con:
            con.execute("INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
                evidence_id, row["quantity"], row.get("value"), row.get("low"), row.get("high"), row["unit"],
                row.get("conditions", ""), row["doc_id"], row["page"], row["quote"], True, "proposed", None, None,
                provenance_id])
        title = f"Evidence {row['quantity']} from {row['doc_id']} p. {row['page']}"
        pid = self.add_proposal("evidence", title, {**row, "evidence_id": evidence_id}, created_by, provenance_id)
        return evidence_id, pid

    def evidence(self, status: str | None = None, quantity: str | None = None) -> pd.DataFrame:
        q = "SELECT e.*, d.title AS doc_title FROM evidence e LEFT JOIN documents d USING (doc_id) WHERE 1=1"
        args: list[Any] = []
        if status:
            q, args = q + " AND e.status = ?", [*args, status]
        if quantity:
            q, args = q + " AND e.quantity = ?", [*args, quantity]
        with self._con() as con:
            return con.execute(q + " ORDER BY e.quantity, e.evidence_id", args).df()

    # ---- op-call log (grounding targets, I1 / I6) -----------------------------------------------------
    def record_call(self, op: str, inp: BaseModel, out: BaseModel, principal: str, session_id: str | None,
                    tier: str = "restricted", keep_output: bool = True, keep_input: bool = True) -> str:
        """Log a call. Without ``keep_output`` only the hash of the answer stays, so no number can cite the call; without
        ``keep_input``, only the hash of what was given."""
        in_json, out_json = canonical_json(inp), canonical_json(out)
        kept = out_json if keep_output else "{}"
        call_id = "call-" + uuid.uuid4().hex[:12]
        with self._con() as con:
            con.execute("INSERT INTO op_calls (call_id, ts, principal, session_id, op, input_sha, output_sha, input_json, "
                        "output_json, tier) VALUES (?,?,?,?,?,?,?,?,?,?)", [
                call_id, _now(), principal, session_id, op, stable_hash(in_json), stable_hash(out_json),
                in_json if keep_input else "{}", kept, tier])
        return call_id

    def get_call(self, call_id: str) -> dict[str, Any] | None:
        with self._con() as con:
            row = con.execute("SELECT op, output_json FROM op_calls WHERE call_id = ?", [call_id]).fetchone()
        return None if row is None else {"op": row[0], "output": json.loads(row[1])}

    def call_tier(self, call_id: str) -> str:
        """The clearance of whoever made a call: its answer may hold anything that clearance shows. Calls recorded before
        clearances were (2026-12-28) count as restricted."""
        with self._con() as con:
            row = con.execute("SELECT tier FROM op_calls WHERE call_id = ?", [call_id]).fetchone()
        return "internal" if row is None else row[0] or "restricted"

    # ---- proposals (human gate, I2) ---------------------------------------------------------------------
    def add_proposal(self, kind: str, title: str, payload: dict[str, Any], created_by: str,
                     provenance_id: str | None = None) -> str:
        pid = "prop-" + uuid.uuid4().hex[:10]
        with self._con() as con:
            con.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
                pid, kind, title, canonical_json(payload), "proposed", _now(), created_by, provenance_id, None, None, None])
        return pid

    def list_proposals(self, status: str | None = None) -> pd.DataFrame:
        with self._con() as con:
            if status:
                return con.execute("SELECT * FROM proposals WHERE status = ? ORDER BY created_at", [status]).df()
            return con.execute("SELECT * FROM proposals ORDER BY created_at").df()

    def decide(self, proposal_id: str, approve: bool, reviewer: str, note: str = "") -> str:
        status = "approved" if approve else "rejected"
        with self._con() as con:
            row = con.execute("SELECT kind, payload_json, status FROM proposals WHERE proposal_id = ?", [proposal_id]).fetchone()
            if row is None:
                raise KeyError(proposal_id)
            if row[2] != "proposed":
                raise ValueError(f"{proposal_id} already {row[2]}")
            con.execute("UPDATE proposals SET status=?, reviewer=?, decided_at=?, decision_note=? WHERE proposal_id=?",
                        [status, reviewer, _now(), note, proposal_id])
            if row[0] == "evidence":
                con.execute("UPDATE evidence SET status=?, reviewer=?, reviewed_at=? WHERE evidence_id=?",
                            ["accepted" if approve else "rejected", reviewer, _now(), json.loads(row[1])["evidence_id"]])
            if approve and row[0] == "finding":
                p = json.loads(row[1])
                con.execute("INSERT INTO findings VALUES (?,?,?,?,?,?,?,?)", [
                    "find-" + uuid.uuid4().hex[:10], p["statement"], canonical_json(p.get("value_refs", [])),
                    canonical_json(p.get("run_ids", [])), p.get("release_id"), "accepted", False, proposal_id])
        return status

    def findings(self) -> pd.DataFrame:
        with self._con() as con:
            return con.execute("SELECT * FROM findings").df()

    # ---- AI provenance (I6) -----------------------------------------------------------------------------
    def record_provenance(self, record: dict[str, Any]) -> str:
        pid = record.get("provenance_id") or "prov-" + uuid.uuid4().hex[:12]
        with self._con() as con:
            con.execute("INSERT INTO ai_provenance VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
                pid, record.get("session_id"), record.get("role"), record.get("provider"), record.get("model"),
                record.get("effort"), record.get("prompt_sha"), canonical_json(record.get("tool_calls", [])),
                canonical_json(record.get("usage", {})), float(record.get("cost_usd", 0.0)), record.get("stop_reason"),
                record.get("started_at"), record.get("ended_at"), record.get("approved_by")])
        return pid

    def provenance(self, session_id: str | None = None) -> pd.DataFrame:
        with self._con() as con:
            if session_id:
                return con.execute("SELECT * FROM ai_provenance WHERE session_id = ? ORDER BY started_at", [session_id]).df()
            return con.execute("SELECT * FROM ai_provenance ORDER BY started_at").df()


def default_store() -> KnowledgeStore:
    return KnowledgeStore()


def curated_path(name: str) -> Path:
    return resolve(f"knowledge/{name}")
