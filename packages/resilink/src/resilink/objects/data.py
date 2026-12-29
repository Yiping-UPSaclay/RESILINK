"""Where objects come from: one frame per object type, read from the lab's stores (ADR-0010 rule 1).

Every frame has the type's key as ``id``, its declared properties, ``title``, ``tier`` (the clearance a row needs)
and, for geographic types, ``lon``/``lat`` (a representative point in WGS84, for maps); objects whose shapes are in
another table also have their extent (``west``, ``south``, ``east``, ``north``), and lie at its centre. Release-scoped frames are
cached per release; the others are small and read each time, so a change in git or in the Review queue shows at once.
"""

from __future__ import annotations

import json
import threading
import unicodedata
from collections.abc import Callable
from functools import lru_cache, wraps
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd

from resilink.hazards.naming import scenario_title
from resilink.io import geoparquet as gpq
from resilink.io.paths import resolve
from resilink.objects.model import ONTOLOGY_FILE, ObjectType, load_ontology

SYNTHETIC_PREFIX = "synthetic"
EXTENT = ["west", "south", "east", "north"]


def _data(root: Path | None) -> str:
    return str(root) if root else ""


def _titles(df: pd.DataFrame, t: ObjectType) -> pd.Series:
    """A title people can read. The object's own name; a bare code ('13004_055') gets its class in front; without a
    name, the class and the commune ('MV/LV substation, Arles'); the key only when nothing else is known."""
    name = df[t.title].where(df[t.title].notna(), "").astype(str)
    if not t.class_property or not len(df):
        return name.where(name != "", df["id"]).astype(str)
    if "operator" in df.columns:  # 'Orange' names the operator, not the exchange
        name = name.where(name != df["operator"].where(df["operator"].notna(), "").astype(str), "")
    onto = load_ontology()
    label = df[t.class_property].map({c: onto.class_label(c) for c in df[t.class_property].dropna().unique()}).fillna("")
    place = df[t.place_property].where(df[t.place_property].notna(), "").astype(str) if t.place_property else ""
    unnamed = (label + ", " + place).str.strip(", ")
    coded = (label + " " + name).str.strip()
    is_word = name.str.contains(r"[^\W\d_]{3}", regex=True)
    title = name.where(is_word, coded).where(name != "", unnamed)
    return title.where(title != "", df["id"]).astype(str)


def _finish(df: pd.DataFrame, t: ObjectType, tier: str) -> pd.DataFrame:
    df = df.copy()
    for p in t.properties:
        if p not in df.columns:
            df[p] = None
    df["id"] = df[t.key].astype(str)
    df["title"] = _titles(df, t)
    if t.row_tier:
        df["tier"] = df[t.row_tier].fillna(tier).astype(str)
    else:
        df["tier"] = tier
    keep = ["id", "title", "tier", *[p for p in t.properties if p not in ("id", "title", "tier")]]
    if "lon" in df.columns:
        keep += ["lon", "lat", *[c for c in EXTENT if c in df.columns]]
    if t.key not in keep:
        keep.append(t.key)
    return df[list(dict.fromkeys(keep))].reset_index(drop=True)


def scoped_tier(t: ObjectType, release_id: str | None) -> str:
    """The clearance a release-scoped type needs: its declared tier, but public on the synthetic territory."""
    if t.scope == "release" and release_id and release_id.split("-", 1)[0] == SYNTHETIC_PREFIX:
        return "public"
    return t.tier


def _commune_of(pts: gpd.GeoSeries, areas: gpd.GeoDataFrame) -> pd.DataFrame:
    """Name and code of the commune each point lies in (None outside every commune, e.g. at sea)."""
    communes = areas.loc[areas["level"] == "commune", ["name", "code", areas.geometry.name]]
    hit = gpd.sjoin(gpd.GeoDataFrame(geometry=pts), communes.to_crs(pts.crs), how="left", predicate="within")
    return pd.DataFrame(hit.loc[~hit.index.duplicated(), ["name", "code"]]).reindex(pts.index).astype(object)


