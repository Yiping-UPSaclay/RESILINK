"""What a run says about places (ADR-0013): one scenario, or an average year, by commune or by 200 m cell.

A run stores, for every scenario, system and populated cell, the chance of a disruption and the mean outage hours.
Everything here is a weighted sum of those: over the people of a commune, or over the scenarios of a year with the
weights of the run's own expected annual loss (A-RISK-01..03). A yearly view that does not add up to the stored
expected annual loss is refused, never shown.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from resilink.experiments.runner import get_release
from resilink.hazards.naming import scenario_title
from resilink.io.results import ResultsStore
from resilink.risk.metrics import eal_from_events, eal_from_return_periods

YEAR = "annual"  # the scenario id the stored metrics give the expected annual loss
ALL = "all"  # all systems together
_CLEAR = 2.0  # standard errors: a smaller difference between two runs may be chance
Level = Literal["commune", "cell"]
LEVELS: tuple[Level, ...] = ("commune", "cell")
_OUTLINE_M = 40.0  # commune outlines are drawn to this accuracy
_MINUTE = 1 / 60
_VALUES = ("p_disruption", "mean_outage_h", "people_hours", "avoided_h", "avoided_people_hours")
_AGREES = 1e-6  # relative gap allowed between places and stored totals (metrics are stored with six decimals)


@dataclass(frozen=True)
class Measure:
    id: str
    label: str
    unit: str
    breaks: tuple[float, ...]  # map classes: fixed, so that two scenarios or two runs compare by colour


def measures(threshold_h: float, yearly: bool) -> list[Measure]:
    """What can be shown for a place. ``threshold_h`` is the outage length the run counts as a disruption."""
    if yearly:
        return [Measure("mean_outage_h", "Hours without service", "hours per person, in an average year",
                        (_MINUTE, 10 * _MINUTE, 1.0, 3.0, 6.0)),
                Measure("people_hours", "People-hours lost", "people-hours, in an average year",
                        (1.0, 10.0, 100.0, 1_000.0, 10_000.0))]
    return [Measure("p_disruption", "Chance of disruption", f"chance of more than {threshold_h:g} h without service",
                    (0.01, 0.05, 0.2, 0.5, 0.8)),
            Measure("mean_outage_h", "Hours without service", "hours per person, on average", (10 * _MINUTE, 1.0, 6.0, 12.0, 24.0)),
            Measure("people_hours", "People-hours lost", "people-hours, on average",
                    (10.0, 100.0, 1_000.0, 10_000.0, 100_000.0))]


def avoided(yearly: bool) -> list[Measure]:
    """What a plan brings to a place: the outage of the same disasters without it, less that with it."""
    when = "in an average year" if yearly else "on average"
    hours = (_MINUTE, 10 * _MINUTE, 1.0, 3.0, 6.0) if yearly else (10 * _MINUTE, 1.0, 6.0, 12.0, 24.0)
    people = (1.0, 10.0, 100.0, 1_000.0, 10_000.0) if yearly else (10.0, 100.0, 1_000.0, 10_000.0, 100_000.0)
    return [Measure("avoided_h", "Hours of outage avoided", f"hours per person avoided, {when}", hours),
            Measure("avoided_people_hours", "People-hours avoided", f"people-hours avoided, {when}", people)]


def compared_with(manifest: dict[str, Any], data: Path | None = None) -> str | None:
    """The run of the same disasters without the plan, when this run has one and it is still on this computer."""
    against = (manifest.get("plan") or {}).get("against")
    return against if against and ResultsStore(data).exists(against) else None


def threshold_h(manifest: dict[str, Any]) -> float:
    from resilink.consequence.plugin import PeopleHoursParams

    models = manifest["config"].get("components", {}).get("consequence") or [{}]
    return PeopleHoursParams.model_validate(models[0].get("params") or {}).disruption_threshold_h


def _root(data: Path | None) -> str:
    return str(data) if data else ""


def _path(root: str) -> Path | None:
    return Path(root) if root else None


# ----------------------------------------------------------------------------------------- the same disasters, twice
@lru_cache(maxsize=64)
def _losses(root: str, run_id: str) -> pd.DataFrame:
    table = ResultsStore(Path(root) if root else None).read(run_id, "sample_losses")
    return table[["scenario_id", "o", "i", "sector", "loss_total"]]


def _worlds(root: str, run_id: str, system: str) -> pd.Series:
    t = _losses(root, run_id)
    t = t if system == ALL else t[t["sector"] == system]
    return t.groupby(["scenario_id", "o", "i"], sort=True)["loss_total"].sum()


def change(run_id: str, against: str, weights: dict[str, float], system: str, data: Path | None = None) -> dict[str, Any] | None:
    """How much less (or more) is lost than with another run of the same disasters, world by world. ``weights``: how much
    each scenario counts (one scenario, or the scenarios of an average year). None when the two runs did not simulate the
    same worlds. The range holds 90 % of the differences when the uncertain inputs vary; ``clear`` says whether the
    difference is more than chance would give."""
    root = str(data) if data else ""
    with_plan, without = _worlds(root, run_id, system), _worlds(root, against, system)
    if not with_plan.index.equals(without.index):
        return None
    diff = with_plan - without
    by_draw = 0.0
    variance = before = 0.0
    for sid, w in weights.items():
        d = diff.xs(sid, level="scenario_id")
        by_draw = by_draw + w * d.groupby(level="o").mean().to_numpy()
        variance += w**2 * float(d.var(ddof=1) if len(d) > 1 else 0.0) / len(d)
        before += w * float(without.xs(sid, level="scenario_id").mean())
    values = np.atleast_1d(by_draw)
    value = float(values.mean())
    p05, p95 = np.percentile(values, [5, 95])
    return {"value": value, "p05": float(p05), "p95": float(p95), "share": value / before if before > 0 else None,
            "clear": bool(abs(value) > _CLEAR * float(np.sqrt(variance)))}


# ------------------------------------------------------------------------------------------------- scenarios of a run
def _described(manifest: dict[str, Any], data: Path | None) -> pd.DataFrame:
    """The run's scenarios with what the release says of them, their rates as the run used them."""
    params = manifest["config"].get("components", {}).get("hazard", {}).get("params") or {}
    return scenario_table(manifest["release_id"], list(manifest["timings_by_scenario"]), params, data)


