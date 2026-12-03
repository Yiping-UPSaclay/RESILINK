"""Fire-weather forecast (roadmap W3b): the FWI System continued past the observed days with AROME (A-FW-04).

``meteofrance.fire_forecast`` takes each station where its observations end, with the codes of its last complete day
(``stg_fire_weather_daily``), and runs the system on the following days with the noon weather and the rain that the
AROME run gives at the station's nearest grid point (0.01°, about 1 km; no correction for the grid point's altitude).
A day's 24 h rain to noon (A-FW-01) is made of observed hours where there are observations and forecast hours after
them; the table counts both. The 00 UTC run reaches 51 hours, so with observations up to the early morning it
forecasts today and tomorrow: noon the day after tomorrow is 59 hours ahead. Verified on the sources 2026-12-03.
"""

from __future__ import annotations

import json
import zipfile

import numpy as np
import pandas as pd

from resilink.etl import fwi as fw
from resilink.etl.adapters.fire_weather import MIN_RAIN_HOURS, NOON_UTC
from resilink.etl.geotiff import read_geotiff
from resilink.etl.staging import AdapterContext, Output, adapter

ARCHIVE = "meteofrance.arome_fire"
LATEST = "meteofrance.hourly_13_latest"
MAX_CARRY_DAYS = 2  # A-FW-04: codes may come from a complete day at most 2 incomplete days before the forecast
# Units as Météo-France's WCS serves them through GDAL (verified 2026-12-03). Rain is the precipitation accumulated
# over the hour ending at the valid time (GRIB template 4.8, kg m-2 = mm), which GDAL labels with the rate's unit.
UNITS = {"temp": "[C]", "rh": "[%]", "ws": "[m/s]", "rain": "[kg/(m^2*s)]"}


def _utc(ts: str) -> pd.Timestamp:
    return pd.Timestamp(ts).tz_convert(None) if pd.Timestamp(ts).tzinfo else pd.Timestamp(ts)


def arome_at_stations(path: str, stations: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Each grid of the archive at each station's nearest grid point: ``station_id``, ``field``, ``time`` (valid time,
    UTC), ``value``; and the archive's manifest. Units must be those the adapter was written for."""
    rows = []
    with zipfile.ZipFile(path) as z:
        manifest = json.loads(z.read("manifest.json"))
        for name, cov in manifest["coverages"].items():
            if name not in UNITS:
                continue
            if cov["unit"] != UNITS[name]:
                raise ValueError(f"AROME {name} comes in {cov['unit']}, the adapter expects {UNITS[name]}")
            for ts in cov["times"]:
                t = _utc(ts)
                grid = read_geotiff(z.read(f"{name}/{t:%Y%m%dT%H%M}Z.tif"))
                v = grid.sample(stations["lon"].to_numpy(), stations["lat"].to_numpy())
                rows.append(pd.DataFrame({"station_id": stations["station_id"].to_numpy(), "field": name,
                                          "time": t, "value": v}))
    return pd.concat(rows, ignore_index=True), manifest


def forecast_weather(obs: pd.DataFrame, arome: pd.DataFrame, run: pd.Timestamp) -> pd.DataFrame:
    """Daily inputs of the days after each station's observations.

    ``obs``: the hourly observations as published (``NUM_POSTE``, ``AAAAMMJJHH``, ``RR1``...); ``arome``: the run at the
    stations (``arome_at_stations``). The first forecast day is the first whose noon is not observed; the days run to
    the last noon the run reaches. Each hour of a day's rain window (12:00 UTC the day before to 11:00 UTC) is the
    observation where there is one, else the run's rain of that hour; a window with fewer than 20 known hours has no
    rain (as for observed days). Noon temperature, humidity and wind (m/s to km/h) come from the run."""
    o = obs.copy()
    o["t"] = pd.to_datetime(o["AAAAMMJJHH"].astype(str), format="%Y%m%d%H")
    o["RR1"] = pd.to_numeric(o["RR1"], errors="coerce")
    a = arome.pivot_table(index=["station_id", "time"], columns="field", values="value").reset_index()
    out = []
    for sid, ao in a.groupby("station_id"):
        so = o[o["NUM_POSTE"].astype(str) == sid]
        if so.empty:
            continue
        obs_end = so["t"].max()
        first = (obs_end + pd.Timedelta(hours=24 - NOON_UTC)).normalize()  # the fire day of the next hour
        noons = ao[(ao["time"].dt.hour == NOON_UTC) & ao["temp"].notna()].set_index("time")
        days = [t.normalize() for t in noons.index if t.normalize() >= first]
        observed = so.set_index("t")["RR1"]
        forecast = ao.set_index("time")["rain"] if "rain" in ao else pd.Series(dtype=float)
        for day in days:
            hours = pd.date_range(day - pd.Timedelta(hours=23 - NOON_UTC), day + pd.Timedelta(hours=NOON_UTC), freq="h")
            ob = observed.reindex(hours).where(hours <= obs_end)
            fc = forecast.reindex(hours).where(hours > run)
            rain = ob.fillna(fc)
            known = int(rain.notna().sum())
            noon = noons.loc[day + pd.Timedelta(hours=NOON_UTC)]
            out.append({"station": sid, "date": day, "temp": noon["temp"], "rh": noon["rh"], "ws": noon["ws"] * 3.6,
                        "rain": float(rain.sum()) if known >= MIN_RAIN_HOURS else np.nan,
                        "rain_hours_observed": int(ob.notna().sum()),
                        "rain_hours_forecast": int((ob.isna() & fc.notna()).sum()),
                        "observed_until": obs_end})
    cols = ["station", "date", "temp", "rh", "ws", "rain", "rain_hours_observed", "rain_hours_forecast",
            "observed_until"]
    return pd.DataFrame(out, columns=cols)


