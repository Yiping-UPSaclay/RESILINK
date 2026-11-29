"""Risk (blueprint §8, ADR-0009): the results of the context run - expected annual loss, loss exceedance per
scenario, all metrics - and P(disruption) per 200 m cell on the lab map. Run results are internal on real
territories. Every value shown is read from the stored results (invariant I1).

A run over an event catalogue (e.g. past wildfires, A-RISK-03) has many events of one return period each: the page
then plots how often an event costs at least a given loss (events a year, from their rates) instead of one curve per
scenario, and the map shows the chosen event's burnt area."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from lib import style
from lib.context import get_context
from lib.mapview import map_view
from resilink.experiments.runner import get_release
from resilink.io.results import ResultsStore

ctx = get_context()
st.title("Risk")
if ctx.run_id is None:
    st.info("No run on this release yet. Run `uv run resilink demo` (synthetic) or an experiment config "
            "(`uv run resilink run configs/experiments/<name>.yaml`), or submit one from the Ops console.")
    st.stop()
if ctx.real_territory and not ctx.allows("internal"):
    st.warning("Run results are internal on real territories: raise your clearance to see them.")
    st.stop()
store = ResultsStore()
manifest = store.manifest(ctx.run_id)
metrics = store.read(ctx.run_id, "metrics")
st.caption(f"run `{ctx.run_id}` · {manifest['config']['experiment']} · {manifest['cascade_simulations']:,} simulated "
           f"worlds · seed entropy {manifest['seed_entropy']} · {style.TIER_BADGES.get(manifest['tier'], manifest['tier'])}")

eal = metrics[(metrics.metric == "eal")].set_index("sector")
cols = st.columns(max(len(eal), 1))
for c, (sector, row) in zip(cols, eal.iterrows(), strict=False):
    c.metric(f"EAL · {sector}", style.fmt_number(row.value),
             help=f"Expected annual loss, people-hours a year; 5-95 %: {style.fmt_band(row.value, row.p05, row.p95)}")




@st.cache_data(show_spinner=False)
def event_table(release_id: str, scenario_ids: tuple[str, ...]) -> pd.DataFrame:
    """The run's scenarios that are events of a catalogue, with their rate, place and season (empty otherwise)."""
    hz = get_release(release_id).read("hazard_scenarios")
    if "set_kind" not in hz.columns:
        return pd.DataFrame()
    ev = hz[hz["scenario_id"].isin(scenario_ids) & (hz["set_kind"] == "event_catalogue")]
    cols = [c for c in ("scenario_id", "hazard", "annual_rate", "commune", "season") if c in ev.columns]
    return ev[cols].reset_index(drop=True)


run_scenarios = tuple(sorted(metrics.loc[metrics.metric == "mean_loss", "scenario_id"].unique()))
events = event_table(ctx.release_id, run_scenarios)
rate_scale = float(manifest["config"]["components"]["hazard"].get("params", {}).get("rate_scale", 1.0) or 1.0)
losses = store.read(ctx.run_id, "sample_losses")
sector = st.radio("Sector", ["all", "elec", "gas", "telecom"], horizontal=True, key="risk-sector")
lf = (losses.groupby(["scenario_id", "o", "i"], as_index=False)[["loss_total", "loss_direct"]].sum()
      if sector == "all" else losses[losses.sector == sector])
lf = lf.sort_values("loss_total", ascending=False).copy()
lf["exceedance"] = lf.groupby("scenario_id").cumcount().add(1) / lf.groupby("scenario_id")["loss_total"].transform("size")
if len(events):
    ml = metrics[(metrics.metric == "mean_loss") & (metrics.sector == sector)][["scenario_id", "value"]]
    ml = ml.merge(events, on="scenario_id").sort_values("value", ascending=False)
    ml["rate_at_least"] = ml["annual_rate"].cumsum() * rate_scale
    st.caption(f"{len(ml)} events of a catalogue, each recurring at its annual rate; the expected annual loss is the "
               "sum of rate x mean loss (A-RISK-03). Each point is one event (its mean loss).")
    st.altair_chart(alt.Chart(ml[ml["value"] > 0]).mark_line(interpolate="step-after", point=True).encode(
        x=alt.X("value", title="people-hours lost by one event (mean)"),
        y=alt.Y("rate_at_least", title="events a year costing at least x"),
        tooltip=[c for c in ("scenario_id", "commune", "season", "value") if c in ml.columns]), key="exceed-events")
    top = ml["scenario_id"].head(5).tolist()
    st.caption("Spread of the loss of the five costliest events, given the event:")
    lf = lf[lf["scenario_id"].isin(top)]
st.altair_chart(alt.Chart(lf).mark_line().encode(
    x=alt.X("loss_total", title="people-hours lost (given the event)"),
    y=alt.Y("exceedance", title="P(loss > x | event)"), color="scenario_id"), key="exceed")

st.dataframe(metrics[metrics.sector == sector].drop(columns=["sector"]), hide_index=True)

st.subheader("Disruption map")
map_sector = sector if sector != "all" else "elec"
if len(events):  # costliest first, named by place and season
    scenarios = ml["scenario_id"].tolist()
    where = {r.scenario_id: f"{r.scenario_id} · {getattr(r, 'commune', '')} {getattr(r, 'season', '')}".strip()
             for r in events.itertuples()}
    scenario = st.selectbox("Event", scenarios, key="risk-scenario", format_func=lambda s: where.get(s, s))
else:
    scenarios = list(run_scenarios)
    scenario = st.selectbox("Scenario", scenarios, key="risk-scenario")


@st.cache_data(show_spinner=False)
def disruption(run_id: str, scenario_id: str, sector_id: str):
    cs = ResultsStore().read(run_id, "cell_stats")
    cs = cs[(cs["scenario_id"] == scenario_id) & (cs["sector"] == sector_id)]
    return cs.set_index("cell_id")["p_disruption"]


label = f"P(disruption) · {map_sector} · {scenario}"
hazard_layer = "fire" if len(events) and set(events["hazard"]) == {"wildfire"} else "flood"
map_view(ctx, "risk", default=("communes", hazard_layer, "results"), scenario=scenario,
         results=disruption(ctx.run_id, scenario, map_sector), results_label=label)