def scenario_table(release_id: str, ids: list[str], params: dict[str, Any], data: Path | None) -> pd.DataFrame:
    """Some scenarios of a release, by id; ``params`` are those of the hazard model that uses them."""
    table = get_release(release_id, data).read("hazard_scenarios")
    rows = pd.DataFrame(table).drop(columns="geometry", errors="ignore").set_index("scenario_id", drop=False).reindex(ids)
    rows["scenario_id"] = ids
    if "set_kind" not in rows.columns:
        rows["set_kind"] = "return_periods"
    events = rows["set_kind"].eq("event_catalogue")
    rows.loc[events, "annual_rate"] = rows.loc[events, "annual_rate"] * float(params.get("rate_scale", 1.0))
    return rows


def year_weights(described: pd.DataFrame) -> pd.Series | None:
    """How much each scenario's mean loss counts in the expected annual loss, which is linear in them. None when the
    release does not say how often a scenario happens."""
    out = pd.Series(0.0, index=described.index)
    for _, group in described.groupby(described["set_id"].fillna(""), sort=False):
        events = group["set_kind"].eq("event_catalogue").all()
        often = group["annual_rate" if events else "return_period_y"].astype(float)
        if often.isna().any():
            return None
        formula = eal_from_events if events else eal_from_return_periods
        for i, sid in enumerate(group.index):
            out[sid] = formula(often.to_numpy(), np.eye(len(group))[i])
    return out


def _adds_up(weights: pd.Series, metrics: pd.DataFrame) -> bool:
    loss = metrics[metrics["metric"] == "mean_loss"].pivot(index="scenario_id", columns="sector", values="value")
    stored = metrics[metrics["metric"] == "eal"].set_index("sector")["value"]
    if stored.empty or set(loss.index) != set(weights.index):
        return False
    year = loss.mul(weights, axis=0).sum()
    return bool(np.allclose(year[stored.index], stored, rtol=_AGREES, atol=1e-5))


def _bands(rows: pd.DataFrame) -> dict[str, dict[str, float]]:
    return {r.sector: {"value": r.value, "p05": r.p05, "p95": r.p95} for r in rows.itertuples(index=False)}


