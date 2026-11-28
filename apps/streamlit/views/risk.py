"""Risk (blueprint §8, ADR-0009): the results of the context run - expected annual loss, loss exceedance per
scenario, all metrics - and P(disruption) per 200 m cell on the lab map. Run results are internal on real
territories. Every value shown is read from the stored results (invariant I1)."""

from __future__ import annotations

import altair as alt
import streamlit as st

from lib import style
from lib.context import get_context
from lib.mapview import map_view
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

losses = store.read(ctx.run_id, "sample_losses")
sector = st.radio("Sector", ["all", "elec", "gas", "telecom"], horizontal=True, key="risk-sector")
lf = (losses.groupby(["scenario_id", "o", "i"], as_index=False)[["loss_total", "loss_direct"]].sum()
      if sector == "all" else losses[losses.sector == sector])
lf = lf.sort_values("loss_total", ascending=False).copy()
lf["exceedance"] = lf.groupby("scenario_id").cumcount().add(1) / lf.groupby("scenario_id")["loss_total"].transform("size")
st.altair_chart(alt.Chart(lf).mark_line().encode(
    x=alt.X("loss_total", title="people-hours lost (given the event)"),
    y=alt.Y("exceedance", title="P(loss > x | event)"), color="scenario_id"), key="exceed")

st.dataframe(metrics[metrics.sector == sector].drop(columns=["sector"]), hide_index=True)

st.subheader("Disruption map")
scenarios = sorted(metrics.loc[metrics.metric == "mean_loss", "scenario_id"].unique())
map_sector = sector if sector != "all" else "elec"
scenario = st.selectbox("Scenario", scenarios, key="risk-scenario")


@st.cache_data(show_spinner=False)
def disruption(run_id: str, scenario_id: str, sector_id: str):
    cs = ResultsStore().read(run_id, "cell_stats")
    cs = cs[(cs["scenario_id"] == scenario_id) & (cs["sector"] == sector_id)]
    return cs.set_index("cell_id")["p_disruption"]


label = f"P(disruption) · {map_sector} · {scenario}"
map_view(ctx, "risk", default=("communes", "flood", "results"), scenario=scenario,
         results=disruption(ctx.run_id, scenario, map_sector), results_label=label)
