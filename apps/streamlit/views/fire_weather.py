"""Fire weather (roadmap W3, ADR-0009 Territory): the Canadian FWI System (Météo-France's Indice Forêt Météo) on the
territory's Météo-France stations: the next days from the AROME forecast (W3b), then the observed days with their EFFIS
danger class, the official Météo des forêts level when in season, how the index follows those levels, and the fire
weather of past fires. Every value comes from the ops hazards.fire_forecast, hazards.fire_weather and
hazards.fire_event_weather (invariant I1)."""

from __future__ import annotations

import datetime as dt
import getpass

import altair as alt
import pandas as pd
import pydeck as pdk
import streamlit as st

from lib import style
from lib.context import get_context
from lib.mapview import map_view
from resilink.domain.vocab import Tier
from resilink.ops import SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context

ctx = get_context()
st.title("Fire weather")
if ctx.release_id is None or ctx.release_id.startswith("synthetic-"):
    st.info("Fire weather is computed for real territories from Météo-France station observations.")
    st.stop()
territory = ctx.release_id.split("-", 1)[0]  # release ids are <territory>-<version>
load_builtin_ops()
opctx = make_context(f"human:{getpass.getuser()}", tier=Tier.parse(ctx.clearance), autonomy=SideEffect.READ)


def fire_weather(day: str | None) -> object:
    return call("hazards.fire_weather", {"territory": territory, "date": day, "days": 120}, opctx).output


try:
    latest = fire_weather(None)
except FileNotFoundError:
    st.info(f"No fire weather staged for {territory}: fetch `meteofrance.hourly_13_*` and `meteofrance.mdf_*`, then "
            "`resilink etl stage meteofrance.fire_weather`, `meteofrance.fire_danger` and `fire_weather.events`.")
    st.stop()

REFRESH = ("`resilink etl fetch meteofrance.hourly_13_latest` and `meteofrance.arome_fire` (after about 07:00 UTC), "
           "then `resilink etl stage meteofrance.fire_weather` and `meteofrance.fire_forecast`")


def station_layer(layer_id: str, rows: pd.DataFrame) -> pdk.Layer:
    rows = rows.assign(color=rows["danger_class"].map(lambda c: [*style.FIRE_CLASS_COLORS.get(c, (150, 150, 150)), 230]))
    return pdk.Layer("ScatterplotLayer", id=layer_id, data=rows[["name", "lon", "lat", "fwi", "color"]],
                     get_position=["lon", "lat"], get_fill_color="color", get_radius=900, radius_min_pixels=6,
                     pickable=True)


st.subheader("Next days")
try:
    fc = call("hazards.fire_forecast", {"territory": territory}, opctx).output
except FileNotFoundError:
    fc = None
    st.caption(f"No forecast staged for {territory}: {REFRESH}.")
if fc is not None:
    st.caption(f"AROME run of {fc.run.replace('T', ' ').replace(':00Z', ' UTC')}, continuing the observations to "
               f"{fc.observed_until.replace('T', ' ').replace('Z', ' UTC')} · {fc.method}")
    if fc.days and dt.date.fromisoformat(fc.days[-1].date) < dt.date.today():
        st.warning(f"This forecast is out of date (its last day is {fc.days[-1].date}). Refresh it: {REFRESH}.")
    cols = st.columns(1 + len(fc.days))
    if fc.last_observed is not None:
        cols[0].metric(f"Observed {fc.last_observed.date}", style.fmt_number(fc.last_observed.core_median_fwi),
                       help="Median FWI of the stations on the last day with complete observations")
    for col, d in zip(cols[1:], fc.days, strict=True):
        name = {0: "Today", 1: "Tomorrow"}.get(d.lead_day, d.date) if d.date >= dt.date.today().isoformat() else d.date
        level = style.MDF_LABELS.get(d.official_level, "") if d.official_level else ""
        col.metric(name if name == d.date else f"{name} ({d.date})", style.fmt_number(d.core_median_fwi),
                   help=f"Median FWI of {d.stations} stations; highest {style.fmt_number(d.core_max_fwi)}. EFFIS class: "
                        f"{style.FIRE_CLASS_LABELS.get(d.danger_class, '-')}"
                        + (f". Météo des forêts: {level}" if level else ""))
    if fc.days:
        st.html(style.fire_class_legend(fc.days[0].danger_class))
    if fc.stations:
        pick = st.radio("Forecast day", [d.date for d in fc.days], horizontal=True, key="fw-forecast-day")
        rows = pd.DataFrame([s.model_dump() for s in fc.stations])
        rows = rows[rows["date"] == pick]
        map_view(ctx, "fireforecast", default=("communes",), extra_layers=[station_layer("fw-forecast", rows)],
                 extra_legend=style.fire_class_legend(None))
        st.dataframe(rows.drop(columns=["lon", "lat", "station_id", "date", "lead_day"]), hide_index=True)
    if fc.skipped:
        st.caption("Stations left out: " + "; ".join(f"{k}: {v}" for k, v in fc.skipped.items()))

