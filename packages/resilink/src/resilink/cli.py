"""`resilink` CLI — a generated projection of the Operation Registry plus pipeline commands (invariant I7:
everything an agent can do, a human can do here, with AI switched off)."""

from __future__ import annotations

import getpass
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Annotated

import pandas as pd
import typer

from resilink.domain.vocab import Tier
from resilink.experiments.runner import results_hash, run_experiment
from resilink.io.paths import load_env_file, load_experiment
from resilink.io.results import ResultsStore
from resilink.knowledge.store import KnowledgeStore
from resilink.ops import REGISTRY, SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context

app = typer.Typer(no_args_is_help=True, help="RESILINK digital lab")
ops_app = typer.Typer(no_args_is_help=True, help="Operation Registry (same ops as MCP / agents / UI)")
kn_app = typer.Typer(no_args_is_help=True, help="Knowledge plane")
etl_app = typer.Typer(no_args_is_help=True, help="Open-data connectors, raw snapshots, drift detection")
plugins_app = typer.Typer(no_args_is_help=True, help="Registered system packs, slots and models (ADR-0008)")
@app.callback()
def _setup() -> None:
    """Read the keys in .env (git-ignored), and write UTF-8 even when piped on Windows (the console code page would
    garble names like "Bouches-du-Rhône")."""
    load_env_file()
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None and (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8":
            reconfigure(encoding="utf-8")


app.add_typer(ops_app, name="ops")
app.add_typer(kn_app, name="knowledge")
app.add_typer(etl_app, name="etl")
bench_app = typer.Typer(no_args_is_help=True, help="Proving ground: score runs against observed events")
app.add_typer(bench_app, name="benchmark")
tiles_app = typer.Typer(no_args_is_help=True, help="Vector tiles of a release (PMTiles, served by Martin)")
app.add_typer(tiles_app, name="tiles")
app.add_typer(plugins_app, name="plugins")


deps_app = typer.Typer(no_args_is_help=True, help="Dependency sources: where the links between systems come from (ADR-0012)")
app.add_typer(deps_app, name="dependencies")


def _describe_links(table: pd.DataFrame) -> str:
    known = int((table["basis"] == "known").sum()) if "basis" in table.columns else 0
    return (f"{len(table):,} links for {table['dependent_rid'].nunique():,} assets, "
            f"{known:,} of them known and {len(table) - known:,} inferred")


@deps_app.command("list")
def dependencies_list(release: str = "") -> None:
    """Show every dependency source: approved, imported, installed models, and past runs."""
    from resilink.experiments.dependency_sources import list_sources

    for s in list_sources(release_id=release or None):
        typer.echo(f"{'*' if s.default else ' '} {s.id:<34} {s.kind:<16} {s.tier:<10} {s.title}")
        if s.problem:
            typer.echo(f"      cannot be used: {s.problem}")


@deps_app.command("check")
def dependencies_check(source_id: str, release: str) -> None:
    """Build the links of a source on a release and say what it gives."""
    from resilink.experiments.dependency_sources import get_source, source_table
    from resilink.experiments.runner import get_release
    from resilink.network.compiled import compile_network

    try:
        rel = get_release(release)
        table = source_table(get_source(source_id), rel, compile_network(rel))
    except (ValueError, FileNotFoundError) as exc:
        typer.echo(f"not usable: {exc}")
        raise typer.Exit(1) from None
    typer.echo(_describe_links(table))


@deps_app.command("import")
def dependencies_import(path: Path, release: Annotated[str, typer.Option(help="The release to check the file on")],
                        title: Annotated[str, typer.Option(help="Its name in the workspace")],
                        tier: Annotated[str, typer.Option(help="public, internal or restricted")] = "restricted",
                        description: str = "", name: Annotated[str, typer.Option(help="Its id (default: the file name)")] = "",
                        only_these: Annotated[bool, typer.Option(help="Do not let the approved rules cover the other assets")] = False,
                        replace: Annotated[bool, typer.Option(help="Replace the imported source of the same name")] = False) -> None:
    """Import a rules file, or a list of links (CSV, Parquet, YAML), as a dependency source kept on this computer.
    It is checked on a release first; nothing is kept if it fails."""
    from resilink.experiments.dependency_sources import import_source
    from resilink.experiments.runner import get_release
    from resilink.network.compiled import compile_network

    try:
        rel = get_release(release)
        source, table = import_source(path, rel, compile_network(rel), title=title, tier=Tier.parse(tier).label,
                                      description=description, with_rules=not only_these, name=name or None,
                                      replace_existing=replace)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        typer.echo(f"not imported: {exc}")
        raise typer.Exit(1) from None
    typer.echo(f"imported as {source.id} ({source.tier}): {_describe_links(table)}")


@plugins_app.command("list")
def plugins_list() -> None:
    """Show installed system packs, slots and models, their pinned code, and any plugin refused (with why)."""
    from resilink.registry import get_registry

    typer.echo(json.dumps(get_registry().describe(), indent=2, ensure_ascii=False))


@etl_app.command("describe")
def etl_describe(source_id: str) -> None:
    """Show live portal metadata (fields, geometry, licence, last modification) for a registered source."""
    from resilink.etl.connectors import CONNECTORS
    from resilink.etl.contracts import load_sources

    spec = load_sources()[source_id]
    meta = CONNECTORS[spec.connector].describe(spec)
    typer.echo(json.dumps(meta.model_dump(exclude={"raw"}), ensure_ascii=False, indent=2))


@etl_app.command("fetch")
def etl_fetch(source_id: str, territory: str = "configs/territories/bdr.yaml", limit: int | None = None,
              accept_drift: bool = False) -> None:
    """Fetch a territory-filtered raw snapshot (immutable; fails on breaking schema drift). Then `dvc add` it."""
    from resilink.etl.contracts import load_sources
    from resilink.etl.snapshot import DriftError, fetch_snapshot
    from resilink.io.paths import load_territory

    try:
        snap, report = fetch_snapshot(load_sources()[source_id], load_territory(territory), limit=limit,
                                      accept_drift=accept_drift)
    except DriftError as exc:
        typer.echo(f"DRIFT — human decision required:\n{exc.report.model_dump_json(indent=2)}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps({"snapshot_id": snap.snapshot_id, "path": snap.path, "rows": snap.rows,
                           "drift": report.model_dump() if report else None}, ensure_ascii=False, indent=2))


