"""Cross-infrastructure dependency models (blueprint §5, §6.3): rules + probabilistic inference + sampling."""

from resilink.dependencies.links import KnownLink, KnownLinks, KnownLinkSet, load_links
from resilink.dependencies.model import (
    DependencyRule,
    DependencyRules,
    DependencySet,
    infer_proximity_softmax,
    load_rules,
)
from resilink.plugin_api import DependencyRealisation

__all__ = [
    "DependencyRealisation",
    "DependencyRule",
    "DependencyRules",
    "DependencySet",
    "KnownLink",
    "KnownLinkSet",
    "KnownLinks",
    "infer_proximity_softmax",
    "load_links",
    "load_rules",
]
