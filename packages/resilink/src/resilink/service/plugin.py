"""Plugin registration of the built-in service model ``connectivity``."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from resilink.plugin_api import Applicability, ModelCard, ModelPlugin, SetupContext
from resilink.service.connectivity import ConnectivityService


class ConnectivityParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # meshed_optimistic: any path to a source serves (A-TOPO-01, open data). as_operated: links marked
    # normally_open (operator data, elec pack 0.3) never conduct; unknown states count as closed.
    topology_mode: Literal["meshed_optimistic", "as_operated"] = "meshed_optimistic"


def _factory(params: ConnectivityParams, setup: SetupContext) -> ConnectivityService:
    return ConnectivityService(setup.net, params.topology_mode)


connectivity = ModelPlugin(
    card=ModelCard(
        id="connectivity", version="1.1.0", slot="service",
        summary="A node is served when it works and is connected, through working assets, to a working source of "
                "its own system (all-or-nothing service). Topology meshed-optimistic by default; as_operated keeps "
                "normally-open links open when operator data gives switch states. The default service model; "
                "flow models such as DC-OPF replace it for a subsystem when line data exists.",
        authors=("RESILINK core team",), licence="Apache-2.0", maturity="experimental",
        assumptions=("A-TOPO-01",), applies_to=Applicability(time_scale="both")),
    params=ConnectivityParams, factory=_factory,
)
