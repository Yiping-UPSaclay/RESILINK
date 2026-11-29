"""Built-in hazard model ``fire_footprints``: the wildfire event catalogue of a release (roadmap W2).

Each event of the catalogue (``hazard_scenarios`` rows of hazard ``wildfire`` in an ``event_catalogue`` set, e.g. the
EFFIS burnt areas since 2016, A-FIRE-01) is one scenario carrying its own annual rate, so the engine sums rate x loss
(A-RISK-03). Intensity, from the event's burnt area (A-FIRE-02):

* a node inside the burnt area gets 1, a node outside 0;
* a line gets the length it runs inside the burnt area, in km (measured every 10 m, as for floods), so a fragility
  curve per km of line applies.

``rate_scale`` multiplies every rate: 1.63 gives the historical fire regime of Bouches-du-Rhône (A-FIRE-03); the
expected annual loss scales by the same factor.

Plugin module: imports only ``resilink.plugin_api`` from the core (ADR-0008, import contract).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from resilink.hazards.exposure import compute_exposure
from resilink.plugin_api import STANDARD, Applicability, ModelCard, ModelPlugin, ScenarioInfo, SetupContext

HAZARD = "wildfire"


class FireFootprintsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    set_id: str = Field("effis_burnt_areas", description="Event catalogue of the release to use")
    scenarios: list[str] | None = Field(None, description="Events to keep (None: every event of the set)")
    min_area_ha: float = Field(0.0, ge=0, description="Leave out smaller events (their losses are then not counted)")
    rate_scale: float = Field(1.0, gt=0, description="Multiplies every event's rate (A-FIRE-03: 1.63 = historical "
                                                     "regime of Bouches-du-Rhône)")
    skip_edge_classes: list[str] = Field(default_factory=list, description="Links no fire damages (e.g. logical)")


class FireFootprints:
    """Wildfire events of the release; intensity = inside the burnt area (nodes), km inside it (lines)."""

    def __init__(self, params: FireFootprintsParams, setup: SetupContext) -> None:
        table = setup.release.read("hazard_scenarios")
        rid = setup.release.release_id
        if "set_kind" not in table.columns:
            raise ValueError(f"release {rid} has no event catalogue (no set_kind column)")
        table = table[(table["hazard"] == HAZARD) & (table["set_id"] == params.set_id)]
        if not len(table):
            raise ValueError(f"release {rid} has no wildfire events in set {params.set_id!r}")
        if (table["set_kind"] != "event_catalogue").any():
            raise ValueError(f"set {params.set_id!r} of release {rid} is not an event catalogue")
        if params.scenarios:
            unknown = sorted(set(params.scenarios) - set(table["scenario_id"]))
            if unknown:
                raise ValueError(f"not events of set {params.set_id!r} in release {rid}: {unknown}")
            table = table[table["scenario_id"].isin(params.scenarios)]
        if params.min_area_ha:
            table = table[table["area_ha"] >= params.min_area_ha]
        table = table.sort_values("scenario_id")
        self._exposure = compute_exposure(setup.release, table["scenario_id"].tolist(), params.skip_edge_classes)
        self._scenarios = [ScenarioInfo(r.scenario_id, float(r.return_period_y), str(r.set_id),
                                        annual_rate=float(r.annual_rate) * params.rate_scale)
                           for r in table.itertuples()]
        net = setup.net
        by_scenario = dict(tuple(self._exposure.groupby("scenario_id", sort=False)))
        self._intensity: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for s in self._scenarios:
            node_im, edge_im = np.zeros(net.n), np.zeros(net.e)
            ex = by_scenario.get(s.scenario_id)
            if ex is not None:
                nodes = ex[ex["asset_kind"] == "node"]
                edges = ex[ex["asset_kind"] == "edge"]
                node_im[[net.index[r] for r in nodes["asset_rid"]]] = 1.0
                edge_im[[net.edge_index[r] for r in edges["asset_rid"]]] = edges["exposed_length_m"].to_numpy() / 1000.0
            self._intensity[s.scenario_id] = (node_im, edge_im)

    def scenarios(self) -> list[ScenarioInfo]:
        return list(self._scenarios)

    def intensity(self, scenario: ScenarioInfo) -> tuple[np.ndarray, np.ndarray]:
        return self._intensity[scenario.scenario_id]

    def exposure_table(self) -> pd.DataFrame:
        return self._exposure


fire_footprints = ModelPlugin(
    card=ModelCard(
        id="fire_footprints", version="1.0.0", slot="hazard",
        summary="Wildfire events from the release's event catalogue (past fires' burnt areas, each recurring at its "
                "annual rate): a node inside a burnt area is exposed, a line by the km it runs inside. Use it with a "
                "wildfire fragility library; the expected annual loss is the sum of rate x loss over events.",
        authors=("RESILINK core team",), licence="Apache-2.0", maturity="experimental",
        assumptions=("A-FIRE-01", "A-FIRE-02", "A-FIRE-03", "A-RISK-03"),
        applies_to=Applicability(im_types=("burnt", "burnt_length_km"), time_scale="episode"),
        writes=(STANDARD["hazard.intensity"],)),
    params=FireFootprintsParams, factory=FireFootprints,
)
