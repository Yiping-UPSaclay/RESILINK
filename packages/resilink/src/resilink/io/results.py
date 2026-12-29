"""Results store: one immutable directory per content-addressed run id (atomic publish)."""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pandas as pd

from resilink.domain.vocab import Tier
from resilink.io import geoparquet as gpq
from resilink.io.atomic import rename_dir
from resilink.io.hashing import canonical_json, sha256_file
from resilink.io.paths import data_root


def run_tier(manifest: dict[str, Any]) -> Tier:
    """The clearance the results of a run need: what its experiment says (``outputs.tier``), but public on the synthetic
    territory unless it is restricted. A restricted run is not even named below that clearance. Asset-level tables of a
    real territory need more (ADR-0005)."""
    tier = Tier.parse(manifest.get("tier") or Tier.RESTRICTED)
    synthetic = str(manifest.get("release_id", "")).startswith("synthetic-")
    return Tier.PUBLIC if synthetic and tier < Tier.RESTRICTED else tier


class RunWriter:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.tables: dict[str, dict[str, Any]] = {}

    def table(self, name: str, df: pd.DataFrame) -> None:
        rel = f"{name}.parquet"
        gpq.write_table(df, self.tmp / rel)
        self.tables[name] = {"path": rel, "rows": len(df), "sha256": sha256_file(self.tmp / rel)}

    def json(self, name: str, obj: Any) -> None:
        (self.tmp / f"{name}.json").write_text(canonical_json(obj), encoding="utf-8")


class ResultsStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or data_root()) / "results"
        self.root.mkdir(parents=True, exist_ok=True)

    def run_dir(self, run_id: str) -> Path:
        return self.root / run_id

    def exists(self, run_id: str) -> bool:
        return (self.run_dir(run_id) / "manifest.json").exists()

    @contextmanager
    def writer(self, run_id: str) -> Iterator[RunWriter]:
        final = self.run_dir(run_id)
        tmp = Path(tempfile.mkdtemp(prefix=f".{run_id}-", dir=self.root))
        w = RunWriter(tmp)
        try:
            yield w
            if final.exists():
                shutil.rmtree(final)
            rename_dir(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise

    def manifest(self, run_id: str) -> dict[str, Any]:
        return json.loads((self.run_dir(run_id) / "manifest.json").read_text(encoding="utf-8"))

    def plan(self, run_id: str) -> dict[str, Any] | None:
        """The plan a run was given (None: nothing was done). It names assets: restricted on a real territory."""
        f = self.run_dir(run_id) / "plan.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None

    def read(self, run_id: str, table: str) -> pd.DataFrame:
        return gpq.read_table(self.run_dir(run_id) / f"{table}.parquet")

    def has_table(self, run_id: str, table: str) -> bool:
        return (self.run_dir(run_id) / f"{table}.parquet").exists()

    def list_runs(self) -> list[dict[str, Any]]:
        out = []
        for m in sorted(self.root.glob("run-*/manifest.json")):
            data = json.loads(m.read_text(encoding="utf-8"))
            out.append({"run_id": data["run_id"], "experiment": data["config"]["experiment"],
                        "release": data["config"]["release"], "created": data.get("finished_at"),
                        "tier": run_tier(data).label, "plan": bool(data.get("plan"))})
        return out

    def visible_runs(self, clearance: Tier) -> list[dict[str, Any]]:
        """The runs that may be named at this clearance: all but the restricted ones."""
        return [r for r in self.list_runs() if clearance >= Tier.RESTRICTED or r["tier"] != Tier.RESTRICTED.label]
