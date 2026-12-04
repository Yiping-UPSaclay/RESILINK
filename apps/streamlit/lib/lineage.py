"""Lineage graphs as Graphviz DOT (ADR-0010): upstream on the left, the object, downstream on the right."""

from __future__ import annotations

from typing import Any

from lib import style

SIDE_COLORS = {"upstream": (0, 114, 178), "root": (20, 20, 20), "downstream": (0, 158, 115)}


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def dot(nodes: list[dict[str, Any]], edges: list[dict[str, Any]], root: str) -> str:
    """A left-to-right graph: each node shows its kind and title; the object itself in bold."""
    ids = {n["node"]: f"n{i}" for i, n in enumerate(nodes)}
    lines = ["digraph lineage {", "rankdir=LR;", 'node [shape=box, style="rounded", fontname="Helvetica", '
             'fontsize=10];', 'edge [fontname="Helvetica", fontsize=8, color="#888888"];']
    for n in nodes:
        title = (n["title"] or "")[:48]
        color = style.rgb_hex(SIDE_COLORS.get(n.get("side", ""), (120, 120, 120)))
        bold = ', penwidth=2.5, style="rounded,bold"' if n["node"] == root else ""
        lines.append(f'{ids[n["node"]]} [label="{_esc(n["label"])}\n{_esc(title)}", color="{color}"{bold}];')
    for e in edges:
        if e["from"] in ids and e["to"] in ids:
            # drawn from origin to derived, so that the flow reads left to right
            lines.append(f'{ids[e["to"]]} -> {ids[e["from"]]} [label="{_esc(e["label"])}"];')
    lines.append("}")
    return "\n".join(lines)
