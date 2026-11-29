"""Vector tiles of a release (blueprint §7, roadmap P1c): FlatGeobuf (WGS84) -> tippecanoe -> PMTiles.

Tilesets are declared in ``configs/layers.yaml`` (``tilesets:``): which table or which node and edge classes they
show, their zoom range, tier and attribution. ``build_tiles`` writes ``data/tiles/<release>__<name>.pmtiles`` (a
split tileset, such as floods per scenario, gives ``<name>_<value>``) and a manifest ``<release>__tiles.json`` that
the UI reads to know what exists and at which tier. Martin (``docker/compose.yaml``, profile ``tiles``) serves every
file under ``data/tiles`` on 127.0.0.1 only.

tippecanoe runs in its pinned container (``docker compose run``), so nothing is installed on the host. Logical links
(backhaul) are never tiled: they are not physical.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from resilink.io.hashing import canonical_json
from resilink.io.paths import data_root, load_yaml, repo_root
from resilink.io.release import load_release

NODE_COLUMNS = ["rid", "k", "layer", "class", "name"]
EDGE_COLUMNS = ["rid", "k", "layer", "class"]
DOCKER_WINDOWS = Path("C:/Program Files/Docker/Docker/resources/bin/docker.exe")
Runner = Callable[[list[str], Path], None]  # (tippecanoe arguments, data root) -> None


@dataclass(frozen=True)
class Tileset:
    name: str  # source name served by Martin: <release>__<name>
    file: str
    tier: str
    zooms: tuple[int, int]
    features: int
    attribution: str


def tiles_dir(root: Path | None = None) -> Path:
    return (root or data_root()) / "tiles"


def manifest_path(release_id: str, root: Path | None = None) -> Path:
    return tiles_dir(root) / f"{release_id}__tiles.json"


def load_manifest(release_id: str, root: Path | None = None) -> dict[str, Any] | None:
    p = manifest_path(release_id, root)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _slug(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value))


def _polygonal(frame: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Polygon tables as MultiPolygons only: tippecanoe reads one FlatGeobuf geometry type, and repaired polygons
    can be geometry collections (50 TRI footprints of Bouches-du-Rhône hold a stray line)."""
    geoms = frame.geometry.to_numpy()
    parts, owner = shapely.get_parts(geoms, return_index=True)
    parts2, owner2 = shapely.get_parts(parts, return_index=True)  # members of collections may be multi
    owner = owner[owner2]
    keep = shapely.get_type_id(parts2) == 3
    rows = np.unique(owner[keep])
    multi = shapely.multipolygons(parts2[keep], indices=np.searchsorted(rows, owner[keep]))
    return gpd.GeoDataFrame(frame.iloc[rows].drop(columns="geometry").reset_index(drop=True), geometry=multi,
                            crs=frame.crs)


def _frames(release: Any, spec: dict[str, Any]) -> list[tuple[str, gpd.GeoDataFrame]]:
    """(suffix, WGS84 frame) for one tileset spec; several when the spec is split."""
    if "select" in spec:
        parts = []
        for table, classes in spec["select"].items():
            df = release.read(table)
            cols = NODE_COLUMNS if table == "nodes" else EDGE_COLUMNS
            parts.append(df[df["class"].isin(classes)][[c for c in cols if c in df] + ["geometry"]])
        frame = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), geometry="geometry", crs=parts[0].crs)
        out = [("", frame)]
    else:
        if not release.has(spec["table"]):
            return []  # e.g. an older release without hazard maps
        frame = release.read(spec["table"])
        if "hazard" in spec:  # footprints of one hazard's scenarios: a release holds several hazards
            scen = release.read("hazard_scenarios")
            frame = frame[frame["scenario_id"].isin(scen.loc[scen["hazard"] == spec["hazard"], "scenario_id"])]
            if not len(frame):
                return []
        frame = frame[[*spec.get("columns", []), "geometry"]]
        if set(frame.geometry.geom_type) <= {"Polygon", "MultiPolygon", "GeometryCollection"}:
            frame = _polygonal(frame)
        split = spec.get("split_by")
        out = [("", frame)] if not split else [(f"_{_slug(v)}", g) for v, g in frame.groupby(split, sort=True)]
    return [(suffix, f.to_crs(4326).reset_index(drop=True)) for suffix, f in out]


def docker_runner(args: list[str], root: Path) -> None:
    """Run tippecanoe in its container, with the data directory mounted at /data."""
    docker = shutil.which("docker") or (str(DOCKER_WINDOWS) if DOCKER_WINDOWS.exists() else None)
    if docker is None:
        raise RuntimeError("docker not found: install Docker Desktop (decision D-DOCKER) or put docker on PATH")
    env = {**os.environ, "RESILINK_DATA": str(root.resolve()),
           "PATH": os.pathsep.join([str(Path(docker).parent), os.environ.get("PATH", "")])}
    cmd = [docker, "compose", "-f", str(repo_root() / "docker" / "compose.yaml"), "--profile", "tools", "run", "--rm",
           "tippecanoe", *args]
    done = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"tippecanoe failed ({done.returncode}): {(done.stderr or done.stdout).strip()[-2000:]}")


def build_tiles(release_id: str, *, root: Path | None = None, only: Sequence[str] = (),
                runner: Runner = docker_runner) -> list[Tileset]:
    """Build the tilesets of a release (all, or those named in ``only``) and write the tiles manifest."""
    root = root or data_root()
    release = load_release(release_id, root)
    specs = load_yaml("configs/layers.yaml")["tilesets"]
    unknown = sorted(set(only) - set(specs))
    if unknown:
        raise ValueError(f"unknown tilesets {unknown}; declared: {sorted(specs)}")
    out_dir = tiles_dir(root)
    src = out_dir / ".src"
    src.mkdir(parents=True, exist_ok=True)
    previous = load_manifest(release_id, root) or {}
    keep_previous = bool(only) and previous.get("release_content_hash") == release.manifest.content_hash()
    built: dict[str, dict[str, Any]] = dict(previous.get("tilesets", {})) if keep_previous else {}
    for name, spec in specs.items():
        if only and name not in only:
            continue
        lo, hi = spec["zooms"]
        for suffix, frame in _frames(release, spec):
            tname = f"{name}{suffix}"
            stem = f"{release_id}__{tname}"
            fgb = src / f"{stem}.fgb"
            frame.to_file(fgb, driver="FlatGeobuf", engine="pyogrio")
            runner(["-o", f"/data/tiles/{stem}.pmtiles", "--force", "--quiet", "-l", tname, "-n", tname,
                    "-A", spec.get("attribution", ""), "-Z", str(lo), "-z", str(hi), "--drop-densest-as-needed",
                    f"/data/tiles/.src/{fgb.name}"], root)
            built[tname] = asdict(Tileset(name=tname, file=f"{stem}.pmtiles", tier=spec["tier"], zooms=(lo, hi),
                                          features=len(frame), attribution=spec.get("attribution", "")))
            fgb.unlink()
            _write_manifest(release_id, release.manifest.content_hash(), built, root)  # a later failure keeps these
    return [Tileset(**{**v, "zooms": tuple(v["zooms"])}) for v in dict(sorted(built.items())).values()]


def _write_manifest(release_id: str, content_hash: str, built: dict[str, dict[str, Any]], root: Path) -> None:
    manifest = {"release_id": release_id, "release_content_hash": content_hash,
                "built_at": datetime.now(UTC).isoformat(timespec="seconds"), "tilesets": dict(sorted(built.items()))}
    manifest_path(release_id, root).write_text(canonical_json(manifest), encoding="utf-8")