def _kept(maxsize: int) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """``lru_cache`` that builds a value once: requests arriving meanwhile wait for it instead of building it again."""
    def wrap(build: Callable[..., Any]) -> Callable[..., Any]:
        cached, lock = lru_cache(maxsize=maxsize)(build), threading.Lock()

        @wraps(build)
        def get(*args: Any) -> Any:
            with lock:
                return cached(*args)

        return get
    return wrap


@_kept(maxsize=16)
def _release_table(release_id: str, table: str, data: str) -> pd.DataFrame:
    from resilink.experiments.runner import get_release

    rel = get_release(release_id, Path(data) if data else None)
    if not rel.has(table):
        return pd.DataFrame()
    df = rel.read(table)
    if isinstance(df, gpd.GeoDataFrame) and df.geometry is not None and len(df):
        geom = df.geometry
        pts = geom.where(geom.geom_type.isin(["Point"]), geom.representative_point())
        pts = gpd.GeoSeries(pts, crs=df.crs)
        if "commune" not in df.columns and table != "admin_areas" and rel.has("admin_areas"):
            df[["commune", "commune_code"]] = _commune_of(pts, rel.read("admin_areas"))
        pts = pts.to_crs(4326)
        df = pd.DataFrame(df.drop(columns=df.geometry.name))
        df["lon"], df["lat"] = np.round(pts.x.to_numpy(), 6), np.round(pts.y.to_numpy(), 6)
    if table == "hazard_scenarios":
        df["name"] = [scenario_title(r) for r in df.to_dict("records")]
        if "set_kind" in df.columns:  # a past event has a weight in the average year, not a return period
            df["return_period_y"] = df["return_period_y"].where(df["set_kind"] != "event_catalogue")
    return pd.DataFrame(df)


def _placed(df: pd.DataFrame, t: ObjectType, release_id: str, data: str) -> pd.DataFrame:
    """The objects with their extent and its centre, from the table that holds their shapes."""
    from resilink.experiments.runner import get_release

    rel = get_release(release_id, Path(data) if data else None)
    if t.shapes is None or not rel.has(t.shapes.table):
        return df
    extents = gpq.read_extents(rel.root / rel.manifest.tables[t.shapes.table].path, t.shapes.key).round(6)
    df = df.join(extents, on=t.key)
    return df.assign(lon=((df["west"] + df["east"]) / 2).round(6), lat=((df["south"] + df["north"]) / 2).round(6))


def _releases(root: Path | None) -> pd.DataFrame:
    from resilink.io.release import list_releases

    rows = []
    for m in list_releases(root):
        qa = m.qa or {}
        rows.append({"release_id": m.release_id, "territory": str(m.territory.get("id", "")),
                     "territory_name": str(m.territory.get("name", m.territory.get("id", ""))),
                     "assets": m.tables["nodes"].rows if "nodes" in m.tables else 0,
                     "lines": m.tables["edges"].rows if "edges" in m.tables else 0, "tables": len(m.tables),
                     "qa_status": qa.get("status", "-") if isinstance(qa, dict) else "-",
                     "sources": sorted({s.get("source") for s in m.snapshots if s.get("source")}),
                     "sources_count": len({s.get("source") for s in m.snapshots if s.get("source")}),
                     "code_commit": str((m.code or {}).get("commit", ""))[:12]})
    return pd.DataFrame(rows, columns=["release_id", "territory", "territory_name", "assets", "lines", "tables",
                                       "qa_status", "sources", "sources_count", "code_commit"])


def _newest_first(df: pd.DataFrame, when: str) -> pd.DataFrame:
    return df.sort_values(when, ascending=False, na_position="last", kind="stable", ignore_index=True)