@etl_app.command("imports")
def etl_imports(check: str = typer.Option(None, help="A mapping file to check without registering it")) -> None:
    """Operator imports (OPX): the mapping files of configs/imports/, checked, with the columns each may fill."""
    from resilink.etl.adapters.generic_mapping import (
        IMPORTS_DIR,
        allowed_columns,
        load_mapping,
        replaced_subsystem,
    )
    from resilink.io.paths import resolve

    paths = [Path(check)] if check else sorted(resolve(IMPORTS_DIR).glob("*.yaml"))
    if not paths:
        typer.echo(f"no mapping in {IMPORTS_DIR}/ (example: {IMPORTS_DIR}/examples/opx_substations.yaml)")
    for p in paths:
        m = load_mapping(p)
        allowed = allowed_columns(m.target.layer, m.target.cls)
        mode = f"replaces {replaced_subsystem(m)}" if m.mode == "replace" else f"merge, precedence {m.precedence}"
        typer.echo(f"import.{m.name}: {m.source_id} -> {m.target.layer}.{m.target.cls} ({m.sensitivity}, "
                   f"{mode})\n    columns: {', '.join(m.columns) or '-'}\n"
                   f"    allowed: {', '.join(f'{k} [{u}]' for k, u in sorted(allowed.items()))}")


@etl_app.command("adapters")
def etl_adapters(territory: str = "configs/territories/bdr.yaml") -> None:
    """List adapters (sources -> canonical tables) in run order, with what is staged for the territory."""
    from resilink.etl.adapters import ADAPTERS
    from resilink.etl.staging import list_staged, ordered
    from resilink.io.paths import load_territory

    staged = {s.table: s for s in list_staged(load_territory(territory).id)}
    for a in ordered(ADAPTERS):
        state = ", ".join(f"{t}: {staged[t].rows} rows ({staged[t].adapter})" if t in staged else f"{t}: not staged"
                          for t in a.produces)
        typer.echo(f"{a.id}@{a.version}  sources={list(a.sources)}  needs={list(a.needs)}\n    {state}")


