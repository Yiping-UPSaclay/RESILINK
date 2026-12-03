"""Canadian Forest Fire Weather Index (FWI) System, daily (Van Wagner 1987; Van Wagner and Pickett 1985): the index
Météo-France calls Indice Forêt Météo (IFM). A deterministic derivation from observations, computed when fire weather
is staged (etl layer, below the analytics), plain NumPy over stations, one day at a time.

Inputs of a day: temperature (°C), relative humidity (%) and wind speed at 10 m (km/h) at noon, local standard time,
and the rain of the 24 hours to noon (mm). Three moisture codes carry the state from day to day:

* FFMC, fine fuels (litter), responds within a day;
* DMC, loosely compacted duff, about two weeks;
* DC, deep compact organic layers, about two months.

ISI (spread) comes from FFMC and wind, BUI (fuel available) from DMC and DC, and FWI (fire intensity) from ISI and
BUI. Day-length factors are those for latitudes above 33° N (DMC) and above 20° N (DC): metropolitan France. The
equations reproduce the standard test dataset of the system (48 days, tests/fixtures/fwi_van_wagner_pickett_1985.csv)
to four significant digits.

Danger classes (EFFIS; A-FW-03): very low < 5.2 <= low < 11.2 <= moderate < 21.3 <= high < 38 <= very high < 50 <=
extreme.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

FFMC0, DMC0, DC0 = 85.0, 6.0, 15.0  # standard start-up codes (A-FW-02)
# Conversion between fine-fuel moisture and FFMC: 250 x 59.5 / 101 (= 147.2772), the exact value Wang, Anderson and
# Suddaby (2015, NOR-X-424) use where the 1985 program rounded it to 147.2; the standard dataset needs it.
FFMC_COEFFICIENT = 250.0 * 59.5 / 101.0
LE = np.array([6.5, 7.5, 9.0, 12.8, 13.9, 13.9, 12.4, 10.9, 9.4, 8.0, 7.0, 6.0])  # DMC day length, latitude > 33° N
LF = np.array([-1.6, -1.6, -1.6, 0.9, 3.8, 5.8, 6.4, 5.0, 2.4, 0.4, -1.6, -1.6])  # DC day-length factor, > 20° N
CLASS_BOUNDS = (5.2, 11.2, 21.3, 38.0, 50.0)
CLASSES = ("very_low", "low", "moderate", "high", "very_high", "extreme")
COMPONENTS = ("ffmc", "dmc", "dc", "isi", "bui", "fwi", "dsr")


def _f(a: object) -> np.ndarray:
    return np.asarray(a, dtype=float)


def ffmc(prev: np.ndarray, temp: np.ndarray, rh: np.ndarray, ws: np.ndarray, rain: np.ndarray) -> np.ndarray:
    """Fine Fuel Moisture Code from yesterday's FFMC and today's noon weather."""
    prev, temp, rh, ws, rain = (_f(x) for x in (prev, temp, rh, ws, rain))
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        mo = FFMC_COEFFICIENT * (101.0 - prev) / (59.5 + prev)
        rf = np.where(rain > 0.5, rain - 0.5, 1.0)
        gain = 42.5 * rf * np.exp(-100.0 / (251.0 - mo)) * (1.0 - np.exp(-6.93 / rf))
        gain = np.where(mo > 150.0, gain + 0.0015 * (mo - 150.0) ** 2 * np.sqrt(rf), gain)
        mo = np.where(rain > 0.5, np.minimum(mo + gain, 250.0), mo)
        wet = 0.18 * (21.1 - temp) * (1.0 - np.exp(-0.115 * rh))
        ed = 0.942 * rh**0.679 + 11.0 * np.exp((rh - 100.0) / 10.0) + wet  # drying equilibrium
        ew = 0.618 * rh**0.753 + 10.0 * np.exp((rh - 100.0) / 10.0) + wet  # wetting equilibrium
        kd = (0.424 * (1.0 - (rh / 100.0) ** 1.7) + 0.0694 * np.sqrt(ws) * (1.0 - (rh / 100.0) ** 8)) \
            * 0.581 * np.exp(0.0365 * temp)
        kw = (0.424 * (1.0 - ((100.0 - rh) / 100.0) ** 1.7) + 0.0694 * np.sqrt(ws) * (1.0 - ((100.0 - rh) / 100.0) ** 8)) \
            * 0.581 * np.exp(0.0365 * temp)
        m = np.where(mo > ed, ed + (mo - ed) * 10.0 ** (-kd), np.where(mo < ew, ew - (ew - mo) * 10.0 ** (-kw), mo))
        return np.clip(59.5 * (250.0 - m) / (FFMC_COEFFICIENT + m), 0.0, 101.0)


def dmc(prev: np.ndarray, temp: np.ndarray, rh: np.ndarray, rain: np.ndarray, month: np.ndarray | int) -> np.ndarray:
    """Duff Moisture Code from yesterday's DMC, noon temperature and humidity, 24 h rain and the month (1-12)."""
    prev, temp, rh, rain = (_f(x) for x in (prev, temp, rh, rain))
    rk = 1.894 * (np.maximum(temp, -1.1) + 1.1) * (100.0 - rh) * LE[np.asarray(month) - 1] * 1e-4
    with np.errstate(divide="ignore", invalid="ignore"):
        rw = 0.92 * rain - 1.27
        wmi = 20.0 + 280.0 / np.exp(0.023 * prev)
        lp = np.log(np.where(prev > 0, prev, 1.0))
        b = np.where(prev <= 33.0, 100.0 / (0.5 + 0.3 * prev), np.where(prev <= 65.0, 14.0 - 1.3 * lp, 6.2 * lp - 17.2))
        wmr = wmi + 1000.0 * rw / (48.77 + b * rw)
        after_rain = np.maximum(43.43 * (5.6348 - np.log(wmr - 20.0)), 0.0)
    return np.maximum(np.where(rain > 1.5, after_rain, prev) + rk, 0.0)


