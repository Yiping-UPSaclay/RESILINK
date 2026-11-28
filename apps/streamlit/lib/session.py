"""Tiers of the viewer's clearance (UI only); the choice itself is in lib.context."""

from __future__ import annotations

from resilink.domain.vocab import Tier

TIERS = ["public", "internal", "restricted"]


def allowed(tier: str, viewer: str) -> bool:
    return Tier.parse(tier) <= Tier.parse(viewer)