@lru_cache(maxsize=512)
def describe_run(run_id: str, root: str = "") -> dict[str, Any]:
    """The hazard of a run and how many scenarios and worlds it has: what tells two runs apart. (A run never changes.)"""
    manifest = ResultsStore(_path(root)).manifest(run_id)
    known: dict[str, Any] = {"hazards": [], "scenarios": len(manifest.get("timings_by_scenario", {})),
                             "worlds": manifest.get("cascade_simulations"), "maturity": manifest.get("maturity")}
    with contextlib.suppress(FileNotFoundError, KeyError):  # its release may no longer be on this computer
        known["hazards"] = sorted({str(h) for h in _described(manifest, _path(root))["hazard"].dropna()})
    return known


def run_scenarios(run_id: str, data: Path | None = None) -> dict[str, Any]:
    """The scenarios of a run with their names, how often they happen, and their mean loss with its band. Past events
    come costliest first; return periods in order."""
    store = ResultsStore(data)
    manifest, metrics = store.manifest(run_id), store.read(run_id, "metrics")
    rows = _described(manifest, data)
    loss = {sid: _bands(g) for sid, g in metrics[metrics["metric"] == "mean_loss"].groupby("scenario_id")}
    weights = year_weights(rows)
    year = weights is not None and _adds_up(weights, metrics)

    def value(r: dict[str, Any], key: str) -> Any:
        v = r.get(key)
        return None if v is None or v != v else v

    scenarios = [{"scenario_id": r["scenario_id"], "title": scenario_title(r), "hazard": value(r, "hazard"),
                  "event": r["set_kind"] == "event_catalogue", "return_period_y": value(r, "return_period_y"),
                  "annual_rate": value(r, "annual_rate"), "place": value(r, "commune"),
                  "start": value(r, "fire_start"), "area_ha": value(r, "area_ha"), "loss": loss.get(r["scenario_id"], {})}
                 for r in rows.to_dict("records")]

    def total(s: dict[str, Any]) -> float:
        return float(s["loss"].get("all", {}).get("value", 0.0))

    order = {r: i for i, r in enumerate(dict.fromkeys(rows["set_id"].fillna("")))}
    sets = dict(zip(rows["scenario_id"], rows["set_id"].fillna(""), strict=True))
    scenarios.sort(key=lambda s: (order[sets[s["scenario_id"]]],
                                  -total(s) if s["event"] else float(s["return_period_y"] or 0.0)))
    limit = threshold_h(manifest)
    against = compared_with(manifest, data)
    more = (avoided(False), avoided(True)) if against else ([], [])
    return {"run_id": run_id, "plan": manifest.get("plan"), "against": against,
            "avoided": _avoided_by_system(_root(data), run_id, against, year) if against else None,
            "release": manifest["release_id"], "experiment": manifest["config"]["experiment"],
            "maturity": manifest.get("maturity"), "finished_at": manifest.get("finished_at"),
            "worlds": manifest.get("cascade_simulations"), "systems": list(manifest["systems"]), "unit": "people-hours",
            "disruption_h": limit, "costliest": max(scenarios, key=total)["scenario_id"], "scenarios": scenarios,
            "year": _bands(metrics[metrics["metric"] == "eal"]) if year else None,
            "measures": {"scenario": [m.__dict__ for m in (*measures(limit, False), *more[0])],
                         "year": [m.__dict__ for m in (*measures(limit, True), *more[1])]}}


@lru_cache(maxsize=64)
def _avoided_by_system(root: str, run_id: str, against: str, yearly: bool) -> dict[str, dict[str, dict[str, float]]]:
    """What a plan avoids in every scenario (and an average year), by system and for all, with its range."""
    manifest = ResultsStore(_path(root)).manifest(run_id)
    asked: dict[str, dict[str, float]] = {sid: {sid: 1.0} for sid in manifest["timings_by_scenario"]}
    if yearly:
        weights = year_weights(_described(manifest, _path(root)))
        asked[YEAR] = {} if weights is None else {str(k): float(v) for k, v in weights.items()}
    found: dict[str, dict[str, dict[str, float]]] = {}
    for sid, weights_of in asked.items():
        changes = {s: change(run_id, against, weights_of, s, _path(root)) for s in (*manifest["systems"], ALL)}
        found[sid] = {s: {"value": 0.0 - c["value"], "p05": 0.0 - c["p95"], "p95": 0.0 - c["p05"]} for s, c in changes.items() if c}
    return found


