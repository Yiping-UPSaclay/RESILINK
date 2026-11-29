"""Fire weather (roadmap W3): the FWI System run on Météo-France stations, the official danger levels that check it,
and the fire weather of each past fire. Checked on the sources 2026-11-29.

* ``meteofrance.fire_weather``: hourly observations of the core's stations (2010 onward, the latest file refreshed
  daily) become daily noon weather (A-FW-01), and the FWI System (``resilink.etl.fwi``) runs on each
  station from 1 January 2015, a year before the first season of the wildfire catalogue (A-FW-02).
* ``meteofrance.fire_danger``: the Météo des forêts levels per département (1 faible, 2 modéré, 3 élevé, 4 très élevé),
  issued at 17:00 for the next day and the day after, seasons 2024 onward. Its QA compares the core's FWI on each day
  with the level issued for that day the evening before.
* ``fire_weather.events``: each wildfire event (EFFIS, W1) gets the fire weather of its start day at the nearest
  station with a complete day. EFFIS start dates may precede ignition by a day or more (A-FIRE-02).
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.spatial import cKDTree
from scipy.stats import spearmanr

from resilink.etl import fwi as fw
from resilink.etl.staging import AdapterContext, Output, adapter

HOURLY = ("meteofrance.hourly_13_2010_2019", "meteofrance.hourly_13_2020_2024", "meteofrance.hourly_13_latest")
MDF = ("meteofrance.mdf_2024", "meteofrance.mdf_2025", "meteofrance.mdf_2026")
COLUMNS = ["NUM_POSTE", "NOM_USUEL", "LAT", "LON", "ALTI", "AAAAMMJJHH", "RR1", "FF", "T", "U"]
START = pd.Timestamp("2015-01-01")  # A-FW-02: a year of spin-up before the catalogue's first season (2016)
NOON_UTC = 11  # A-FW-01: noon of local standard time (UTC+1)
MIN_RAIN_HOURS = 20  # of the 24 hourly rain values to noon; missing hours count as dry
LEVELS = {1: "faible", 2: "modéré", 3: "élevé", 4: "très élevé"}


def noon_weather(hourly: pd.DataFrame) -> pd.DataFrame:
    """Daily inputs per station: noon temperature, humidity and wind (m/s to km/h), rain of the 24 h to noon."""
    h = hourly.copy()
    h["t"] = pd.to_datetime(h["AAAAMMJJHH"].astype(str), format="%Y%m%d%H")
    for c in ("RR1", "FF", "T", "U"):
        h[c] = pd.to_numeric(h[c], errors="coerce")
    # an hour belongs to the fire day whose noon it precedes: 12:00 UTC of D-1 to 11:00 UTC of D
    h["date"] = (h["t"] + pd.Timedelta(hours=24 - NOON_UTC - 1)).dt.normalize()
    rain = h.groupby(["NUM_POSTE", "date"])["RR1"].agg(rain="sum", rain_hours="count").reset_index()
    rain.loc[rain["rain_hours"] < MIN_RAIN_HOURS, "rain"] = np.nan
    noon = h[h["t"].dt.hour == NOON_UTC][["NUM_POSTE", "date", "T", "U", "FF"]]
    out = noon.merge(rain, on=["NUM_POSTE", "date"], how="outer")
    return pd.DataFrame({"station": out["NUM_POSTE"].astype(str), "date": out["date"], "temp": out["T"],
                         "rh": out["U"], "ws": out["FF"] * 3.6, "rain": out["rain"]})


@adapter("meteofrance.fire_weather", version="1.0.0", sources=HOURLY, needs=("territory_extent",),
         produces=("stg_weather_stations", "stg_fire_weather_daily"))
def fire_weather_daily(ctx: AdapterContext) -> dict[str, Output]:
    """Weather stations of the core and their daily FWI System codes and indices since 2015."""
    t = ctx.territory
    parts = [pd.read_csv(ctx.path(sid), sep=";", dtype=str, usecols=COLUMNS) for sid in HOURLY]
    hourly = pd.concat(parts, ignore_index=True).drop_duplicates(["NUM_POSTE", "AAAAMMJJHH"], keep="last")
    first_hour = (START - pd.Timedelta(hours=24 - NOON_UTC)).strftime("%Y%m%d%H")
    hourly = hourly[hourly["AAAAMMJJHH"] >= first_hour]
    weather = noon_weather(hourly)
    weather = weather[weather["date"] >= START]
    usable = weather.dropna(subset=["temp", "rh", "ws", "rain"]).groupby("station").size()
    weather = weather[weather["station"].isin(usable.index)]
    daily = fw.daily(weather).rename(columns={"station": "station_id"})

    meta = hourly.drop_duplicates("NUM_POSTE", keep="last").set_index("NUM_POSTE").loc[sorted(usable.index)]
    core = ctx.read("territory_extent").set_index("kind").geometry["core"]
    pts = gpd.GeoSeries(gpd.points_from_xy(pd.to_numeric(meta["LON"]), pd.to_numeric(meta["LAT"])), crs="EPSG:4326")
    pts = pts.to_crs(t.crs_metric)
    span = daily.groupby("station_id").agg(first_day=("date", "min"), last_day=("date", "max"),
                                           complete_share=("complete", "mean"))
    stations = gpd.GeoDataFrame({
        "station_id": meta.index.to_numpy(), "name": meta["NOM_USUEL"].to_numpy(),
        "lat": pd.to_numeric(meta["LAT"]).to_numpy(), "lon": pd.to_numeric(meta["LON"]).to_numpy(),
        "altitude_m": pd.to_numeric(meta["ALTI"]).to_numpy(),
        "first_day": span.loc[meta.index, "first_day"].dt.strftime("%Y-%m-%d").to_numpy(),
        "last_day": span.loc[meta.index, "last_day"].dt.strftime("%Y-%m-%d").to_numpy(),
        "complete_share": span.loc[meta.index, "complete_share"].round(4).to_numpy(),
        "in_core": shapely.contains(core, pts.to_numpy()), "geometry": pts.to_numpy()},
        geometry="geometry", crs=t.crs_metric)

    daily["date"] = daily["date"].dt.strftime("%Y-%m-%d")
    num = ["temp", "rh", "ws", "rain", *fw.COMPONENTS]
    daily[num] = daily[num].round(3)
    season = daily[daily["date"].str[5:7].isin(["06", "07", "08", "09"]) & daily["complete"]]
    qa_daily = {"stations": len(stations), "days": int(daily["date"].nunique()),
                "first_day": daily["date"].min(), "last_day": daily["date"].max(),
                "complete_share": round(float(daily["complete"].mean()), 4), "noon_utc": NOON_UTC,
                "summer_fwi_quantiles": {q: round(float(season["fwi"].quantile(q)), 1) for q in (0.5, 0.9, 0.99)},
                "summer_class_share": season["danger_class"].value_counts(normalize=True).round(3).to_dict()}
    qa_st = {"stations": len(stations), "in_core": int(stations["in_core"].sum()),
             "complete_share_by_station": dict(zip(stations["name"], stations["complete_share"], strict=True))}
    return {"stg_weather_stations": Output(stations, "public", qa_st),
            "stg_fire_weather_daily": Output(daily, "public", qa_daily)}


def read_mdf(path: str, delimiter: str) -> pd.DataFrame:
    """One season of Météo des forêts levels, whatever its year's format."""
    m = pd.read_csv(path, sep=delimiter, dtype=str)
    name = next(c for c in ("nom_dep", "dep_nom") if c in m.columns)
    issued = pd.to_datetime(m["date"], utc=True)
    issue_date = issued.dt.tz_convert("Europe/Paris").dt.normalize().dt.tz_localize(None)
    return pd.DataFrame({"issued_at": issued.dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "issue_date": issue_date.dt.strftime("%Y-%m-%d"),
                         "j1_date": (issue_date + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d"),
                         "j2_date": (issue_date + pd.Timedelta(days=2)).dt.strftime("%Y-%m-%d"),
                         "departement": m["num_dep"].str.strip().str.zfill(2), "name": m[name],
                         "level_j1": pd.to_numeric(m["niveau_j1"]).astype(int),
                         "level_j2": pd.to_numeric(m["niveau_j2"]).astype(int)})


def compare_levels(levels: pd.DataFrame, daily: pd.DataFrame, stations: pd.DataFrame, departement: str) -> dict:
    """The core's FWI on each day against the level issued for that day the evening before (j1)."""
    core_ids = set(stations.loc[stations["in_core"], "station_id"])
    d = daily[daily["station_id"].isin(core_ids) & daily["complete"]]
    by_day = d.groupby("date")["fwi"].agg(core_median="median", core_max="max").reset_index()
    lv = levels[levels["departement"] == departement][["j1_date", "level_j1"]].rename(columns={"j1_date": "date"})
    m = lv.merge(by_day, on="date", how="inner")
    if len(m) < 10:
        return {"departement": departement, "days": len(m)}
    rho = spearmanr(m["level_j1"], m["core_median"]).statistic
    per = {int(k): {"days": len(g), "core_median_fwi": round(float(g["core_median"].median()), 1),
                    "core_max_fwi": round(float(g["core_max"].median()), 1)} for k, g in m.groupby("level_j1")}
    high = m["level_j1"] >= 3
    return {"departement": departement, "days": len(m), "spearman_level_vs_core_median_fwi": round(float(rho), 3),
            "by_level": per,
            "high_levels_with_core_median_fwi_high_or_above": round(float((m.loc[high, "core_median"] >= 21.3).mean()), 3)
            if high.any() else None}


@adapter("meteofrance.fire_danger", version="1.0.0", sources=MDF,
         needs=("stg_fire_weather_daily", "stg_weather_stations"), produces=("stg_fire_danger_levels",))
def fire_danger_levels(ctx: AdapterContext) -> dict[str, Output]:
    """Météo des forêts levels of every département since 2024, checked against the core's FWI."""
    levels = pd.concat([read_mdf(str(ctx.path(sid)), ctx.sources[sid].delimiter) for sid in MDF], ignore_index=True)
    levels = levels.drop_duplicates(["issue_date", "departement"], keep="last")
    levels = levels.sort_values(["issue_date", "departement"]).reset_index(drop=True)
    unknown = sorted((set(levels["level_j1"]) | set(levels["level_j2"])) - set(LEVELS))
    if unknown:
        raise ValueError(f"Météo des forêts levels outside 1-4: {unknown}")
    deps = [str(c).zfill(2) for c in ctx.territory.selector.get("departement", [])]
    daily, stations = ctx.read("stg_fire_weather_daily"), ctx.read("stg_weather_stations")
    qa = {"rows": len(levels), "seasons": sorted(levels["issue_date"].str[:4].unique().tolist()),
          "check": [compare_levels(levels, daily, stations, d) for d in deps]}
    return {"stg_fire_danger_levels": Output(levels, "public", qa)}


@adapter("fire_weather.events", version="1.0.0", sources=(),
         needs=("stg_wildfire_scenarios", "stg_wildfire_footprints", "stg_fire_weather_daily", "stg_weather_stations"),
         produces=("stg_wildfire_event_weather",))
def event_weather(ctx: AdapterContext) -> dict[str, Output]:
    """Each wildfire event with the FWI System of its start day at the nearest station with a complete day."""
    events = ctx.read("stg_wildfire_scenarios")
    foot = ctx.read("stg_wildfire_footprints")
    stations = ctx.read("stg_weather_stations").set_index("station_id")
    daily = ctx.read("stg_fire_weather_daily")
    daily = daily[daily["complete"]]
    centre = foot.dissolve("scenario_id").geometry.representative_point()
    xy = shapely.get_coordinates(stations.geometry.to_numpy())
    rows = []
    for ev in events.itertuples():
        day = str(ev.fire_start)[:10]
        ok = daily[daily["date"] == day].set_index("station_id")
        cand = [s for s in stations.index if s in ok.index]
        if not cand:
            rows.append({"scenario_id": ev.scenario_id, "date": day})
            continue
        idx = [stations.index.get_loc(s) for s in cand]
        dist, k = cKDTree(xy[idx]).query(shapely.get_coordinates(centre.loc[ev.scenario_id])[0])
        s = cand[int(k)]
        rec = ok.loc[s]
        rows.append({"scenario_id": ev.scenario_id, "date": day, "station_id": s, "station": stations.loc[s, "name"],
                     "distance_km": round(float(dist) / 1000, 1),
                     **{c: float(rec[c]) for c in ("temp", "rh", "ws", "rain", *fw.COMPONENTS)},
                     "danger_class": rec["danger_class"]})
    out = pd.DataFrame(rows).sort_values("scenario_id").reset_index(drop=True)
    linked = out.dropna(subset=["fwi"])
    season = daily[daily["date"].str[5:7].isin(["06", "07", "08", "09"])
                   & daily["station_id"].isin(stations.index[stations["in_core"]])]
    qa = {"events": len(out), "linked": len(linked), "unlinked": int(out["fwi"].isna().sum()),
          "median_distance_km": round(float(linked["distance_km"].median()), 1) if len(linked) else None,
          "fwi_on_start_day_median": round(float(linked["fwi"].median()), 1) if len(linked) else None,
          "summer_fwi_median_core_stations": round(float(season["fwi"].median()), 1) if len(season) else None,
          "start_day_class_share": linked["danger_class"].value_counts(normalize=True).round(3).to_dict()}
    return {"stg_wildfire_event_weather": Output(out, "public", qa)}