@etl_app.command("stage")
def etl_stage(adapter_id: str = typer.Argument(None, help="Adapter id; all adapters in run order if omitted"),
              territory: str = "configs/territories/bdr.yaml") -> None:
    """Build canonical tables for the territory from the latest raw snapshots (data/staging/<territory>/)."""
    from resilink.etl.adapters import ADAPTERS
    from resilink.etl.staging import ordered, stage
    from resilink.io.paths import load_territory

    terr = load_territory(territory)
    for a in [ADAPTERS[adapter_id]] if adapter_id else ordered(ADAPTERS):
        for rec in stage(a.id, terr):
            typer.echo(json.dumps(rec.model_dump(mode="json", exclude={"staged_at"}), ensure_ascii=False, indent=2))


@etl_app.command("release")
def etl_release(version: str = typer.Option(..., help="CalVer of the release, e.g. 2027.01.0"),
                territory: str = "configs/territories/bdr.yaml",
                dry_run: bool = typer.Option(False, help="Build and check without publishing")) -> None:
    """Assemble a release from the staged tables, run its QA gates and publish it if they all pass.
    The QA report is written to data/qa/<release id>.json either way."""
    from resilink.etl.release import build_release, publish
    from resilink.io.hashing import canonical_json
    from resilink.io.paths import data_root, load_territory

    build = build_release(load_territory(territory), version)
    report = data_root() / "qa" / f"{build.release_id}.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(canonical_json(build.qa), encoding="utf-8")
    for g in build.qa["gates"]:
        bounds = f">= {g['minimum']}" if g["maximum"] is None else f"in [{g['minimum']}, {g['maximum']}]"
        typer.echo(f"{'PASS' if g['pass'] else 'FAIL'}  {g['id']}: {g['value']} ({bounds})  {g['text']}")
    typer.echo(f"QA report: {report}")
    if dry_run:
        return
    if not build.passed:
        raise typer.Exit(1)
    rel = publish(build)
    typer.echo(f"published {rel.release_id} at {rel.root} (content hash {rel.manifest.content_hash()[:16]})")


@bench_app.command("score")
def benchmark_score(benchmark_id: str,
                    run: Annotated[str | None, typer.Option(help="Run id (default: latest campaign)")] = None) -> None:
    """Score a run against the observed event of benchmarks/<id>/benchmark.yaml; aggregates go to data/benchmarks/."""
    from resilink.benchmarks import score_benchmark

    s = score_benchmark(benchmark_id, run_id=run)
    typer.echo(f"{s.benchmark} - run {s.run_id} on {s.release_id}")
    typer.echo("truth: " + json.dumps(s.truth, ensure_ascii=False))
    for sid, v in s.scenarios.items():
        a = v["all"]
        typer.echo(f"  {sid:24s} AUC {a.get('auc')}  Brier skill {a.get('brier_skill')}  predicted {a['predicted']}"
                   f"  observed {a['observed']}  commune rho {a.get('commune_spearman')}")
    typer.echo(f"written: {s.path}")


@bench_app.command("list")
def benchmark_list() -> None:
    """Scores written so far (aggregates only)."""
    from resilink.benchmarks import list_scores

    for s in list_scores():
        typer.echo(f"{s.computed_at}  {s.benchmark}  {s.release_id}  {s.run_id}  {s.path}")


@tiles_app.command("build")
def tiles_build(release_id: str,
                only: Annotated[list[str] | None, typer.Option(help="Build only these tilesets")] = None) -> None:
    """Build the vector tilesets of a release (configs/layers.yaml `tilesets`) into data/tiles/ with tippecanoe
    (Docker). Serve them with: docker compose -f docker/compose.yaml --profile tiles up -d"""
    from resilink.etl.tiles import build_tiles

    for ts in build_tiles(release_id, only=only or ()):
        typer.echo(f"{ts.file}  tier={ts.tier}  zooms={ts.zooms[0]}-{ts.zooms[1]}  features={ts.features}")
    typer.echo("Martin reads new files at start: docker compose -f docker/compose.yaml --profile tiles restart martin")


