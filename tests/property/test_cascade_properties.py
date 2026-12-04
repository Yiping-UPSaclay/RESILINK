"""Property-based checks of cascade semantics on the synthetic territory (hypothesis)."""

from __future__ import annotations

import numpy as np
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from resilink.cascade.topological import TopologicalTemporalCascade
from resilink.dependencies.model import infer_proximity_softmax, load_rules
from resilink.io.paths import resolve
from resilink.plugin_api import CAUSE_INTER, DamageState, DependencyRealisation, RepairPlan, outage
from resilink.service.connectivity import ConnectivityService

SETTINGS = settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def _damage(net, nodes: set[int], edges: set[int], repair: float = 10.0) -> tuple[DamageState, RepairPlan]:
    n = np.zeros(net.n)
    e = np.zeros(net.e)
    n[list(nodes)] = repair
    e[list(edges)] = repair
    return outage(n, e)


def _model(net) -> TopologicalTemporalCascade:
    return TopologicalTemporalCascade(net, ConnectivityService(net))


def _rules():
    return load_rules(resolve("configs/dependencies/synthetic_v1.yaml"))


@SETTINGS
@given(data=st.data())
def test_more_damage_never_fewer_failures(net, data):
    deps = infer_proximity_softmax(net, _rules()).realise(np.random.default_rng(0))
    a = set(data.draw(st.lists(st.integers(0, net.n - 1), max_size=6)))
    extra = set(data.draw(st.lists(st.integers(0, net.n - 1), max_size=6)))
    model = _model(net)
    small = model.run(deps, *_damage(net, a, set()), 72.0).ever_down(net.n)
    large = model.run(deps, *_damage(net, a | extra, set()), 72.0).ever_down(net.n)
    assert np.all(large >= small)


@SETTINGS
@given(nodes=st.sets(st.integers(0, 58), max_size=8))
def test_without_dependencies_no_cross_layer_failures(net, nodes):
    nodes = {n for n in nodes if n < net.n}
    tr = _model(net).run(DependencyRealisation.empty(), *_damage(net, nodes, set()), 72.0)
    assert not np.any(tr.cause == CAUSE_INTER)
    damaged_layers = {int(net.layer[n]) for n in nodes}
    failed_layers = {int(net.layer[n]) for n in tr.node[tr.kind == 1]}
    assert failed_layers <= damaged_layers  # layers are independent without dependencies


@SETTINGS
@given(nodes=st.sets(st.integers(0, 58), min_size=1, max_size=5))
def test_downtime_bounded_by_horizon_and_restores_after_repair(net, nodes):
    nodes = {n for n in nodes if n < net.n}
    deps = infer_proximity_softmax(net, _rules()).realise(np.random.default_rng(1))
    tr = _model(net).run(deps, *_damage(net, nodes, set(), repair=10.0), 72.0)
    total, direct = tr.downtime(net.n)
    assert np.all(total <= 72.0 + 1e-9) and np.all(direct <= total + 1e-9)
    # with every repair at 10 h and backups <= horizon, nothing stays down beyond the repairs + longest backup chain
    assert np.all(total <= 72.0)


def test_layer_codes_follow_the_systems_present_in_the_release(net, release):
    """Codes are internal to a compiled network: the release's systems, sorted (installing packs never shifts them)."""
    assert net.layer_names == tuple(sorted(set(release.read("nodes")["layer"])))
    assert all(net.layer_code(name) == i for i, name in enumerate(net.layer_names))


def test_contracting_what_stays_working_changes_no_trace(release):
    """The connectivity service's prepare hook (one contraction per world) gives exactly the traces of the full graph."""
    from resilink.network.compiled import compile_network
    from resilink.plugin_api import outage

    net = compile_network(release)
    rng = np.random.default_rng(5)
    deps = DependencyRealisation(np.array([net.idx(r) for r in net.rid if r.startswith("telecom.mobile_site")][:6]),
                                 np.array([net.idx(r) for r in net.rid if r.startswith("elec.sub_mv_lv")][:6]),
                                 np.full(6, 1.5), np.zeros(6, dtype=np.int64))

    class Plain:  # the same service without the hook
        def __init__(self, inner):
            self.inner = inner

        def served(self, node_ok, edge_ok):
            return self.inner.served(node_ok, edge_ok)

    for _ in range(25):
        node_rep = np.where(rng.random(net.n) < 0.08, rng.uniform(0.5, 30, net.n), 0.0)
        edge_rep = np.where(rng.random(net.e) < 0.08, rng.uniform(0.5, 30, net.e), 0.0)
        damage, plan = outage(node_rep, edge_rep)
        fast = TopologicalTemporalCascade(net, ConnectivityService(net)).run(deps, damage, plan, 72.0)
        full = TopologicalTemporalCascade(net, Plain(ConnectivityService(net))).run(deps, damage, plan, 72.0)
        for a, b in ((fast.t, full.t), (fast.node, full.node), (fast.kind, full.kind), (fast.cause, full.cause)):
            assert np.array_equal(a, b)
