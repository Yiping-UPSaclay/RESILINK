"""Where the links between systems come from: a choice, not a built-in (ADR-0012).

A dependency source is a named model of the ``dependency`` slot with its parameters, or the links a run used. The
workspace, the ops and the agents name one; experiments name the same model and files under ``components.dependency``,
so what is shown is what a run would use. Sources are found, never registered in code:

* files in ``configs/dependencies/`` (curated, in git) and ``data/imports/dependencies/`` (this computer only): a rules
  file, a file of links, or a definition ``{title, model, params, ...}`` for any installed model;
* every installed model of the slot that works without parameters, for example one from a thesis package;
* every stored run of the release.

A local file nobody gave a tier is ``restricted``: it may be an operator's (invariant I4).
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from resilink.dependencies.links import load_links
from resilink.dependencies.model import load_rules
from resilink.domain.config import ComponentSpec, ExperimentConfig
from resilink.domain.vocab import Tier
from resilink.engine.compose import resolve_component
from resilink.engine.setup import EngineSetup
from resilink.io.hashing import stable_hash
from resilink.io.paths import data_root, repo_root, resolve
from resilink.io.release import Release
from resilink.io.results import ResultsStore
from resilink.network.compiled import CompiledNetwork
from resilink.plugin_api import file_refs
from resilink.registry import get_registry

CURATED_DIR = "configs/dependencies"
LOCAL_DIR = "imports/dependencies"  # under the data folder
SLOT = "dependency"
APPROVED_RULES = "knowledge/dependency_rules.yaml"
RUN = "run:"
MODEL = "model:"
SUFFIXES = (".yaml", ".yml", ".csv", ".parquet")
COLUMNS = ["dependent_rid", "supporter_rid", "distance_m", "p", "group_mode", "rule_id", "mechanism", "dep_type", "model"]
Kind = Literal["rules", "links", "links and rules", "model", "run"]


class SourceDefinition(BaseModel):
    """A definition file: any installed model of the slot, with its parameters."""

    model_config = ConfigDict(extra="forbid")
    title: str
    description: str = ""
    tier: Literal["public", "internal", "restricted"] | None = None
    releases: list[str] = Field(default_factory=list)
    default: bool = False
    model: str
    version: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class DependencySource:
    id: str
    title: str
    kind: Kind
    tier: str
    description: str = ""
    releases: tuple[str, ...] = ()  # patterns; empty: any release
    default: bool = False
    component: ComponentSpec | None = None  # None for a run
    run_id: str | None = None
    file: str | None = None
    problem: str | None = None  # why it cannot be used

    @property
    def model(self) -> str:
        return self.component.model if self.component else ""

    def covers(self, release_id: str) -> bool:
        return not self.releases or any(fnmatchcase(release_id, g) for g in self.releases)


def _named(path: Path) -> str:
    """A path as experiments write it: relative to the repository when it is inside."""
    return path.relative_to(repo_root()).as_posix() if path.is_relative_to(repo_root()) else str(path)


@lru_cache(maxsize=256)
def _read(path: str, mtime: float, tier: str) -> DependencySource:
    p, name = Path(path), _named(Path(path))
    base = DependencySource(id=p.stem, title=p.stem.replace("_", " "), kind="links", tier=tier, file=name)
    try:
        if p.suffix.lower() in (".csv", ".parquet"):
            load_links(p)
            return replace(base, component=ComponentSpec(model="known_links", params={"links": name}))
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if "rules" in raw or "links" in raw:
            f = load_rules(p) if "rules" in raw else load_links(p)
            kind: Kind = "rules" if "rules" in raw else "links"
            spec = ComponentSpec(model="proximity_softmax", params={"rules": name}) if kind == "rules" else \
                ComponentSpec(model="known_links", params={"links": name})
            return replace(base, title=f.title or base.title, description=f.description, kind=kind,
                           tier=f.tier or tier, releases=tuple(f.releases), component=spec)
        d = SourceDefinition.model_validate(raw)
        d.params = {k: _named(p.parent / v) if isinstance(v, str) and not resolve(v).exists() and (p.parent / v).is_file()
                    else v for k, v in d.params.items()}  # a file beside the definition may be named by its name alone
        kind = {"proximity_softmax": "rules", "known_links": "links and rules" if d.params.get("rules") else "links"}.get(
            d.model, "model")
        return replace(base, title=d.title, description=d.description, kind=kind, tier=d.tier or tier,
                       releases=tuple(d.releases), default=d.default,
                       component=ComponentSpec(model=d.model, version=d.version, params=d.params))
    except (ValueError, TypeError, yaml.YAMLError) as exc:
        detail = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
        return replace(base, problem=f"{name}: {detail.splitlines()[0]}")


def _own(s: DependencySource) -> Path:
    return resolve(str(s.file)).resolve()


def _reads(s: DependencySource) -> set[Path]:
    """The files a source is made of: its own and those its parameters name."""
    named = [v for v in (s.component.params.values() if s.component else ()) if isinstance(v, str)]
    return {_own(s), *(resolve(f).resolve() for f in named if resolve(f).is_file())}


def _curated(path: Path, root: Path | None) -> bool:
    """In the repository, and not among the lab's data (which git ignores)."""
    return path.is_relative_to(repo_root().resolve()) and not path.is_relative_to((root or data_root()).resolve())