@tiles_app.command("list")
def tiles_list(release_id: str) -> None:
    """Show the tilesets built for a release."""
    from resilink.etl.tiles import load_manifest

    m = load_manifest(release_id)
    typer.echo(json.dumps(m, indent=2, ensure_ascii=False) if m else f"no tiles built for {release_id}")


@app.command()
def demo(config: str = "configs/experiments/synthetic_demo.yaml") -> None:
    """Build the synthetic release (if needed), run the demo experiment and print headline metrics."""
    cfg = load_experiment(config)
    res = run_experiment(cfg)
    m = ResultsStore().read(res.run_id, "metrics")
    eal = m[(m["metric"] == "eal") & (m["sector"] == "all")].iloc[0]
    typer.echo(f"run_id={res.run_id} cached={res.cached} simulations={res.manifest['cascade_simulations']} "
               f"elapsed_s={res.manifest['elapsed_s']}")
    typer.echo(f"EAL (all sectors) = {eal['value']:.0f} people-hours/year  [p05 {eal['p05']:.0f}, p95 {eal['p95']:.0f}]")
    amp = m[(m["metric"] == "amplification_ratio") & (m["sector"] == "all")]
    for row in amp.itertuples():
        typer.echo(f"amplification ratio {row.scenario_id}: {row.value:.2f}")


@app.command()
def run(config: str, force: bool = False) -> None:
    """Run an experiment config (cache hit if identical inputs were already run)."""
    res = run_experiment(load_experiment(config), force=force)
    typer.echo(json.dumps({"run_id": res.run_id, "cached": res.cached, "path": str(res.path)}))


@app.command()
def reproduce(run_id: str) -> None:
    """Re-execute a run in a scratch store and compare result-table hashes (no LLM involved, invariant I3)."""
    from resilink.domain.config import ExperimentConfig

    store = ResultsStore()
    cfg = ExperimentConfig.model_validate(store.manifest(run_id)["config"])
    scratch = Path(tempfile.mkdtemp(prefix="resilink-repro-"))
    try:
        res = run_experiment(cfg, store=ResultsStore(scratch), force=True)
        a, b = results_hash(store, run_id), results_hash(ResultsStore(scratch), res.run_id)
        typer.echo(f"original {a[:16]}  reproduced {b[:16]}  -> {'IDENTICAL' if a == b else 'DIFFERENT'}")
        raise typer.Exit(0 if a == b else 1)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@ops_app.command("list")
def ops_list() -> None:
    """List operations with side-effect class and minimum tier."""
    load_builtin_ops()
    for s in REGISTRY.all():
        typer.echo(f"{s.name:32s} {s.side_effect.label:8s} {s.min_tier.label:10s} {s.cost_hint:4s} {s.summary.splitlines()[0][:90]}")


@ops_app.command("schema")
def ops_schema(name: str) -> None:
    """Print the strict JSON input schema of an op (what agents and MCP clients see)."""
    load_builtin_ops()
    typer.echo(json.dumps(REGISTRY.get(name).input_json_schema(), indent=2))


@ops_app.command("call")
def ops_call(
    name: str,
    payload: str = typer.Argument("{}", help="JSON input for the op"),
    tier: str = "internal",
    autonomy: str = "compute",
) -> None:
    """Call an op as a human principal, e.g. resilink ops call hazards.list_scenarios '{}'."""
    load_builtin_ops()
    principal = f"human:{getpass.getuser()}"
    ctx = make_context(principal, tier=Tier.parse(tier), autonomy=SideEffect[autonomy.upper()])
    res = call(name, json.loads(payload), ctx)
    typer.echo(res.to_json())


@kn_app.command("refresh")
def knowledge_refresh() -> None:
    """Re-index curated knowledge (rules, assumptions, ontology, fragility) for BM25 search."""
    typer.echo(f"indexed {KnowledgeStore().refresh_curated()} entities")


