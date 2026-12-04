"""Search, open, follow links and trace lineage over the ontology's objects (ADR-0010 rules 1-2).

One :class:`ObjectService` per call, for one clearance. It refuses a type above the clearance
(:class:`ObjectAccessDenied`) and drops rows whose own tier is above it. Objects carry no restricted results
(ADR-0005): no object type is bound to asset-level vulnerability tables.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

from resilink.objects.data import dependency_frame, frame
from resilink.objects.model import LinkType, Ontology, load_ontology

TIERS = {"public": 0, "internal": 1, "restricted": 2}
SUMMARY_PROPERTIES = 6
Direction = Literal["forward", "reverse"]


class ObjectAccessDenied(PermissionError):
    """The object type, in this release, needs a higher clearance."""


@dataclass(frozen=True)
class Ref:
    type: str
    id: str
    release: str | None = None

    @property
    def node(self) -> str:
        return f"{self.type}:{self.release or ''}:{self.id}"


def clean(v: Any) -> Any:
    """A value as JSON: numpy scalars as Python, NaN as None, lists kept."""
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, np.ndarray):
        return [clean(x) for x in v.tolist()]
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    if v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    return v


def as_text(s: pd.Series) -> pd.Series:
    """Values compared as text, the same way for filters and facets (missing values are empty)."""
    if s.dtype == object:  # lists, mixed values: one by one
        return s.map(lambda x: "" if clean(x) is None else str(clean(x)))
    return s.astype(str).where(s.notna(), "")


class ObjectService:
    def __init__(self, root: Path | None = None, clearance: str = "public", ontology: Ontology | None = None,
                 context_release: str | None = None) -> None:
        self.root = root
        self.clearance = clearance
        self.context_release = context_release  # for links from an unscoped object to release-scoped ones
        self.onto = ontology or load_ontology()
        self._frames: dict[tuple[str, str | None], pd.DataFrame] = {}

    # ---------------------------------------------------------------------------------------------- frames
    def frame(self, type_id: str, release: str | None) -> pd.DataFrame:
        t = self.onto.type(type_id)
        release = release if t.scope == "release" else None
        key = (type_id, release)
        if key not in self._frames:
            from resilink.objects.data import scoped_tier

            need = scoped_tier(t, release)
            if TIERS[self.clearance] < TIERS[need]:
                where = f" of {release}" if release else ""
                raise ObjectAccessDenied(f"{t.label} objects{where} need '{need}' clearance (you have "
                                         f"'{self.clearance}')")
            df = frame(t, release, self.root)
            if t.row_tier:
                df = df[df["tier"].map(lambda x: TIERS.get(str(x), 2)) <= TIERS[self.clearance]]
            self._frames[key] = df.reset_index(drop=True)
        return self._frames[key]

    def _brief(self, type_id: str, df: pd.DataFrame, release: str | None, extra: list[str] | None = None,
               geometry: bool = False) -> list[dict[str, Any]]:
        t = self.onto.type(type_id)
        props = [p for p in t.properties if p != t.title][:SUMMARY_PROPERTIES]
        out = []
        for rec in df.to_dict("records"):
            item = {"type": type_id, "id": rec["id"], "title": rec["title"],
                    "release": release if t.scope == "release" else None,
                    "summary": {p: clean(rec.get(p)) for p in props}}
            for e in extra or []:
                item[e] = clean(rec.get(e))
            if geometry and t.geometry and "lon" in rec:
                item["lon"], item["lat"] = clean(rec.get("lon")), clean(rec.get("lat"))
            out.append(item)
        return out

    # ---------------------------------------------------------------------------------------------- search
    def search(self, type_id: str, release: str | None = None, query: str = "",
               filters: dict[str, list[str]] | None = None, limit: int = 50, offset: int = 0,
               with_geometry: bool = False) -> dict[str, Any]:
        t = self.onto.type(type_id)
        df = self.frame(type_id, release)
        if query:
            cols = [c for c in (["id", *t.search] if t.search else ["id", "title"]) if c in df.columns]
            hit = np.zeros(len(df), dtype=bool)
            for c in cols:
                hit |= as_text(df[c]).str.contains(query, case=False, regex=False).to_numpy()
            df = df[hit]
        for prop, values in (filters or {}).items():
            if prop not in t.filters:
                raise ValueError(f"{t.label} objects are filtered on {t.filters}, not {prop!r}")
            if values:
                df = df[as_text(df[prop]).isin([str(v) for v in values])]
        facets = {p: [{"value": v, "count": int(n)} for v, n in as_text(df[p]).value_counts().head(15).items()]
                  for p in t.filters}
        page = df.iloc[offset:offset + limit]
        return {"type": type_id, "release": release if t.scope == "release" else None, "total": len(df),
                "objects": self._brief(type_id, page, release, geometry=with_geometry), "facets": facets}

    # ---------------------------------------------------------------------------------------------- one object
    def row(self, ref: Ref) -> dict[str, Any]:
        df = self.frame(ref.type, ref.release)
        hit = df[df["id"] == str(ref.id)]
        if hit.empty:
            where = f" in {ref.release}" if ref.release else ""
            raise KeyError(f"no {self.onto.type(ref.type).label.lower()} {ref.id!r}{where}")
        return hit.iloc[0].to_dict()

    def get(self, ref: Ref, sample: int = 5) -> dict[str, Any]:
        t = self.onto.type(ref.type)
        ref = Ref(ref.type, str(ref.id), ref.release if t.scope == "release" else None)
        rec = self.row(ref)
        links = []
        for lt, direction in self.onto.links_of(ref.type):
            target_type = lt.target if direction == "forward" else lt.source
            entry = {"link": lt.id, "direction": direction,
                     "label": lt.label if direction == "forward" else lt.reverse_label,
                     "target_type": target_type, "target_label": self.onto.type(target_type).label,
                     "lineage": lt.lineage}
            try:
                tgt_type, tgt_release, df = self._resolve(lt, direction, ref, rec)
                entry.update(count=len(df), release=tgt_release,
                             sample=self._brief(tgt_type, df.head(sample), tgt_release))
            except ObjectAccessDenied as exc:
                entry.update(count=None, hidden=str(exc), sample=[])
            except ValueError as exc:  # a link into release-scoped objects with no release in context
                entry.update(count=None, hidden=str(exc), sample=[])
            links.append(entry)
        geo = {"lon": clean(rec.get("lon")), "lat": clean(rec.get("lat"))} if t.geometry and "lon" in rec else None
        return {"type": ref.type, "label": t.label, "id": ref.id, "release": ref.release, "title": rec["title"],
                "tier": rec["tier"], "description": t.description,
                "properties": {p: clean(rec.get(p)) for p in t.properties}, "geometry": geo, "links": links}

    def links(self, ref: Ref, link_id: str, direction: Direction = "forward", limit: int = 50,
              offset: int = 0) -> dict[str, Any]:
        lt = self.onto.link(link_id)
        t = self.onto.type(ref.type)
        ref = Ref(ref.type, str(ref.id), ref.release if t.scope == "release" else None)
        if (direction == "forward" and lt.source != ref.type) or (direction == "reverse" and lt.target != ref.type):
            raise ValueError(f"link {link_id} {direction} does not start from a {t.label.lower()}")
        tgt_type, tgt_release, df = self._resolve(lt, direction, ref, self.row(ref))
        extra = [c for c in ("p", "rule_id", "mechanism", "distance_m", "role") if c in df.columns]
        return {"link": link_id, "direction": direction,
                "label": lt.label if direction == "forward" else lt.reverse_label, "target_type": tgt_type,
                "release": tgt_release, "total": len(df),
                "objects": self._brief(tgt_type, df.iloc[offset:offset + limit], tgt_release, extra, geometry=True)}

    # ---------------------------------------------------------------------------------------------- link resolution
    def _resolve(self, lt: LinkType, direction: Direction, ref: Ref,
                 rec: dict[str, Any]) -> tuple[str, str | None, pd.DataFrame]:
        """The objects at the other end of ``lt`` from ``ref``: (their type, their release, their rows)."""
        other = lt.target if direction == "forward" else lt.source
        other_t = self.onto.type(other)
        rel = (ref.release or self.context_release) if other_t.scope == "release" else None
        if lt.resolver == "scope_release":
            if direction == "forward":
                return other, None, self._ids(self.frame(other, None), [str(ref.release)])
            return other, ref.id, self.frame(other, ref.id)
        if lt.resolver == "dependency_candidates":
            return other, rel, self._dependencies(ref, direction)
        if lt.resolver == "rules_of_class":
            return other, rel, self._rules_of_class(ref, rec, direction)
        prop = str(lt.key or lt.keys)
        if direction == "forward":
            value = rec.get(prop)
            keys = [str(x) for x in (clean(value) or [])] if lt.keys else ([] if clean(value) is None else [str(value)])
            return other, rel, self._ids(self.frame(other, rel), keys)
        src = self.frame(other, rel)
        if lt.keys:
            mask = src[prop].map(lambda xs: str(ref.id) in [str(x) for x in (clean(xs) or [])])
        else:
            mask = as_text(src[prop]) == str(ref.id)
        return other, rel, src[mask.to_numpy(dtype=bool)]

    @staticmethod
    def _ids(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
        order = {k: i for i, k in enumerate(keys)}
        hit = df[df["id"].isin(order)]
        return hit.iloc[np.argsort(hit["id"].map(order).to_numpy(), kind="stable")]

    def _dependencies(self, ref: Ref, direction: Direction) -> pd.DataFrame:
        if not ref.release:
            raise ValueError("dependencies are inferred within a release: give one")
        assets = self.frame("asset", ref.release)
        dep = dependency_frame(ref.release, str(self.root) if self.root else "")
        mine, other = ("dependent_rid", "supporter_rid") if direction == "forward" else ("supporter_rid", "dependent_rid")
        sel = dep[dep[mine] == ref.id].sort_values("p", ascending=False)
        edges = sel[[other, "p", "rule_id", "mechanism", "distance_m"]].rename(columns={other: "id"})
        return edges.merge(assets, on="id", how="inner")

    def _rules_of_class(self, ref: Ref, rec: dict[str, Any], direction: Direction) -> pd.DataFrame:
        if direction == "forward":
            qualified = f"{rec.get('layer')}.{rec.get('class')}"
            rules = self.frame("rule", None)
            hit = rules[(rules["dependent"] == qualified) | (rules["supporter"] == qualified)].copy()
            hit["role"] = np.where(hit["dependent"] == qualified, "dependent", "supporter")
            return hit
        release = ref.release or self.context_release
        if not release:
            raise ValueError("a rule applies to the assets of a release: give one")
        assets = self.frame("asset", release)
        qualified = assets["layer"].astype(str) + "." + assets["class"].astype(str)
        hit = assets[(qualified == rec.get("dependent")) | (qualified == rec.get("supporter"))].copy()
        hit["role"] = np.where(qualified[hit.index] == rec.get("dependent"), "dependent", "supporter")
        return hit

    # ---------------------------------------------------------------------------------------------- lineage
    def lineage(self, ref: Ref, depth: int = 3, max_per_link: int = 12) -> dict[str, Any]:
        """Upstream (what the object derives from) and downstream (what derives from it) along lineage links."""
        t = self.onto.type(ref.type)
        root = Ref(ref.type, str(ref.id), ref.release if t.scope == "release" else None)
        rec = self.row(root)
        nodes: dict[str, dict[str, Any]] = {root.node: {"node": root.node, "type": root.type, "id": root.id,
                                                       "release": root.release, "title": rec["title"],
                                                       "label": t.label, "side": "root"}}
        edges: list[dict[str, Any]] = []
        for side, direction in (("upstream", "forward"), ("downstream", "reverse")):
            queue = deque([(root, 0)])
            while queue:
                cur, d = queue.popleft()
                if d >= depth:
                    continue
                cur_rec = rec if cur == root else self.row(cur)
                for lt, dirn in self.onto.links_of(cur.type):
                    if not lt.lineage or dirn != direction:
                        continue
                    try:
                        tgt_type, tgt_release, df = self._resolve(lt, dirn, cur, cur_rec)
                    except ObjectAccessDenied:
                        continue
                    for item in df.head(max_per_link).to_dict("records"):
                        nxt = Ref(tgt_type, str(item["id"]), tgt_release)
                        if nxt.node not in nodes:
                            nodes[nxt.node] = {"node": nxt.node, "type": tgt_type, "id": nxt.id,
                                               "release": tgt_release, "title": str(item["title"]),
                                               "label": self.onto.type(tgt_type).label, "side": side}
                            queue.append((nxt, d + 1))
                        a, b = (cur.node, nxt.node) if direction == "forward" else (nxt.node, cur.node)
                        edges.append({"from": a, "to": b, "label": lt.label})
                    if len(df) > max_per_link:
                        more = f"more:{cur.node}:{lt.id}"
                        nodes[more] = {"node": more, "type": tgt_type, "id": None, "release": tgt_release,
                                       "title": f"+{len(df) - max_per_link} more", "label": self.onto.type(tgt_type).label,
                                       "side": side, "more": int(len(df) - max_per_link)}
                        a, b = (cur.node, more) if direction == "forward" else (more, cur.node)
                        edges.append({"from": a, "to": b, "label": lt.label})
        unique = list({(e["from"], e["to"], e["label"]): e for e in edges}.values())
        return {"root": root.node, "nodes": list(nodes.values()), "edges": unique}