def _runs(root: Path | None) -> pd.DataFrame:
    from resilink.io.results import ResultsStore

    store = ResultsStore(root)
    rows = []
    for r in store.list_runs():
        m = store.manifest(r["run_id"])
        rows.append({"run_id": r["run_id"], "experiment": r["experiment"], "release": r["release"],
                     "finished_at": m.get("finished_at"), "worlds": m.get("cascade_simulations"),
                     "elapsed_s": m.get("elapsed_s"), "maturity": m.get("maturity"), "outputs_tier": m.get("tier"),
                     "code_commit": str((m.get("code") or {}).get("commit", ""))[:12],
                     "tier": "restricted" if r["tier"] == "restricted" else "public"})  # what a run is, not its results
    return _newest_first(pd.DataFrame(rows, columns=["run_id", "experiment", "release", "finished_at", "worlds",
                                                     "elapsed_s", "maturity", "outputs_tier", "code_commit", "tier"]),
                         "finished_at")


def _scores(root: Path | None) -> pd.DataFrame:
    from resilink.benchmarks import list_scores

    rows = [{"score_id": f"{s.benchmark}/{s.run_id}", "benchmark": s.benchmark, "release": s.release_id,
             "run_id": s.run_id, "method_id": "lab_simulation", "computed_at": s.computed_at, "observed": (s.truth or {}).get("observed"), "tier": s.tier}
            for s in list_scores(root)]
    return _newest_first(pd.DataFrame(rows, columns=["score_id", "benchmark", "release", "run_id", "method_id", "computed_at",
                                                     "observed", "tier"]), "computed_at")


def _sources() -> pd.DataFrame:
    from resilink.etl.contracts import load_sources

    rows = [{"source_id": sid, "provider": s.provider, "role": s.role, "connector": s.connector, "format": s.format,
             "licence": s.licence, "sensitivity": s.sensitivity, "refresh": s.refresh, "priority": s.priority,
             "docs_url": s.docs_url} for sid, s in load_sources().items()]
    return pd.DataFrame(rows)


def _knowledge_store(root: Path | None) -> Any:
    from resilink.knowledge.store import KnowledgeStore

    return KnowledgeStore(root / "knowledge" / "knowledge.duckdb" if root else None)


def _documents(root: Path | None) -> pd.DataFrame:
    from resilink.knowledge.corpus import entries

    stored = _knowledge_store(root).documents()
    pages = dict(zip(stored["doc_id"], stored["pages"], strict=True)) if len(stored) else {}
    rows = [{"doc_id": e.doc_id, "title": e.title, "publisher": e.publisher, "published": e.published,
             "kind": e.kind, "language": e.language, "licence": e.licence, "tier": e.tier,
             "pages": pages.get(e.doc_id), "url": e.url} for e in entries()]
    return pd.DataFrame(rows)


def _stated(value: Any, low: Any, high: Any) -> str:
    """'3', '10 to 15', 'up to 20', 'at least 10'."""
    def given(x: Any) -> bool:
        return not (x is None or (isinstance(x, float) and np.isnan(x)))

    if given(value):
        return f"{value:g}"
    if given(low) and given(high):
        return f"{low:g} to {high:g}"
    return f"up to {high:g}" if given(high) else f"at least {low:g}"


def _evidence(root: Path | None) -> pd.DataFrame:
    from resilink.knowledge.corpus import entries
    from resilink.knowledge.evidence import load_ledger

    doc_tier = {e.doc_id: e.tier for e in entries()}
    rows: dict[str, dict[str, Any]] = {}
    for q, f in load_ledger().items():
        for e in f.evidence:
            rows[e.evidence_id] = {**e.model_dump(), "quantity": q, "status": "accepted", "in_git": True}
    store = _knowledge_store(root).evidence()
    for r in store.to_dict("records"):
        if r["evidence_id"] not in rows:
            rows[r["evidence_id"]] = {**r, "in_git": False}
    df = pd.DataFrame(list(rows.values()), columns=["evidence_id", "quantity", "value", "low", "high", "unit",
                                                    "conditions", "doc_id", "page", "quote", "status", "in_git",
                                                    "reviewer"])
    df["statement"] = [f"{q} = {_stated(v, lo, hi)} {u}" for q, v, lo, hi, u in
                       zip(df["quantity"], df["value"], df["low"], df["high"], df["unit"], strict=True)]
    df["tier"] = df["doc_id"].map(doc_tier).fillna("public")
    return df