@kn_app.command("search")
def knowledge_search(query: str, limit: int = 6,
                     docs: bool = typer.Option(False, "--docs", help="Search the document corpus instead")) -> None:
    ks = KnowledgeStore()
    if docs:
        typer.echo(ks.search_chunks(query, limit, max_tier="internal")[["doc_id", "page", "score", "text"]]
                   .assign(text=lambda d: d["text"].str.slice(0, 100)).to_string(index=False))
        return
    if ks.entity_count() == 0:
        ks.refresh_curated()
    typer.echo(ks.search(query, limit)[["kid", "label", "score"]].to_string(index=False))


@kn_app.command("ingest")
def knowledge_ingest(doc_ids: Annotated[list[str] | None, typer.Argument(help="Documents to (re)ingest; all when omitted")] = None,
                     force: bool = typer.Option(False, help="Re-extract documents already stored")) -> None:
    """Fetch, check against the SHA-256 pin, extract and index the corpus (knowledge/corpus.yaml + lab docs)."""
    from resilink.knowledge.corpus import ingest

    r = ingest(KnowledgeStore(), doc_ids or None, force=force)
    typer.echo(f"ingested {len(r.ingested)}, unchanged {len(r.unchanged)}, removed {len(r.dropped)}; "
               f"{r.chunks} chunks indexed")
    for doc_id, sha in r.unpinned.items():
        typer.echo(f"  unpinned {doc_id}: add `sha256: {sha}` to knowledge/corpus.yaml after checking the file")
    for doc_id, err in r.failed.items():
        typer.echo(f"  FAILED {doc_id}: {err}", err=True)
    if r.failed:
        raise typer.Exit(1)


@kn_app.command("export-evidence")
def knowledge_export_evidence() -> None:
    """Add the evidence accepted in the Review queue to the ledger in git (knowledge/evidence/accepted/), for a PR."""
    from resilink.knowledge.evidence import export_accepted

    r = export_accepted(KnowledgeStore())
    typer.echo(f"added {len(r.added)}, already in the ledger {len(r.already)}")
    for f in r.files:
        typer.echo(f"  wrote {f}")
    for c in r.conflicts:
        typer.echo(f"  CONFLICT {c}: in the ledger with other values; resolve it by hand", err=True)
    for e in r.rejected_in_store:
        typer.echo(f"  {e} is in the ledger but rejected in this store: remove it by a reviewed change if so", err=True)
    if r.conflicts:
        raise typer.Exit(1)


@kn_app.command("check")
def knowledge_check() -> None:
    """Rules, assumptions and accepted evidence agree; fitted backups equal what their evidence gives; quotes are on
    their pages (for the documents ingested here)."""
    from resilink.knowledge.evidence import check

    r = check(store=KnowledgeStore())
    for rule_id, spec in r.fits.items():
        typer.echo(f"  {rule_id}: backup {spec}")
        for c in r.cross.get(rule_id, []):
            stated = ", ".join(f"{e['value'] if e['value'] is not None else (e['low'], e['high'])} ({e['doc_id']} "
                               f"p. {e['page']})" for e in c["evidence"]) or "no accepted evidence"
            typer.echo(f"    cross-check {c['quantity']}: prior {c['prior']:.2f}, evidence {stated}")
    typer.echo(f"quotes checked {r.quotes_checked}" + (f", documents not ingested here: {r.quotes_skipped}"
                                                       if r.quotes_skipped else ""))
    for p in r.problems:
        typer.echo(f"  PROBLEM {p}", err=True)
    if not r.ok:
        raise typer.Exit(1)
    typer.echo("ok")


@kn_app.command("docs")
def knowledge_docs() -> None:
    """The documents in the knowledge store (after ingest)."""
    df = KnowledgeStore().documents()
    typer.echo(df[["doc_id", "kind", "pages", "tier", "published", "sha256"]]
               .assign(sha256=lambda d: d["sha256"].str.slice(0, 12)).to_string(index=False))


if __name__ == "__main__":
    app()
