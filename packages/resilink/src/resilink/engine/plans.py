"""A plan applied to the simulation (ADR-0014): the same disasters, with what the plan changes.

A plan never changes a random draw: damage, repair times and links are drawn as without it, then the plan's effect is
applied. World ``(s, o, i)`` of a run with a plan and of a run without it is therefore the same disaster, and a plan
that does nothing gives exactly the same results.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np
import pandas as pd

from resilink.engine.compose import LiveModels
from resilink.network.compiled import CompiledNetwork
from resilink.plugin_api import DamageState, DependencyRealisation, Plan


@dataclass(frozen=True)
class ProtectedFragility:
    """A fragility model in which the protected assets and lines are never damaged by the hazard (A-PLAN-01)."""

    model: Any
    nodes: np.ndarray
    edges: np.ndarray

    def failure_probabilities(self, node_im: np.ndarray, edge_im: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        p_node, p_edge = self.model.failure_probabilities(node_im, edge_im)
        return np.where(self.nodes, 0.0, p_node), np.where(self.edges, 0.0, p_edge)

    def damage(self, rng: np.random.Generator, p_node: np.ndarray, p_edge: np.ndarray) -> DamageState:
        ds = self.model.damage(rng, p_node, p_edge)
        return DamageState(np.where(self.nodes, 0, ds.node_ds), np.where(self.edges, 0, ds.edge_ds))


@dataclass(frozen=True)
class BackedUpDependencies:
    """A dependency model in which some assets hold longer without the systems they rely on (A-PLAN-02)."""

    model: Any
    extra_h: np.ndarray  # per node

    def realise(self, rng: np.random.Generator) -> DependencyRealisation:
        d = self.model.realise(rng)
        return replace(d, backup_h=d.backup_h + self.extra_h[d.dep_i])

    def table(self) -> pd.DataFrame | None:
        return self.model.table()


def apply_plan(live: LiveModels, net: CompiledNetwork, plan: Plan) -> LiveModels:
    """The models of an experiment with the plan's actions in place."""
    nodes, edges, extra = np.zeros(net.n, dtype=bool), np.zeros(net.e, dtype=bool), np.zeros(net.n)
    for a in plan.actions:
        if a.asset not in net.index and a.asset not in net.edge_index:
            raise ValueError(f"no asset or line {a.asset!r} in {net.release_id}")
        if a.action == "protect":
            if a.asset in net.index:
                nodes[net.index[a.asset]] = True
            else:
                edges[net.edge_index[a.asset]] = True
        elif a.asset in net.index:
            extra[net.index[a.asset]] += float(a.hours or 0.0)
        else:
            raise ValueError(f"{a.asset} is a line: backup power is for assets")
    return replace(live, fragility=ProtectedFragility(live.fragility, nodes, edges),
                   dependency=BackedUpDependencies(live.dependency, extra))