def dc(prev: np.ndarray, temp: np.ndarray, rain: np.ndarray, month: np.ndarray | int) -> np.ndarray:
    """Drought Code from yesterday's DC, noon temperature, 24 h rain and the month (1-12)."""
    prev, temp, rain = (_f(x) for x in (prev, temp, rain))
    pe = np.maximum((0.36 * (np.maximum(temp, -2.8) + 2.8) + LF[np.asarray(month) - 1]) / 2.0, 0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        rw = 0.83 * rain - 1.27
        after_rain = np.maximum(prev - 400.0 * np.log(1.0 + 3.937 * rw / (800.0 * np.exp(-prev / 400.0))), 0.0)
    return np.maximum(np.where(rain > 2.8, after_rain, prev) + pe, 0.0)


def isi(ffmc_: np.ndarray, ws: np.ndarray) -> np.ndarray:
    """Initial Spread Index from FFMC and wind speed (km/h)."""
    fm = FFMC_COEFFICIENT * (101.0 - _f(ffmc_)) / (59.5 + _f(ffmc_))
    return 19.115 * np.exp(-0.1386 * fm) * (1.0 + fm**5.31 / 4.93e7) * np.exp(0.05039 * _f(ws))


def bui(dmc_: np.ndarray, dc_: np.ndarray) -> np.ndarray:
    """Buildup Index from DMC and DC."""
    p, d = _f(dmc_), _f(dc_)
    with np.errstate(divide="ignore", invalid="ignore"):
        low = 0.8 * d * p / (p + 0.4 * d)
        high = p - (1.0 - 0.8 * d / (p + 0.4 * d)) * (0.92 + (0.0114 * p) ** 1.7)
    out = np.where(p <= 0.4 * d, low, high)
    return np.maximum(np.where((p == 0) & (d == 0), 0.0, out), 0.0)


def fwi(isi_: np.ndarray, bui_: np.ndarray) -> np.ndarray:
    """Fire Weather Index from ISI and BUI."""
    r, u = _f(isi_), _f(bui_)
    bb = np.where(u <= 80.0, 0.1 * r * (0.626 * u**0.809 + 2.0), 0.1 * r * 1000.0 / (25.0 + 108.64 * np.exp(-0.023 * u)))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(bb <= 1.0, bb, np.exp(2.72 * (0.434 * np.log(bb)) ** 0.647))


def dsr(fwi_: np.ndarray) -> np.ndarray:
    """Daily Severity Rating."""
    return 0.0272 * _f(fwi_) ** 1.77


def danger_class(fwi_: np.ndarray | pd.Series) -> np.ndarray:
    """EFFIS danger class of each FWI value ('' where FWI is missing)."""
    v = _f(fwi_)
    out = np.array(CLASSES, dtype=object)[np.searchsorted(CLASS_BOUNDS, v, side="right")]
    return np.where(np.isnan(v), "", out)


def daily(weather: pd.DataFrame, start: tuple[float, float, float] | pd.DataFrame = (FFMC0, DMC0, DC0)) -> pd.DataFrame:
    """Run the system day by day for each station.

    ``weather``: one row per station and day (columns ``station``, ``date``, ``temp``, ``rh``, ``ws``, ``rain``).
    Days are taken in date order from each station's first day. ``start`` gives yesterday's codes on that first day:
    the start-up codes for every station, or a frame indexed by station with columns ``ffmc``, ``dmc``, ``dc`` to
    continue each station from its own codes (a forecast continuing the observed days). A day missing from the
    table or with a missing input keeps yesterday's codes and has no indices (A-FW-02); ``complete`` flags it.
    """
    w = weather.copy()
    w["date"] = pd.to_datetime(w["date"]).dt.normalize()
    days = pd.date_range(w["date"].min(), w["date"].max(), freq="D")
    stations = np.array(sorted(w["station"].unique()))
    grid = {k: w.pivot(index="date", columns="station", values=k).reindex(index=days, columns=stations).to_numpy()
            for k in ("temp", "rh", "ws", "rain")}
    first = w.groupby("station")["date"].min().reindex(stations).to_numpy()
    n_days, n_st = len(days), len(stations)
    out = {k: np.full((n_days, n_st), np.nan) for k in COMPONENTS}
    if isinstance(start, pd.DataFrame):
        missing = sorted(set(stations) - set(start.index))
        if missing:
            raise ValueError(f"no starting codes for stations {missing}")
        f_prev, p_prev, d_prev = (start.loc[stations, k].to_numpy(dtype=float) for k in ("ffmc", "dmc", "dc"))
    else:
        f_prev, p_prev, d_prev = (np.full(n_st, v) for v in start)
    for i, day in enumerate(days):
        started = day >= first
        t, h, s, r = (grid[k][i] for k in ("temp", "rh", "ws", "rain"))
        ok = started & ~(np.isnan(t) | np.isnan(h) | np.isnan(s) | np.isnan(r))
        f1 = np.where(ok, ffmc(f_prev, t, h, s, r), f_prev)
        p1 = np.where(ok, dmc(p_prev, t, h, r, day.month), p_prev)
        d1 = np.where(ok, dc(d_prev, t, r, day.month), d_prev)
        i1 = isi(f1, s)
        b1 = bui(p1, d1)
        x1 = fwi(i1, b1)
        for k, v in (("ffmc", f1), ("dmc", p1), ("dc", d1), ("isi", i1), ("bui", b1), ("fwi", x1), ("dsr", dsr(x1))):
            out[k][i] = np.where(ok, v, np.nan)
        f_prev, p_prev, d_prev = f1, p1, d1
    frame = pd.DataFrame({"date": np.repeat(days, n_st), "station": np.tile(stations, n_days)})
    for k in COMPONENTS:
        frame[k] = out[k].ravel()
    res = frame.merge(w, on=["station", "date"], how="left")
    res = res[res["date"] >= res["station"].map(dict(zip(stations, first, strict=True)))]
    res["complete"] = res["fwi"].notna()
    res["danger_class"] = danger_class(res["fwi"])
    cols = ["station", "date", "temp", "rh", "ws", "rain", *COMPONENTS, "danger_class", "complete"]
    return res[cols + [c for c in res.columns if c not in cols]].sort_values(["station", "date"]).reset_index(drop=True)