# --------------------------------------------------------------------------------------------------- results by place
@lru_cache(maxsize=96)
def _cells(root: str, run_id: str, scenario_id: str, sector: str) -> pd.DataFrame:
    """The cells that lose service: code of the commune, people, chance of disruption, mean hours."""
    data = _path(root)
    store = ResultsStore(data)
    manifest = store.manifest(run_id)
    if sector not in manifest["systems"]:
        raise ValueError(f"no system {sector!r} in {run_id}; it has {manifest['systems']}")
    path = store.run_dir(run_id) / "cell_stats.parquet"
    columns = ["scenario_id", "cell_id", "p_disruption", "mean_outage_h"]
    touched = [("sector", "==", sector), ("mean_outage_h", ">", 0)]
    if scenario_id != YEAR:
        if scenario_id not in manifest["timings_by_scenario"]:
            raise ValueError(f"no scenario {scenario_id!r} in {run_id}")
        got = pd.read_parquet(path, columns=columns, filters=[("scenario_id", "==", scenario_id), *touched])
    else:
        weights = year_weights(_described(manifest, data))
        if weights is None or not _adds_up(weights, store.read(run_id, "metrics")):
            raise ValueError(f"{run_id} has no yearly view: its scenarios do not add up to its expected annual loss")
        got = pd.read_parquet(path, columns=columns, filters=touched)
        got["mean_outage_h"] *= got["scenario_id"].map(weights).astype(float)
        got = got.groupby("cell_id", as_index=False, observed=True)["mean_outage_h"].sum()
        got["p_disruption"] = np.nan  # chances of several scenarios do not add up to a chance
    people = _grid(root, manifest["release_id"])[["cell_id", "pop", "admin_commune"]]
    got = got.merge(people, on="cell_id", how="left", validate="one_to_one")
    return got.assign(people_hours=got["mean_outage_h"] * got["pop"]).drop(columns="scenario_id", errors="ignore")


def _spared(cells: pd.DataFrame, before: pd.DataFrame) -> pd.DataFrame:
    """The cells with a plan, those that it spares included, with what it avoids in each."""
    known = ["cell_id", "pop", "admin_commune"]
    both = cells.merge(before[[*known, "mean_outage_h", "p_disruption"]], on=known, how="outer", suffixes=("", "_before"),
                       validate="one_to_one")
    now = both["mean_outage_h"].fillna(0.0)
    p = both["p_disruption"].where(both["mean_outage_h"].notna(), both["p_disruption_before"] * 0.0)  # NaN stays NaN
    saved = both["mean_outage_h_before"].fillna(0.0) - now
    return both.assign(mean_outage_h=now, p_disruption=p, people_hours=now * both["pop"], avoided_h=saved,
                       avoided_people_hours=saved * both["pop"]).drop(columns=["mean_outage_h_before", "p_disruption_before"])


@lru_cache(maxsize=4)
def _grid(root: str, release_id: str) -> pd.DataFrame:
    grid = get_release(release_id, _path(root)).read("grid_cells")
    return pd.DataFrame(grid[["cell_id", "pop", "admin_commune"]]).astype({"admin_commune": str})


@lru_cache(maxsize=4)
def _communes(root: str, release_id: str) -> pd.DataFrame:
    """Code, name and the people the run counts (those of the grid) of every commune with populated cells."""
    areas = get_release(release_id, _path(root)).read("admin_areas")
    names = areas[areas["level"] == "commune"].assign(code=lambda d: d["code"].astype(str)).set_index("code")["name"]
    people = _grid(root, release_id).groupby("admin_commune")["pop"].sum()
    return pd.DataFrame({"name": names.reindex(people.index).fillna(people.index.to_series()), "people": people})


@dataclass(frozen=True)
class PlaceResults:
    places: pd.DataFrame  # id, commune, name, people, p_disruption, mean_outage_h, people_hours; worst first. For a run
    # with a plan, also avoided_h and avoided_people_hours, and the places that it spares altogether
    total: float  # people-hours, all places

    @property
    def affected(self) -> int:
        return int((self.places["mean_outage_h"] > 0).sum())