def _files(root: Path | None) -> list[DependencySource]:
    """Curated files first; a local file cannot take the name of a curated one. The data files a definition reads are
    part of it, not sources of their own, and a source is never less sensitive than a tier written in one of them."""
    sources: list[DependencySource] = []
    for folder, tier in ((resolve(CURATED_DIR), "public"), ((root or data_root()) / LOCAL_DIR, "restricted")):
        files = [p for p in sorted(folder.glob("*")) if p.suffix.lower() in SUFFIXES] if folder.is_dir() else []
        sources += [_read(str(p.resolve()), p.stat().st_mtime, tier) for p in files]
    parts = {f for s in sources for f in _reads(s) if f != _own(s)}
    found: dict[str, DependencySource] = {}
    for s in sources:
        if _own(s) in parts:
            continue
        if s.component is not None:
            tiers = [Tier.parse(s.tier), *(_declared(f, root) for f in _reads(s) if f != _own(s))]
            s = replace(s, tier=max(tiers).label)
            try:
                resolve_component(SLOT, s.component)
            except (ValueError, LookupError) as exc:
                s = replace(s, component=None, problem=str(exc).splitlines()[0])
        if s.id in found:
            s = replace(s, id=f"{s.id}.local", component=None, problem=f"{s.file}: rename it, {found[s.id].file} has this name")
        found[s.id] = s
    return list(found.values())


def _declared(path: Path, root: Path | None) -> Tier:
    """The tier written in a rules or links file; public when it gives none (its definition then says)."""
    s = _read(str(path), path.stat().st_mtime, "public")
    return Tier.parse(s.tier) if s.problem is None else Tier.PUBLIC


def _models() -> list[DependencySource]:
    out = []
    for mid, reg in sorted(get_registry().models.items()):
        if reg.obj.card.slot != SLOT:
            continue
        try:
            reg.obj.params.model_validate({})
        except ValidationError:
            continue  # it needs parameters: a definition file gives them
        out.append(DependencySource(id=MODEL + mid, title=mid.replace("_", " ").capitalize(), kind="model", tier="public",
                                    description=reg.obj.card.summary, component=ComponentSpec(model=mid)))
    return out


def _run(manifest: dict[str, Any]) -> DependencySource:
    when = str(manifest.get("finished_at") or "")[:10]
    return DependencySource(id=RUN + manifest["run_id"], title=f"As in run {manifest['config']['experiment']}, {when}",
                            kind="run", tier=str(manifest.get("tier", "restricted")), run_id=manifest["run_id"],
                            releases=(manifest["release_id"],), description=f"The links of {manifest['run_id']}.")


def list_sources(root: Path | None = None, release_id: str | None = None, runs: bool = True) -> list[DependencySource]:
    """Every source (for one release, those made for it), the default one first."""
    files = sorted(_files(root), key=lambda s: not s.default)
    named = {source_key(s) for s in files if s.component}  # a model that a file names, with the same parameters, is that file
    out = [*files, *(m for m in _models() if source_key(m) not in named)]
    if runs:
        store = ResultsStore(root)
        listed = sorted(store.list_runs(), key=lambda r: str(r["created"]), reverse=True)
        out += [_run(store.manifest(r["run_id"])) for r in listed
                if release_id in (None, r["release"]) and store.has_table(r["run_id"], "dependencies")]
    return [s for s in out if release_id is None or s.covers(release_id)]


def get_source(source_id: str | None, root: Path | None = None) -> DependencySource:
    """A source by id; without one, the default."""
    if source_id and source_id.startswith(RUN):
        store, run_id = ResultsStore(root), source_id.removeprefix(RUN)
        if "/" in run_id or "\\" in run_id or not store.exists(run_id) or not store.has_table(run_id, "dependencies"):
            raise ValueError(f"no run {run_id!r} with links")
        return _run(store.manifest(run_id))
    known = [*_files(root), *_models()]
    hit = [s for s in known if (s.id == source_id if source_id else s.default)]
    if not hit:
        raise ValueError(f"no dependency source {source_id!r}; there are {', '.join(s.id for s in known)}" if source_id
                         else f"no default dependency source in {CURATED_DIR}")
    return hit[0]


