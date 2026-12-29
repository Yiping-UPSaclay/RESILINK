"""Most affected first (built-in method ``most_affected_first``): the simple plan any other method should beat.

It ranks the assets the hazard may damage by the people-hours their own damage would cost: people served x chance of
failing x usual repair time, summed over the disruptions with their weight in an average year. It looks at each asset
alone, so it misses what a failure does to the others. A big substation that feeds others but serves nobody directly is
never chosen: that is what a better method is for.

Plugin module: imports only ``resilink.plugin_api`` from the core (ADR-0008, import contract).
"""

from __future__ import annotations

import pandas as pd
from pydantic import BaseModel, ConfigDict

from resilink.plugin_api import Action, Case, DataNeed, MethodCard, MethodPlugin, Objective, Plan


class NoSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")


def expected_direct_loss(case: Case) -> pd.Series:
    """People-hours that the damage of each asset alone is expected to cost, by asset."""
    weight = case.table("disruptions").set_index("scenario_id")["weight"]
    weight = weight if weight.notna().all() and weight.sum() > 0 else pd.Series(1.0 / len(weight), index=weight.index)
    failures = case.table("failures")
    chance = (failures["p_fail"] * failures["scenario_id"].map(weight)).groupby(failures["rid"]).sum()
    people = case.table("people").groupby("rid")["people"].sum()
    repair = case.table("nodes").set_index("rid")["repair_median_h"]
    loss = chance.mul(people, fill_value=0.0).mul(repair).dropna()
    return loss[loss > 0]


def solve(case: Case, settings: NoSettings) -> Plan:
    if "protect" not in case.actions:
        raise ValueError("this method only knows how to protect assets, which the study does not allow")
    loss = expected_direct_loss(case).rename("loss").reset_index().rename(columns={"index": "rid"})
    costs = case.table("costs")
    budget = case.limits.budget
    if budget is not None:  # most people-hours for the money first
        price = costs[costs["action"] == "protect"].set_index("class")["cost"]
        loss["cost"] = loss["rid"].map(case.table("nodes").set_index("rid")["class"]).map(price)
        loss = loss.dropna(subset="cost")
        loss["worth"] = loss["loss"] / loss["cost"].clip(lower=1e-12)
    else:
        loss["cost"], loss["worth"] = 0.0, loss["loss"]
    chosen, spent, covered = [], 0.0, 0.0
    for r in loss.sort_values(["worth", "rid"], ascending=[False, True]).itertuples():
        if case.limits.max_actions is not None and len(chosen) >= case.limits.max_actions:
            break
        if budget is not None and spent + r.cost > budget:
            continue
        chosen.append(Action(action="protect", asset=r.rid))
        spent, covered = spent + r.cost, covered + r.loss
    return Plan(actions=tuple(chosen),
                objective=Objective(name="Direct loss avoided, by its own estimate", value=round(covered, 3),
                                    unit="people-hours a year"))


most_affected_first = MethodPlugin(
    card=MethodCard(
        id="most_affected_first", version="1.0.0", title="Most affected first",
        summary="Protects first the assets whose own damage is expected to cost the most people-hours, one by one, "
                "without looking at what depends on them. The simple plan that a better method should beat.",
        authors=("RESILINK core team",), licence="Apache-2.0", maturity="experimental",
        questions=("what_to_protect",), gives="plan", actions=("protect",),
        requires=(
            DataNeed(what="How likely each asset is to fail", table="failures", columns={"p_fail": ""}),
            DataNeed(what="People served by each asset", table="people", columns={"people": "people"}),
            DataNeed(what="Usual repair time of each asset", table="nodes", columns={"repair_median_h": "h"}),
        ),
        equations="Checked on a small case whose best plan is known by hand (tests/unit/test_studies.py)."),
    params=NoSettings, solve=solve,
)