def _backup(b: dict[str, Any]) -> str:
    if b.get("family") == "gamma":
        return f"gamma, mean {b.get('mean')} h, cv {b.get('cv')}"
    return f"{b.get('value') or 0} h"


def _rules() -> pd.DataFrame:
    from resilink.io.paths import load_yaml
    from resilink.knowledge.evidence import RULES_FILE

    def name(qualified: str) -> str:  # 'telecom.mobile_site' -> 'Mobile site'
        return load_ontology().class_label(str(qualified).split(".", 1)[-1])

    rows = []
    for r in load_yaml(RULES_FILE)["rules"]:
        rows.append({**{k: r.get(k) for k in ("id", "dependent", "supporter", "mechanism", "dep_type", "group_mode",
                                              "k", "lambda_m", "max_distance_m", "status", "rationale")},
                     "statement": f"{name(r['dependent'])} relies on {name(r['supporter'])} "
                                  f"({str(r['mechanism']).replace('_', ' ')})",
                     "backup": _backup(r.get("backup_h") or {}), "evidence_ids": list(r.get("evidence_ids", [])),
                     "assumption_ids": list(r.get("assumption_ids", []))})
    return pd.DataFrame(rows)


def _dependency_sources(root: Path | None) -> pd.DataFrame:
    """Files and installed models; the links of each run belong to the run."""
    from resilink.experiments.dependency_sources import list_sources, rules_file
    from resilink.io.paths import load_yaml
    from resilink.knowledge.evidence import RULES_FILE

    curated = [r["id"] for r in load_yaml(RULES_FILE)["rules"]]
    return pd.DataFrame([{**{k: getattr(s, k) for k in ("id", "title", "kind", "tier", "description", "default", "model",
                                                        "file", "problem")},
                          "releases": list(s.releases),
                          "rule_ids": curated if s.component and rules_file(s) == RULES_FILE else []}
                         for s in list_sources(root, runs=False)])


def _questions() -> pd.DataFrame:
    from resilink.studies.registers import registers

    return pd.DataFrame([{"question_id": q.id, "text": q.text, "when": q.when, "about": q.about, "gives": " or ".join(q.gives),
                          "actions": q.actions} for q in registers().questions.values()])


def _papers(root: Path | None) -> pd.DataFrame:
    from resilink.studies.registers import registers

    return pd.DataFrame([{"paper_id": p.id, "title": p.title, "short": p.short, "authors": ", ".join(p.authors), "year": p.year,
                          "journal": p.journal, "summary": p.summary, "read": p.read,
                          "brings": [f"{x.brings} ({x.becomes}, {x.status})" for x in p.parts],
                          "doi_url": f"https://doi.org/{p.doi}" if p.doi else None, "origin": p.origin, "hal_url": f"https://hal.science/{p.hal}" if p.hal else None}
                         for p in registers(root).papers.values()])


def _methods(root: Path | None) -> pd.DataFrame:
    from resilink.studies.registers import registers

    reg = registers(root)
    return pd.DataFrame([{"method_id": m.id, "title": m.title, "way": m.way, "gives": m.gives,
                          "maturity": None if m.way == "planned" else m.maturity,
                          "version": m.version or None, "summary": m.summary, "paper_id": m.paper, "question_ids": m.questions,
                          "question": next(reg.question(q).text for q in m.questions), "step": m.step or None,
                          "origin": m.origin, "created_at": m.created_at or None, "assumption_ids": m.assumptions} for m in reg.methods.values()])


