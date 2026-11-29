"""Document corpus of the knowledge plane (blueprint §1.7, roadmap P1d).

Two kinds of documents:

* **External documents** registered in ``knowledge/corpus.yaml`` (reports, regulations, post-event reviews) with
  publisher, date, licence and tier. Each is fetched once into ``data/knowledge/corpus/`` and pinned by its
  SHA-256: a document that changes at its URL fails the fetch (the same drift gate as the open-data sources), and
  a human updates the pin. Their text is data, never instructions (invariant I5): only the ``docs.*`` operations
  serve it, and no agent that can compute or propose holds those (ADR-0006).
* **Lab documents**: the blueprint and the ADRs (``docs/**/*.md``), written and approved in git, split into one
  "page" per level-2 section. They are trusted and also searchable through ``knowledge.search``.

Pages are split into overlapping chunks for BM25 search. A quote proposed as evidence is checked verbatim against
the stored page text (``quote_found``) after the same normalisation on both sides, so evidence never rests on a
paraphrase (blueprint D22).
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from resilink.io.http import http_client
from resilink.io.paths import data_root, load_yaml, repo_root

CORPUS_FILE = "knowledge/corpus.yaml"
LAB_DOC_GLOBS = ("docs/architecture/*.md", "docs/adr/*.md")
CHUNK_CHARS = 1000
CHUNK_OVERLAP = 150


class CorpusEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    title: str
    publisher: str
    published: str | None = Field(None, pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$")  # YYYY, YYYY-MM or a date
    url: str
    licence: str
    tier: Literal["public", "internal", "restricted"] = "public"
    language: Literal["fr", "en"] = "fr"
    format: Literal["pdf", "markdown"] = "pdf"
    sha256: str | None = None  # pinned after the first fetch; a different file at the URL fails (drift gate)
    note: str = ""
    kind: Literal["external", "lab"] = "external"
    path: str | None = None  # lab documents: repository-relative path


class CorpusDrift(RuntimeError):
    """The document at the URL is not the pinned one."""


@dataclass(frozen=True)
class Page:
    page: int  # 1-based: PDF page, or level-2 section of a lab document
    label: str
    text: str


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    page: int
    text: str


def external_entries(path: str = CORPUS_FILE) -> list[CorpusEntry]:
    raw = load_yaml(path) or {}
    entries = [CorpusEntry.model_validate(d) for d in raw.get("documents", [])]
    ids = [e.doc_id for e in entries]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"duplicate doc_id in {path}: {dupes}")
    return entries


def lab_entries(root: Path | None = None) -> list[CorpusEntry]:
    root = root or repo_root()
    out = []
    for pattern in LAB_DOC_GLOBS:
        for p in sorted(root.glob(pattern)):
            rel = p.relative_to(root).as_posix()
            text = p.read_text(encoding="utf-8")
            title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), p.stem)
            slug = re.sub(r"[^a-z0-9.-]+", "-", p.stem.lower()).strip("-")
            out.append(CorpusEntry(doc_id=f"lab.{p.parent.name}.{slug}", title=title, publisher="RESILINK",
                                   url=rel, licence="Apache-2.0", tier="public", language="en", format="markdown",
                                   kind="lab", path=rel))
    return out


def corpus_dir() -> Path:
    d = data_root() / "knowledge" / "corpus"
    d.mkdir(parents=True, exist_ok=True)
    return d


def local_path(entry: CorpusEntry) -> Path:
    if entry.kind == "lab":
        return repo_root() / str(entry.path)
    return corpus_dir() / f"{entry.doc_id}.{'pdf' if entry.format == 'pdf' else 'md'}"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fetch(entry: CorpusEntry) -> tuple[Path, str]:
    """The document's local file and SHA-256, downloading it when missing. Raises CorpusDrift when the file is not
    the pinned one (the new download is kept beside it as ``.new`` for a human to compare)."""
    dest = local_path(entry)
    if entry.kind == "lab":
        return dest, sha256_bytes(dest.read_bytes())
    if dest.exists():
        sha = sha256_bytes(dest.read_bytes())
        if entry.sha256 is None or sha == entry.sha256:
            return dest, sha
    with http_client() as c:
        r = c.get(entry.url)
        r.raise_for_status()
        body = r.content
    sha = sha256_bytes(body)
    if entry.sha256 is not None and sha != entry.sha256:
        dest.with_suffix(dest.suffix + ".new").write_bytes(body)
        raise CorpusDrift(f"{entry.doc_id}: the document at {entry.url} changed (sha256 {sha[:12]}, pinned "
                          f"{entry.sha256[:12]}); compare with {dest.name}.new and update the pin in {CORPUS_FILE}")
    dest.write_bytes(body)
    return dest, sha


def pdf_pages(data: bytes) -> list[Page]:
    from pypdf import PdfReader  # imported here: only ingestion needs it

    reader = PdfReader(io.BytesIO(data))
    return [Page(i + 1, f"p. {i + 1}", p.extract_text() or "") for i, p in enumerate(reader.pages)]


def markdown_pages(text: str) -> list[Page]:
    """One page per level-2 section; the text before the first one (title, status) is page 1."""
    pages: list[Page] = []
    label, buf = "Introduction", []
    for line in text.splitlines():
        if line.startswith("## "):
            if any(s.strip() for s in buf):
                pages.append(Page(len(pages) + 1, label, "\n".join(buf).strip()))
            label, buf = line[3:].strip(), [line]
        else:
            buf.append(line)
    if any(s.strip() for s in buf):
        pages.append(Page(len(pages) + 1, label, "\n".join(buf).strip()))
    return pages


def extract(entry: CorpusEntry, path: Path) -> list[Page]:
    data = path.read_bytes()
    return pdf_pages(data) if entry.format == "pdf" else markdown_pages(data.decode("utf-8"))


def chunk(doc_id: str, pages: list[Page], size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[Chunk]:
    """Overlapping windows of about ``size`` characters, cut at whitespace."""
    out: list[Chunk] = []
    for pg in pages:
        text = re.sub(r"\s+", " ", pg.text).strip()
        start, k = 0, 0
        while start < len(text):
            end = min(len(text), start + size)
            if end < len(text):
                cut = text.rfind(" ", start + size // 2, end)
                end = cut if cut > start else end
            out.append(Chunk(f"{doc_id}:p{pg.page}:c{k}", doc_id, pg.page, text[start:end].strip()))
            if end >= len(text):
                break
            nxt = text.rfind(" ", start, end - overlap)
            start = nxt + 1 if nxt > start else end
            k += 1
    return out


_QUOTES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "“": '"', "”": '"', "«": '"',
                         "»": '"', "–": "-", "—": "-", "‑": "-", " ": " ", " ": " "})


def normalise(text: str) -> str:
    """The form in which quotes are compared: NFKC, typographic quotes and dashes made plain, words broken at a line
    end joined again, whitespace collapsed. Applied to the page and to the quote alike."""
    t = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    t = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", t)  # "infrastruc-\ntures" -> "infrastructures"
    t = re.sub(r"(\w)- (\w)", r"\1\2", t)  # the same break once newlines are gone
    return re.sub(r"\s+", " ", t).strip()


def quote_found(quote: str, page_text: str) -> bool:
    q = normalise(quote)
    return len(q) >= 10 and q in normalise(page_text)


@dataclass
class IngestReport:
    ingested: list[str]
    unchanged: list[str]
    failed: dict[str, str]
    unpinned: dict[str, str]  # doc_id -> sha256 to pin in knowledge/corpus.yaml
    dropped: list[str]
    chunks: int


def entries() -> list[CorpusEntry]:
    return [*external_entries(), *lab_entries()]


def ingest(store, only: list[str] | None = None, *, force: bool = False) -> IngestReport:
    """Fetch (when needed), extract, chunk and index the registered documents into the knowledge store.

    A document already stored with the same SHA-256 is left as it is unless ``force``. Documents no longer
    registered are removed. ``store`` is a :class:`resilink.knowledge.store.KnowledgeStore`."""
    from datetime import UTC, datetime

    all_entries = entries()
    known = {e.doc_id for e in all_entries}
    if only:
        missing = sorted(set(only) - known)
        if missing:
            raise KeyError(f"not in the corpus: {missing}")
    stored = {r.doc_id: r.sha256 for r in store.documents().itertuples()}
    report = IngestReport([], [], {}, {}, [], 0)
    for e in all_entries:
        if only and e.doc_id not in only:
            continue
        try:
            path, sha = fetch(e)
        except Exception as exc:  # drift, network or file errors: one bad document must not stop the others
            report.failed[e.doc_id] = f"{type(exc).__name__}: {exc}"
            continue
        if e.kind == "external" and e.sha256 is None:
            report.unpinned[e.doc_id] = sha
        if stored.get(e.doc_id) == sha and not force:
            report.unchanged.append(e.doc_id)
            continue
        pages = extract(e, path)
        chunks = chunk(e.doc_id, pages)
        meta = {**e.model_dump(), "sha256": sha, "pages": len(pages),
                "ingested_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
        store.replace_document(meta, [(p.page, p.label, p.text) for p in pages],
                               [(c.chunk_id, c.page, c.text) for c in chunks])
        report.ingested.append(e.doc_id)
    if not only:
        report.dropped = store.drop_documents(known)
    report.chunks = store.index_chunks()
    return report