def results_by_place(run_id: str, scenario_id: str, sector: str, level: Level = "commune", commune: str | None = None,
                     data: Path | None = None) -> PlaceResults:
    """The places that lose service of one system in one scenario (or an average year, ``annual``), worst first."""
    root = _root(data)
    cells = _cells(root, run_id, scenario_id, sector)
    manifest = ResultsStore(data).manifest(run_id)
    communes = _communes(root, manifest["release_id"])
    against = compared_with(manifest, data)
    if against:
        cells = _spared(cells, _cells(root, against, scenario_id, sector))
    if commune is not None:
        if commune not in communes.index:
            raise ValueError(f"no commune {commune!r} with people in this release")
        cells = cells[cells["admin_commune"] == commune]
    if level == "cell":
        out = cells.rename(columns={"cell_id": "id", "admin_commune": "commune", "pop": "people"})
        out = out.assign(name=out["commune"].map(communes["name"]))
    else:
        weighted = cells.assign(p=cells["p_disruption"] * cells["pop"])
        summed = ["p", "people_hours", *(["avoided_people_hours"] if against else [])]
        sums = weighted.groupby("admin_commune")[summed].sum(min_count=1)
        about = communes.loc[sums.index]
        out = pd.DataFrame({"id": sums.index, "commune": sums.index, "name": about["name"].to_numpy(),
                            "people": about["people"].to_numpy(), "people_hours": sums["people_hours"].to_numpy(),
                            "p_disruption": (sums["p"] / about["people"]).to_numpy(),
                            "mean_outage_h": (sums["people_hours"] / about["people"]).to_numpy()})
        if against:
            out["avoided_people_hours"] = sums["avoided_people_hours"].to_numpy()
            out["avoided_h"] = out["avoided_people_hours"] / out["people"]
    out = out.sort_values(["people_hours", "id"], ascending=[False, True], ignore_index=True)
    columns = ["id", "commune", "name", "people", "p_disruption", "mean_outage_h", "people_hours",
               *(["avoided_h", "avoided_people_hours"] if against else [])]
    return PlaceResults(out[columns], float(out["people_hours"].sum()))


# ------------------------------------------------------------------------------------------------------------ outlines
@lru_cache(maxsize=8)
def _outlines(root: str, release_id: str, level: Level) -> pd.DataFrame:
    """By place id: the GeoJSON outline (WGS84) and the box around it. Neighbouring communes are simplified together, so
    no gap opens between them."""
    rel = get_release(release_id, _path(root))
    if level == "cell":
        table = rel.read("grid_cells")
        ids, shapes = table["cell_id"].astype(str), table.geometry
    else:
        table = rel.read("admin_areas")
        table = table[(table["level"] == "commune") & table["code"].astype(str).isin(_communes(root, release_id).index)]
        ids = table["code"].astype(str)
        shapes = table.geometry if table.crs.is_projected else table.geometry.to_crs(table.estimate_utm_crs())
        shapes = gpd.GeoSeries(shapely.coverage_simplify(shapes.to_numpy(), _OUTLINE_M), index=table.index, crs=shapes.crs)
    rounded = shapely.transform(shapes.to_crs(4326).to_numpy(), lambda xy: np.round(xy, 5))
    boxes = pd.DataFrame(shapely.bounds(rounded), columns=["west", "south", "east", "north"], index=pd.Index(ids))
    return boxes.assign(outline=[json.loads(g) for g in shapely.to_geojson(rounded)])


def outlined(results: PlaceResults, release_id: str, level: Level, data: Path | None = None) -> dict[str, Any]:
    """The results as GeoJSON, for a map (four significant digits: enough to colour and to point at)."""
    outline = _outlines(_root(data), release_id, level)["outline"].to_dict()
    features = []
    for r in results.places.to_dict("records"):
        properties = {k: (None if v != v else float(f"{v:.4g}") if k in _VALUES else v) for k, v in r.items()}
        features.append({"type": "Feature", "geometry": outline.get(r["id"]), "properties": properties})
    return {"type": "FeatureCollection", "features": features}


def bounds(results: PlaceResults, release_id: str, level: Level, data: Path | None = None) -> list[float] | None:
    """West, south, east, north of the places that carry almost all (95 %) of the loss."""
    share = results.places["people_hours"].cumsum() / max(results.total, 1e-12)
    main = results.places["id"][: int((share < 0.95).sum()) + 1]
    box = _outlines(_root(data), release_id, level).drop(columns="outline").reindex(main).dropna()
    return None if box.empty else [*box[["west", "south"]].min().tolist(), *box[["east", "north"]].max().tolist()]