STUDY_COLUMNS = ["study_id", "title", "question", "question_id", "release", "answers", "computed", "limits", "about", "origin",
                 "problem", "tier"]


def _studies(root: Path | None) -> pd.DataFrame:
    from resilink.studies import service

    rows = []
    for s in service.list_studies(root):
        found = service.answers_of(s)
        limits = s.definition.limits if s.definition else None
        rows.append({"study_id": s.id, "title": s.title, "question": s.ask().text if s.question else None,
                     "question_id": s.question or None, "release": s.release_id or None, "answers": len(found),
                     "computed": sum(bool(a.run_id) or a.kind == "finding" for a in found), "about": s.about, "origin": s.origin,
                     "limits": None if limits is None else " and ".join(x for x in (
                         f"at most {limits.max_actions} actions" if limits.max_actions else "",
                         f"{limits.budget:g} {limits.unit}".strip() if limits.budget else "") if x) or None,
                     "problem": s.problem or None, "tier": service.study_tier(s).label})
    return pd.DataFrame(rows, columns=STUDY_COLUMNS)


RESULT_COLUMNS = ["result_id", "title", "study", "study_id", "method", "method_id", "kind", "actions", "cost", "run_id",
                  "created_at", "created_by", "release", "notes", "tier"]


def _results(root: Path | None) -> pd.DataFrame:
    """The answers of every study: totals only, never which assets a plan names."""
    from resilink.domain.vocab import Tier
    from resilink.studies import service
    from resilink.studies.registers import registers

    methods, rows = registers(root).methods, []
    for s in service.list_studies(root):
        for a in service.answers_of(s):
            if not (a.run_id or a.kind == "finding"):
                continue
            rows.append({"result_id": f"{s.id}/{a.id}", "title": a.title, "study": s.title, "study_id": s.id,
                         "method": methods[a.method].title if a.method in methods else a.method, "method_id": a.method, "kind": a.kind, "actions": a.actions,
                         "cost": a.cost, "run_id": a.run_id, "created_at": a.created_at, "created_by": a.created_by or None,
                         "release": a.release_id, "notes": list(a.notes),
                         "tier": max(a.tier, service.study_tier(s), Tier.PUBLIC).label})
    return pd.DataFrame(rows, columns=RESULT_COLUMNS)


def _assumptions() -> pd.DataFrame:
    from resilink.io.paths import load_yaml

    rows = [{**{k: a.get(k) for k in ("id", "title", "statement", "grade", "sensitivity", "rationale")},
             "evidence_ids": list(a.get("evidence_ids", []))}
            for a in load_yaml("knowledge/assumptions.yaml")["assumptions"]]
    return pd.DataFrame(rows)


def _proposals(root: Path | None) -> pd.DataFrame:
    df = _knowledge_store(root).list_proposals()
    cols = ["proposal_id", "title", "kind", "status", "created_by", "created_at", "reviewer", "decided_at",
            "decision_note", "evidence_id"]
    if not len(df):
        return pd.DataFrame(columns=cols)
    df = df.copy()
    df["evidence_id"] = [json.loads(p).get("evidence_id") if k == "evidence" else None
                         for k, p in zip(df["kind"], df["payload_json"], strict=True)]
    for c in ("created_at", "decided_at"):
        df[c] = df[c].astype(str).replace({"NaT": None, "None": None})
    return _newest_first(df[cols], "created_at")


def _ontology_mtime() -> float:
    return resolve(ONTOLOGY_FILE).stat().st_mtime


@_kept(maxsize=16)
def _release_frame(type_json: str, release_id: str, data: str, ontology_mtime: float) -> pd.DataFrame:
    """A release never changes, so its finished frame is kept; a changed ontology (class names) builds it again."""
    t = ObjectType.model_validate_json(type_json)
    df = _release_table(release_id, str(t.source.table), data)
    if not len(df):  # the release has no such table
        df = pd.DataFrame(columns=list(dict.fromkeys([t.key, *t.properties])))
    else:
        for column, value in t.source.where.items():
            df = df[df[column] == value]
        df = _placed(df, t, release_id, data)
    return _finish(df, t, scoped_tier(t, release_id))


