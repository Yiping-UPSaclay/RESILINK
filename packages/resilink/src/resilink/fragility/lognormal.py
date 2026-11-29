"""Library of fragility curves per asset class (built-in model ``lognormal_library``). Families:

* ``lognormal``: P(fail | IM) = Phi(ln(IM / median) / beta), e.g. flood depth;
* ``constant``: P(fail) = p wherever the intensity is positive, e.g. an asset inside a wildfire's burnt area;
* ``per_km``: P(fail) = 1 - exp(-rate_per_km x IM), IM being km of line exposed, e.g. a power line crossing a burnt
  area (independent failures along the line).

A library serves one hazard (``hazard``, flood unless stated); a curve may name another.

Plugin module: imports only ``resilink.plugin_api`` from the core (ADR-0008, import contract).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator
from scipy.special import ndtr

from resilink.plugin_api import DamageState, NetworkView


class FragilityCurve(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_class: str
    hazard: str | None = None  # None: the library's hazard
    im_type: str = "depth_m"
    family: Literal["lognormal", "constant", "per_km"] = "lognormal"
    median: float | None = Field(None, gt=0)  # lognormal
    beta: float | None = Field(None, gt=0)  # lognormal
    p: float | None = Field(None, ge=0, le=1)  # constant: P(fail) wherever the intensity is positive
    rate_per_km: float | None = Field(None, gt=0)  # per_km: failures per km of exposed line
    assumption_id: str
    grade: Literal["A", "B", "C"] = "C"
    evidence_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _family_params(self) -> FragilityCurve:
        need = {"lognormal": ("median", "beta"), "constant": ("p",), "per_km": ("rate_per_km",)}[self.family]
        missing = [k for k in need if getattr(self, k) is None]
        if missing:
            raise ValueError(f"{self.asset_class}: a {self.family} curve needs {missing}")
        return self


class FragilityLibrary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str
    hazard: str = "flood"  # the hazard the library's curves describe, unless a curve names another
    repair_sigma: float = 0.5  # read by the restoration model since E3 (parameter `sigma` of independent_repair)
    curves: list[FragilityCurve]

    def p_fail(self, classes: np.ndarray, im: np.ndarray, hazard: str | None = None) -> np.ndarray:
        """P(fail) per element; 0 where the intensity is 0 or the class has no curve for the hazard. When two curves
        give a class, the later one applies."""
        hz = hazard or self.hazard
        im = np.asarray(im, dtype=float)
        out = np.zeros(len(classes))
        exposed = im > 0
        for c in self.curves:
            if (c.hazard or self.hazard) != hz:
                continue
            m = exposed & (classes == c.asset_class)
            if not m.any():
                continue
            if c.family == "lognormal":
                out[m] = ndtr(np.log(im[m] / c.median) / c.beta)
            elif c.family == "constant":
                out[m] = c.p
            else:
                out[m] = -np.expm1(-c.rate_per_km * im[m])
        return out


def load_library(path: str | Path) -> FragilityLibrary:
    """Load a fragility library from an already resolved path (the engine resolves configured file references)."""
    return FragilityLibrary.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


class LognormalFragility:
    """Binary damage: an element fails when a uniform draw falls below its failure probability."""

    def __init__(self, library: FragilityLibrary, net: NetworkView) -> None:
        self.library = library
        self.net = net

    def failure_probabilities(self, node_im: np.ndarray, edge_im: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return self.library.p_fail(self.net.cls, node_im), self.library.p_fail(self.net.edge_cls, edge_im)

    def damage(self, rng: np.random.Generator, p_node: np.ndarray, p_edge: np.ndarray) -> DamageState:
        u_n = rng.random(self.net.n)
        u_e = rng.random(self.net.e)
        return DamageState.from_failed(u_n < p_node, u_e < p_edge)
