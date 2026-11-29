"""Independent repair (built-in model ``independent_repair``): every damaged element is repaired after a lognormal
time around its class median (system packs, assumption A-REP-01), with no shared crews or spares. An experiment may
replace the median of some classes for its hazard (``median_h``), e.g. a power line switched off while a fire
passes is back in hours, not the days a damaged one takes (A-FIRE-06).

Sprint 0 drew these times inside the fragility step; the draws keep the same order, so results are unchanged.
Plugin module: imports only ``resilink.plugin_api`` from the core.
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from resilink.plugin_api import DamageState, NetworkView, RepairPlan


class IndependentRepair:
    def __init__(self, net: NetworkView, sigma: float, median_h: Mapping[str, float] | None = None) -> None:
        self.net = net
        self.sigma = sigma
        self.node_median = np.array(net.repair_median_h, dtype=float)
        self.edge_median = np.array(net.edge_repair_median_h, dtype=float)
        for cls, hours in sorted((median_h or {}).items()):
            nodes, edges = net.cls == cls, net.edge_cls == cls
            if not (nodes.any() or edges.any()):
                raise ValueError(f"repair median given for class {cls!r}, which the network does not have")
            self.node_median[nodes] = hours
            self.edge_median[edges] = hours

    def plan(self, rng: np.random.Generator, damage: DamageState) -> RepairPlan:
        rep_n = rng.lognormal(np.log(self.node_median), self.sigma)
        rep_e = rng.lognormal(np.log(self.edge_median), self.sigma)
        return RepairPlan(np.where(damage.node_failed, rep_n, 0.0), np.where(damage.edge_failed, rep_e, 0.0))