def start_codes(daily: pd.DataFrame, first_day: pd.Series) -> tuple[pd.DataFrame, dict[str, str]]:
    """Codes each station starts its forecast from: those of its last complete day before the forecast, if that day is
    at most ``MAX_CARRY_DAYS`` incomplete days back (A-FW-04). Returns the codes (indexed by station, with the day they
    come from) and the stations left out, with why."""
    d = daily[daily["complete"]].copy()
    d["date"] = pd.to_datetime(d["date"])
    codes, skipped = [], {}
    for sid, first in first_day.items():
        prior = d[(d["station_id"] == sid) & (d["date"] < first)]
        if prior.empty:
            skipped[sid] = "no complete observed day"
            continue
        last = prior.loc[prior["date"].idxmax()]
        gap = (first - last["date"]).days - 1
        if gap > MAX_CARRY_DAYS:
            skipped[sid] = f"last complete day {last['date']:%Y-%m-%d}, {gap} days before the forecast"
            continue
        codes.append({"station": sid, "ffmc": last["ffmc"], "dmc": last["dmc"], "dc": last["dc"],
                      "codes_from": f"{last['date']:%Y-%m-%d}"})
    frame = pd.DataFrame(codes, columns=["station", "ffmc", "dmc", "dc", "codes_from"]).set_index("station")
    return frame, skipped


@adapter("meteofrance.fire_forecast", version="1.0.0", sources=(ARCHIVE, LATEST),
         needs=("stg_weather_stations", "stg_fire_weather_daily"), produces=("stg_fire_forecast",))
def fire_forecast(ctx: AdapterContext) -> dict[str, Output]:
    """The FWI System of the coming days on each station, from its observed codes and the latest AROME run."""
    stations = ctx.read("stg_weather_stations")
    daily = ctx.read("stg_fire_weather_daily")
    arome, manifest = arome_at_stations(str(ctx.path(ARCHIVE)), stations)
    run = _utc(manifest["run"])
    obs = pd.read_csv(ctx.path(LATEST), sep=";", dtype=str, usecols=["NUM_POSTE", "AAAAMMJJHH", "RR1"])
    obs = obs[obs["NUM_POSTE"].isin(set(stations["station_id"]))]
    staged_until = pd.Timestamp(daily["date"].max())
    obs_until = pd.to_datetime(obs["AAAAMMJJHH"], format="%Y%m%d%H").max()
    if staged_until < (obs_until + pd.Timedelta(hours=24 - NOON_UTC)).normalize() - pd.Timedelta(days=1):
        raise ValueError(f"the staged fire weather ends on {staged_until:%Y-%m-%d} but the observations run to "
                         f"{obs_until:%Y-%m-%d %H}:00 UTC: stage meteofrance.fire_weather first")
    if obs_until < run:
        raise ValueError(f"the observations end at {obs_until:%Y-%m-%d %H}:00 UTC, before the AROME run of "
                         f"{run:%Y-%m-%d %H}:00 UTC: fetch {LATEST} (or an older run) so the forecast has no gap")
    weather = forecast_weather(obs, arome, run)
    if weather.empty:
        raise ValueError(f"the AROME run of {run:%Y-%m-%d %H}:00 UTC reaches no noon after the observations")
    codes, skipped = start_codes(daily, weather.groupby("station")["date"].min())
    weather = weather[weather["station"].isin(codes.index)]
    fc = fw.daily(weather.drop(columns=["rain_hours_observed", "rain_hours_forecast", "observed_until"]),
                  start=codes[["ffmc", "dmc", "dc"]])
    fc = fc.merge(weather[["station", "date", "rain_hours_observed", "rain_hours_forecast", "observed_until"]],
                  on=["station", "date"], how="left")
    fc = fc.rename(columns={"station": "station_id"})
    fc["codes_from"] = fc["station_id"].map(codes["codes_from"])
    fc["run"] = f"{run:%Y-%m-%dT%H:%MZ}"
    fc["lead_day"] = (fc["date"] - run.normalize()).dt.days
    fc["date"] = fc["date"].dt.strftime("%Y-%m-%d")
    fc["observed_until"] = pd.to_datetime(fc["observed_until"]).dt.strftime("%Y-%m-%dT%H:%MZ")
    num = ["temp", "rh", "ws", "rain", *fw.COMPONENTS]
    fc[num] = fc[num].round(3)

    core = set(stations.loc[stations["in_core"], "station_id"])
    c = fc[fc["station_id"].isin(core) & fc["complete"]]
    by_day = c.groupby(["date", "lead_day"])["fwi"].agg(["median", "max", "count"]).reset_index()
    qa = {"run": manifest["run"], "observed_until": f"{obs_until:%Y-%m-%dT%H:%MZ}", "noon_utc": NOON_UTC,
          "days": sorted(fc["date"].unique().tolist()), "stations": int(fc["station_id"].nunique()),
          "skipped": skipped, "units": {k: v["unit"] for k, v in manifest["coverages"].items()},
          "rain_hours": {"observed": int(fc["rain_hours_observed"].sum()),
                         "forecast": int(fc["rain_hours_forecast"].sum())},
          "core": [{"date": r.date, "lead_day": int(r.lead_day), "stations": int(r["count"]),
                    "core_median_fwi": round(float(r["median"]), 1), "core_max_fwi": round(float(r["max"]), 1),
                    "danger_class": str(fw.danger_class(np.array([r["median"]]))[0])} for _, r in by_day.iterrows()]}
    return {"stg_fire_forecast": Output(fc, "public", qa)}