st.subheader("Observed")
last = dt.date.fromisoformat(latest.date)
day = st.date_input("Day", value=last, max_value=last, key="fw-day")
fwo = latest if day == last else fire_weather(day.isoformat())
st.caption(f"FWI System on {len(fwo.stations)} Météo-France stations of the territory · {fwo.method}")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Day", fwo.date)
c2.metric("FWI, median of stations", style.fmt_number(fwo.core.core_median_fwi),
          help=f"EFFIS class: {style.FIRE_CLASS_LABELS.get(fwo.core.danger_class, '-')}")
c3.metric("FWI, highest station", style.fmt_number(fwo.core.core_max_fwi))
level = fwo.core.official_level
c4.metric("Météo des forêts", style.MDF_LABELS.get(level, "out of season") if level else "out of season",
          help="Official level for this day, issued at 17:00 the day before (June to the autumn)")
st.html(style.fire_class_legend(fwo.core.danger_class))

series = pd.DataFrame([d.model_dump() for d in fwo.series])
if len(series):
    long = series.melt(id_vars="date", value_vars=["core_median_fwi", "core_max_fwi"], var_name="what", value_name="FWI")
    long["what"] = long["what"].map({"core_median_fwi": "median of stations", "core_max_fwi": "highest station"})
    lines = alt.Chart(long).mark_line().encode(x=alt.X("date:T", title=None), y=alt.Y("FWI:Q"),
                                                color=alt.Color("what:N", title=None))
    bounds = alt.Chart(pd.DataFrame({"y": [5.2, 11.2, 21.3, 38.0, 50.0]})).mark_rule(strokeDash=[3, 3], opacity=0.4) \
        .encode(y="y:Q")
    st.altair_chart(lines + bounds, key="fw-series")
    lv = series.dropna(subset=["official_level"])
    if len(lv):
        st.altair_chart(alt.Chart(lv).mark_tick(thickness=3).encode(
            x=alt.X("date:T", title=None), y=alt.Y("official_level:O", title="Météo des forêts", sort="descending"),
            color=alt.Color("official_level:O", legend=None,
                            scale=alt.Scale(domain=[1, 2, 3, 4], range=[style.rgb_hex(c) for c in style.MDF_COLORS]))),
            key="fw-levels")

st.subheader("Stations")
stations = pd.DataFrame([s.model_dump() for s in fwo.stations])
map_view(ctx, "fireweather", default=("communes",), extra_layers=[station_layer("fw-stations", stations)],
         extra_legend=style.fire_class_legend(None))
st.dataframe(stations.drop(columns=["lon", "lat", "station_id"]), hide_index=True)

if fwo.official_check:
    chk = fwo.official_check[0]
    st.subheader("Against the official levels")
    if "by_level" in chk:
        st.caption(f"Département {chk['departement']}, {chk['days']} days since 2024: rank correlation "
                   f"{chk['spearman_level_vs_core_median_fwi']} between the level issued the evening before and the "
                   "median FWI of the stations on the day.")
        st.dataframe(pd.DataFrame([{"level": style.MDF_LABELS.get(int(k), k), **v}
                                   for k, v in chk["by_level"].items()]), hide_index=True)

st.subheader("Past fires")
try:
    ev = call("hazards.fire_event_weather", {"territory": territory}, opctx).output
except FileNotFoundError:
    st.caption("No wildfire catalogue linked to the stations yet (`resilink etl stage fire_weather.events`).")
else:
    s = ev.summary
    st.caption(f"{s.get('linked')} fires mapped by EFFIS since 2016, each with the fire weather of its start day at "
               f"the nearest station (median {s.get('median_distance_km')} km). Median FWI on start days "
               f"{s.get('fwi_on_start_day_median')}, against {s.get('summer_fwi_median_core_stations')} on an ordinary "
               "summer day at the territory's stations. EFFIS start dates may precede ignition (A-FIRE-02).")
    st.dataframe(pd.DataFrame([e.model_dump() for e in ev.events]), hide_index=True)