def source_key(source: DependencySource) -> str:
    """Changes whenever the links could: with the model's code, its parameters or the files it reads."""
    if source.run_id:
        return source.id
    if source.component is None:
        raise ValueError(source.problem or f"{source.id} cannot be used")
    return stable_hash(resolve_component(SLOT, source.component).identity())


def source_table(source: DependencySource, release: Release, net: CompiledNetwork, root: Path | None = None) -> pd.DataFrame:
    """The candidate links of a source on a release, as a run would store them."""
    if not source.covers(release.release_id):
        raise ValueError(f"{source.title} is for {', '.join(source.releases)}, not {release.release_id}")
    if source.run_id:
        return ResultsStore(root).read(source.run_id, "dependencies")
    if source.component is None:
        raise ValueError(source.problem or f"{source.id} cannot be used")
    resolved = resolve_component(SLOT, source.component)
    setup = EngineSetup(release=release, net=net, systems=get_registry().system_catalog().systems)
    table = resolved.plugin.factory(resolved.params, setup).table()
    return pd.DataFrame(columns=COLUMNS) if table is None else table


def rules_file(source: DependencySource) -> str | None:
    """The rules file a source reads, if any."""
    if source.component is None:
        return None
    return file_refs(resolve_component(SLOT, source.component).params).get("rules")


def links_tier(cfg: ExperimentConfig, root: Path | None = None) -> Tier:
    """The least tier of a run's results, from the links or rules it reads: the tier of the sources made of those files,
    and ``restricted`` for a file outside the repository that no source describes."""
    needed = Tier.PUBLIC
    named = [resolve(v).resolve() for v in cfg.components.dependency.params.values() if isinstance(v, str)]
    for path in (p for p in named if p.is_file()):
        given = [Tier.parse(s.tier) for s in _files(root) if path in _reads(s)]
        needed = max([needed, *(given or [_declared(path, root) if _curated(path, root) else Tier.RESTRICTED])])
    return needed


def import_source(path: Path, release: Release, net: CompiledNetwork, *, title: str, tier: str = "restricted",
                  description: str = "", with_rules: bool = True, name: str | None = None,
                  root: Path | None = None, replace_existing: bool = False) -> tuple[DependencySource, pd.DataFrame]:
    """Check a rules file or a file of links on a release, then keep it on this computer as a dependency source.

    Nothing is kept if it fails. ``with_rules``: the approved rules cover the assets a file of links says nothing of."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.suffix.lower() in (".yaml", ".yml") else {}
    if not isinstance(raw, dict) or "model" in raw:
        raise ValueError(f"{path.name}: give a rules file or a file of links (a definition is written for you)")
    is_rules = "rules" in raw
    if is_rules:
        load_rules(path)
    else:
        load_links(path)
    sid = name or re.sub(r"[^a-z0-9]+", "_", path.stem.lower()).strip("_")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", sid):
        raise ValueError(f"{sid!r} cannot name a source: use small letters, digits, - and _")
    if sid in {s.id for s in _files(None) if s.file and s.file.startswith(CURATED_DIR)}:
        raise ValueError(f"{CURATED_DIR} already has a source called {sid!r}: give another name")
    folder = (root or data_root()) / LOCAL_DIR
    data_file, definition = folder / f"{sid}.data{path.suffix.lower()}", folder / f"{sid}.yaml"
    if definition.exists() and not replace_existing:
        raise ValueError(f"there is already an imported source called {sid!r}: give another name, or replace it")

    def spec(file: Path) -> ComponentSpec:
        if is_rules:
            return ComponentSpec(model="proximity_softmax", params={"rules": _named(file)})
        rules = {"rules": APPROVED_RULES} if with_rules else {}
        return ComponentSpec(model="known_links", params={"links": _named(file), **rules})

    kind: Kind = "rules" if is_rules else "links and rules" if with_rules else "links"
    draft = DependencySource(id=sid, title=title, kind=kind, tier=tier, description=description, file=_named(path),
                             component=spec(path.resolve()))
    table = source_table(draft, release, net, root)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, data_file)
    params = {k: data_file.name if v == _named(path.resolve()) else v for k, v in spec(path.resolve()).params.items()}
    body = {"title": title, "description": description, "tier": tier, "model": draft.model, "params": params}
    definition.write_text(yaml.safe_dump(body, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    return get_source(sid, root), table
