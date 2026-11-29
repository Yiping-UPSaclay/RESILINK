"""Connectivity service (built-in model ``connectivity``): within a system, a node is served when it is working and
connected, through working nodes and links, to a working source of its own system (assumption A-TOPO-01:
meshed-optimistic topology, since open data has no switch states).

``topology="as_operated"`` (OPX) uses the switch states operators publish: links marked ``normally_open`` (pack
attribute, ``net.edge_attr``) never conduct, so a feeder is served only through its normal configuration, without
reconfiguration. Links of unknown state count as closed, so on open data both modes give the same result.

Speed-up for long episodes (D7): ``prepare(fixed_nodes, fixed_edges)`` announces that, until the next ``prepare``,
the marked nodes and edges work in every call (a fixed node may be reported not working only because a previous
call found it unserved). The parts connected through fixed elements are then contracted once into single nodes,
and each call solves connectivity on the much smaller graph of what can change. Results are identical; on
Bouches-du-Rhône a call drops from ~4 ms to a fraction of it when few assets fail.

Plugin module: imports only ``resilink.plugin_api`` from the core (ADR-0008, import contract).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
from scipy.sparse import csgraph

from resilink.plugin_api import NetworkView


def served(net: NetworkView, node_ok: np.ndarray, edge_ok: np.ndarray) -> np.ndarray:
    """A node is served if it is ok and its component (over ok nodes and ok edges) contains an ok source of its
    system. Systems without any source are served whenever the node is ok."""
    m = edge_ok & node_ok[net.edge_src] & node_ok[net.edge_dst]
    ones = np.ones(int(m.sum()), dtype=np.int8)
    a = sp.coo_array((ones, (net.edge_src[m], net.edge_dst[m])), shape=(net.n, net.n)).tocsr()
    _, lab = csgraph.connected_components(a, directed=False)
    has = np.zeros(lab.max() + 1, dtype=bool)
    has[lab[net.is_source & node_ok]] = True
    out = has[lab] & node_ok
    no_src_layer = ~net.layer_has_source[net.layer]
    out[no_src_layer] = node_ok[no_src_layer]
    return out


@dataclass(frozen=True)
class _Quotient:
    group: np.ndarray  # (N,) quotient node of every node
    rep: np.ndarray  # (G,) a member node of every quotient node
    source: np.ndarray  # (G,) the quotient node holds a source
    edge: np.ndarray  # (2Q,) original edge index of each directed entry, sorted by (row, col)
    row: np.ndarray  # (2Q,) entries of the symmetric quotient adjacency
    col: np.ndarray


def _quotient(net: NetworkView, fixed_nodes: np.ndarray, fixed_edges: np.ndarray) -> _Quotient:
    inner = fixed_edges & fixed_nodes[net.edge_src] & fixed_nodes[net.edge_dst]
    g = sp.coo_array((np.ones(int(inner.sum()), dtype=np.int8), (net.edge_src[inner], net.edge_dst[inner])),
                     shape=(net.n, net.n)).tocsr()
    _, lab = csgraph.connected_components(g, directed=False)
    lab = np.where(fixed_nodes, lab, -1)
    _, fixed_group = np.unique(lab[fixed_nodes], return_inverse=True)
    n_fixed = int(fixed_group.max()) + 1 if fixed_nodes.any() else 0
    group = np.empty(net.n, dtype=np.int64)
    group[fixed_nodes] = fixed_group
    group[~fixed_nodes] = n_fixed + np.arange(int((~fixed_nodes).sum()))
    n_groups = n_fixed + int((~fixed_nodes).sum())
    rep = np.empty(n_groups, dtype=np.int64)
    rep[group] = np.arange(net.n)
    source = np.zeros(n_groups, dtype=bool)
    source[group[net.is_source]] = True
    keep = ~inner
    a, b = group[net.edge_src[keep]], group[net.edge_dst[keep]]
    useful = a != b  # an edge inside one contracted part adds nothing
    edge = np.flatnonzero(keep)[useful]
    row, col, edge = np.r_[a[useful], b[useful]], np.r_[b[useful], a[useful]], np.r_[edge, edge]
    order = np.lexsort((col, row))  # symmetric and sorted once, so each call only masks it
    return _Quotient(group=group, rep=rep, source=source, edge=edge[order], row=row[order].astype(np.int32),
                     col=col[order].astype(np.int32))


def closed_links(net: NetworkView, topology: str = "meshed_optimistic") -> np.ndarray | None:
    """Links that may conduct: all of them (None) in the meshed-optimistic topology; in the as-operated topology,
    all but those marked normally open (unknown counts as closed)."""
    if topology == "meshed_optimistic":
        return None
    if topology != "as_operated":
        raise ValueError(f"unknown topology {topology!r}")
    state = getattr(net, "edge_attr", {}).get("normally_open")
    return None if state is None else ~(state == 1.0)


class ConnectivityService:
    def __init__(self, net: NetworkView, topology: str = "meshed_optimistic") -> None:
        self.net = net
        self._q: _Quotient | None = None
        self._no_src_layer = ~net.layer_has_source[net.layer]
        self._closed = closed_links(net, topology)

    def prepare(self, fixed_nodes: np.ndarray | None, fixed_edges: np.ndarray | None) -> None:
        """Contract what stays working until the next call (None, None: back to the full graph)."""
        if fixed_nodes is None or fixed_edges is None:
            self._q = None
            return
        self._q = _quotient(self.net, fixed_nodes, fixed_edges if self._closed is None else fixed_edges & self._closed)

    def served(self, node_ok: np.ndarray, edge_ok: np.ndarray) -> np.ndarray:
        if self._closed is not None:
            edge_ok = edge_ok & self._closed  # a normally-open link never conducts
        q = self._q
        if q is None:
            return served(self.net, node_ok, edge_ok)
        ok = node_ok[q.rep]
        m = edge_ok[q.edge] & ok[q.row] & ok[q.col]
        g = len(q.rep)
        indptr = np.zeros(g + 1, dtype=np.int32)
        np.cumsum(np.bincount(q.row[m], minlength=g), out=indptr[1:])
        adj = sp.csr_array((np.ones(int(m.sum())), q.col[m], indptr), shape=(g, g))
        # symmetric graph: strong components are its connected components, without building a transpose
        _, lab = csgraph.connected_components(adj, directed=True, connection="strong")
        has = np.zeros(lab.max() + 1, dtype=bool)
        has[lab[q.source & ok]] = True
        out = (has[lab] & ok)[q.group] & node_ok
        out[self._no_src_layer] = node_ok[self._no_src_layer]
        return out