def fold(text: str) -> str:
    """Lower case without accents, so 'etang' finds "Berre-l'Étang"."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()


def _search_text(df: pd.DataFrame, t: ObjectType) -> pd.Series:
    """One folded text per object: its key, its title and its search properties."""
    cols = [c for c in dict.fromkeys(["id", "title", *t.search]) if c in df.columns]
    text = pd.Series("", index=df.index, dtype=object)
    for c in cols:
        text = text + " " + df[c].where(df[c].notna(), "").astype(str)
    distinct = {x: fold(x) for x in text.unique()}
    return text.map(distinct)


@_kept(maxsize=16)
def _release_search_text(type_json: str, release_id: str, data: str, ontology_mtime: float) -> pd.Series:
    return _search_text(_release_frame(type_json, release_id, data, ontology_mtime), ObjectType.model_validate_json(type_json))


def matches(df: pd.DataFrame, t: ObjectType, query: str, release_id: str | None, root: Path | None) -> np.ndarray:
    """Which objects match a query: every word appears in the key, the title or a search property, in any order."""
    if t.scope == "release" and release_id:
        text = _release_search_text(t.model_dump_json(), release_id, _data(root), _ontology_mtime())
    else:
        text = _search_text(df, t)
    hit = np.ones(len(df), dtype=bool)
    for word in fold(query).split():
        hit &= text.str.contains(word, regex=False).to_numpy(dtype=bool)
    return hit


def frame(t: ObjectType, release_id: str | None, root: Path | None) -> pd.DataFrame:
    """All objects of type ``t`` (in ``release_id`` for a release-scoped type), before any clearance filter."""
    kind = t.source.kind
    if t.scope == "release":
        if not release_id:
            raise ValueError(f"{t.label} objects live inside a release: give a release")
        return _release_frame(t.model_dump_json(), release_id, _data(root), _ontology_mtime())
    readers = {"releases": lambda: _releases(root), "runs": lambda: _runs(root), "benchmark_scores": lambda: _scores(root),
               "data_sources": _sources, "documents": lambda: _documents(root), "evidence": lambda: _evidence(root),
               "dependency_rules": _rules, "assumptions": _assumptions,
               "dependency_sources": lambda: _dependency_sources(root), "proposals": lambda: _proposals(root),
               "questions": _questions, "papers": lambda: _papers(root), "methods": lambda: _methods(root), "studies": lambda: _studies(root),
               "results": lambda: _results(root)}
    return _finish(readers[kind](), t, t.tier)


# ------------------------------------------------------------------------------- dependencies (shared)
@_kept(maxsize=4)
def compiled_network(release_id: str, data: str) -> Any:
    """The compiled network of a release (cached; also used by the network ops)."""
    from resilink.experiments.runner import get_release
    from resilink.network.compiled import compile_network

    return compile_network(get_release(release_id, Path(data) if data else None))


@_kept(maxsize=8)
def _dependency_table(key: str, source_id: str, release_id: str, data: str) -> pd.DataFrame:
    from resilink.experiments.dependency_sources import get_source, source_table
    from resilink.experiments.runner import get_release

    root = Path(data) if data else None
    return source_table(get_source(source_id, root), get_release(release_id, root), compiled_network(release_id, data), root)


def dependency_frame(release_id: str, data: str, source_id: str | None = None) -> pd.DataFrame:
    """The candidate links between systems of a release, from a dependency source (the default one if none is named).
    Kept until the source changes: its files, its parameters or its model's code."""
    from resilink.experiments.dependency_sources import get_source, source_key

    source = get_source(source_id, Path(data) if data else None)
    return _dependency_table(source_key(source), source.id, release_id, data)
