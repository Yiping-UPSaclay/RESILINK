"""Proving ground (blueprint §6.16, roadmap P1e): model outputs on a real territory scored against an observed event.

v1 scores a flood campaign's per-site outage probabilities (run table ``node_stats``, the probability that an asset
is down at some time in the episode) against the mobile sites ARCEP recorded as unavailable around the event:

* **truth** - a site of the core is *down* when it has an unplanned outage on a day of the window and was not
  already down on the eve; the week before gives the background rate of new outages, so the excess over it is the
  event's own toll;
* **scores** per scenario, for all sites and for those inside and outside the mapped flood zones (any footprint of
  the run): AUC (does the model rank the sites that went down higher?), Brier score and its skill against the
  observed base rate, and the predicted number of sites down against the observed one and its excess; and, per
  commune with at least 5 sites, the rank correlation between predicted and observed shares of sites down (is
  the geography right, whatever the commune's size?).

Only aggregates are written (``data/benchmarks/<benchmark>/<run_id>.json``); comparisons per site are asset-level
vulnerability, restricted on real territories, and are recomputed on demand, never stored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict
from scipy.stats import rankdata, spearmanr

from resilink.domain.vocab import Tier
from resilink.etl.staging import staging_dir
from resilink.io import geoparquet as gpq
from resilink.io.hashing import canonical_json
from resilink.io.paths import data_root, load_yaml, repo_root
from resilink.io.release import load_release
from resilink.io.results import ResultsStore, run_tier

MIN_SITES_PER_COMMUNE = 5  # communes with fewer sites are left out of the commune correlation

__all__ = ["Benchmark", "BenchmarkScore", "list_scores", "load_benchmark", "score_benchmark"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Event(_Strict):
    name: str
    start: date
    end: date
    decrees: list[str] = []


class RunChoice(_Strict):
    experiment_prefix: str


class Truth(_Strict):
    table: str
    node_class: str
    reason: str = "INT"
    baseline: tuple[date, date]
    window: tuple[date, date]


class Benchmark(_Strict):
    id: str
    event: Event
    territory: str
    release: str
    run: RunChoice
    truth: Truth
    scores: list[str]


@dataclass(frozen=True)
class BenchmarkScore:
    benchmark: str
    release_id: str
    run_id: str
    computed_at: str
    truth: dict[str, Any]
    scenarios: dict[str, dict[str, Any]]
    path: Path
    tier: str = "internal"


def load_benchmark(benchmark_id: str) -> Benchmark:
    return Benchmark.model_validate(load_yaml(repo_root() / "benchmarks" / benchmark_id / "benchmark.yaml"))


def _days(a: date, b: date) -> list[date]:
    return [a + timedelta(days=i) for i in range((b - a).days + 1)]


def observed_down(obs: pd.DataFrame, truth: Truth, population: set[str]) -> tuple[pd.Series, dict[str, Any]]:
    """Per site of the population: 1 if newly down in the window. Also the background expected over the window."""
    obs = obs[(obs["reason"] == truth.reason) & obs["rid"].isin(population)]
    by_day = {d: set(g["rid"]) for d, g in obs.groupby(obs["day"].dt.date)}
    eve = truth.window[0] - timedelta(days=1)
    window = set().union(*(by_day.get(d, set()) for d in _days(*truth.window)))
    down = window - by_day.get(eve, set())
    base_days = _days(*truth.baseline)
    new = [len(by_day.get(d, set()) - by_day.get(d - timedelta(days=1), set())) for d in base_days[1:]]
    rate = float(np.mean(new)) if new else 0.0
    background = rate * len(_days(*truth.window))
    y = pd.Series(0, index=sorted(population), dtype=int)
    y.loc[sorted(down)] = 1
    info = {"population": len(population), "observed": int(y.sum()), "already_down_on_eve": len(by_day.get(eve, set())),
            "background_new_per_day": round(rate, 2), "expected_background": round(background, 1),
            "excess_over_background": round(float(y.sum()) - background, 1)}
    return y, info


def _metrics(p: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    n, pos = len(y), int(y.sum())
    out: dict[str, Any] = {"sites": n, "observed": pos, "predicted": round(float(p.sum()), 1)}
    if n == 0:
        return out
    brier = float(np.mean((p - y) ** 2))
    base = pos / n
    ref = base * (1 - base)
    out.update({"brier": round(brier, 5), "brier_skill": round(1 - brier / ref, 4) if ref > 0 else None})
    if 0 < pos < n:
        ranks = rankdata(p)  # average ranks for ties (most sites have p = 0)
        out["auc"] = round(float((ranks[y == 1].sum() - pos * (pos + 1) / 2) / (pos * (n - pos))), 4)
    else:
        out["auc"] = None
    return out


def score_benchmark(benchmark: str | Benchmark, *, run_id: str | None = None,
                    root: Path | None = None) -> BenchmarkScore:
    """Score the benchmark's run (default: the latest finished campaign of its prefix) and write the aggregates."""
    root = root or data_root()
    bm = load_benchmark(benchmark) if isinstance(benchmark, str) else benchmark
    store = ResultsStore(root)
    if run_id is None:
        runs = [r for r in store.list_runs()
                if r["release"] == bm.release and r["experiment"].startswith(bm.run.experiment_prefix)]
        if not runs:
            raise FileNotFoundError(f"no {bm.run.experiment_prefix}* run on {bm.release}: run the campaign first")
        run_id = sorted(runs, key=lambda r: r["created"] or "")[-1]["run_id"]
    manifest = store.manifest(run_id)
    if manifest["release_id"] != bm.release:
        raise ValueError(f"run {run_id} is on {manifest['release_id']}, the benchmark on {bm.release}")
    nodes = load_release(bm.release, root).read("nodes")
    population = set(nodes.loc[(nodes["class"] == bm.truth.node_class) & nodes["in_core"], "rid"])
    obs = gpq.read_canonical(staging_dir(bm.territory, root) / f"{bm.truth.table}.parquet")
    y, truth = observed_down(obs, bm.truth, population)
    first_commune = obs.drop_duplicates("rid").set_index("rid")["code_insee"]
    decrees = gpq.read_table(staging_dir(bm.territory, root) / "stg_catnat_decrees.parquet")
    hit = set(decrees.loc[decrees["catnat_id"].isin(bm.event.decrees), "code_insee"])
    down = y[y == 1].index
    truth["observed_in_decree_communes"] = int(first_commune.reindex(down).isin(hit).sum())
    truth["decree_communes"] = len(hit)

    release = load_release(bm.release, root)
    sites = nodes[nodes["rid"].isin(population)][["rid", "geometry"]]
    communes = release.read("admin_areas")
    communes = communes[(communes["level"] == "commune") & communes["in_core"]][["code", "geometry"]]
    commune_of = gpd.sjoin(sites, communes, how="left", predicate="within").drop_duplicates("rid") \
        .set_index("rid")["code"].reindex(y.index)
    stats = store.read(run_id, "node_stats")
    exposure = store.read(run_id, "exposure")
    flooded = set(exposure.loc[(exposure["asset_kind"] == "node") & (exposure["im_value"] > 0), "asset_rid"])
    inside = y.index.isin(sorted(flooded))
    scenarios: dict[str, dict[str, Any]] = {}
    for sid, g in stats.groupby("scenario_id", sort=True):
        p = g.set_index("rid")["p_down"].reindex(y.index).fillna(0.0).to_numpy(dtype=float)
        yy = y.to_numpy()
        per = pd.DataFrame({"commune": commune_of.to_numpy(), "p": p, "y": yy}).groupby("commune")[["p", "y"]]
        per = per.mean()[per.size() >= MIN_SITES_PER_COMMUNE]  # shares, so that commune size does not drive it
        rho = spearmanr(per["p"], per["y"]).statistic if len(per) > 2 and per["p"].std() > 0 else float("nan")
        scenarios[sid] = {"all": {**_metrics(p, yy), "commune_spearman": None if np.isnan(rho) else round(float(rho), 4)},
                          "in_mapped_flood_zone": _metrics(p[inside], yy[inside]),
                          "outside": _metrics(p[~inside], yy[~inside])}
    excess = truth["excess_over_background"]
    if scenarios:
        truth["closest_count_scenario"] = min(scenarios, key=lambda s: abs(scenarios[s]["all"]["predicted"] - excess))
        ranked = [s for s in scenarios if (scenarios[s]["all"].get("auc") or 0) > 0.5]  # better than chance only
        truth["best_auc_scenario"] = max(ranked, key=lambda s: scenarios[s]["all"]["auc"]) if ranked else None
    computed = datetime.now(UTC).isoformat(timespec="seconds")
    tier = max(Tier.INTERNAL, run_tier(manifest)).label
    out = root / "benchmarks" / bm.id / f"{run_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    record = {"benchmark": bm.id, "event": bm.event.model_dump(mode="json"), "release_id": bm.release, "run_id": run_id,
              "computed_at": computed, "tier": tier, "truth": truth, "scenarios": scenarios}
    out.write_text(canonical_json(record), encoding="utf-8")
    return BenchmarkScore(benchmark=bm.id, release_id=bm.release, run_id=run_id, computed_at=computed, truth=truth,
                          scenarios=scenarios, path=out, tier=tier)


def list_scores(root: Path | None = None) -> list[BenchmarkScore]:
    """Every score written so far (aggregates only), oldest first."""
    base = (root or data_root()) / "benchmarks"
    out = []
    for p in sorted(base.glob("*/*.json")):
        r = json.loads(p.read_text(encoding="utf-8"))
        out.append(BenchmarkScore(benchmark=r["benchmark"], release_id=r["release_id"], run_id=r["run_id"],
                                  computed_at=r["computed_at"], truth=r["truth"], scenarios=r["scenarios"], path=p,
                                  tier=r.get("tier", "internal")))
    return sorted(out, key=lambda s: s.computed_at)
