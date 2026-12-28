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

from resilink.experiments.dependency_sources import get_source
from resilink.objects.data import EXTENT, dependency_frame, fold, frame, matches
from resilink.objects.model import LinkType, ObjectType, Ontology, load_ontology

TIERS = {"public": 0, "internal": 1, "restricted": 2}
SUMMARY_PROPERTIES = 6
FACET_VALUES = 15  # values listed per filter; a filter with no more than that always lists them all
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
    if s.dtype == object and pd.api.types.infer_dtype(s, skipna=True) == "string":
        return s.where(s.notna(), "")
    if s.dtype == object:  # lists, mixed values: one by one
        return s.map(lambda x: "" if clean(x) is None else str(clean(x)))
    if s.dtype.kind == "f" and (s.dropna() % 1 == 0).all():  # years, with some missing: '2026', not '2026.0'
        s = s.astype("Int64")
    return s.astype(str).where(s.notna(), "")


def _link_values(df: pd.DataFrame) -> list[str]:
    """What a link itself carries, beside the object at its other end (a dependency's probability, rule, distance)."""
    return [c for c in ("p", "basis", "rule_id", "mechanism", "distance_m", "role") if c in df.columns]


class ObjectService:
    def __init__(self, root: Path | None = None, clearance: str = "public", ontology: Ontology | None = None,
                 context_release: str | None = None, dependencies: str | None = None) -> None:
        self.root = root
        self.clearance = clearance
        self.context_release = context_release  # for links from an unscoped object to release-scoped ones
        self.dependencies = dependencies  # the dependency source of the links between systems; None: the default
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
        t, df = self._select(type_id, release, query, filters)
        facets = self._facets(t, release, query, filters or {})
        page = df.iloc[offset:offset + limit]
        return {"type": type_id, "release": release if t.scope == "release" else None, "total": len(df),
                "objects": self._brief(type_id, page, release, geometry=with_geometry), "facets": facets}

    def _facets(self, t: ObjectType, release: str | None, query: str,
                filters: dict[str, list[str]]) -> dict[str, list[dict[str, Any]]]:
        """For each filter its values, most frequent first, with how many objects each would give: the words and the
        *other* filters apply, not its own, so that choosing 'Electricity' leaves 'Gas' there to choose as well. A
        short list keeps the values that would give none; a chosen value is always listed."""
        every = {p: as_text(self.frame(t.id, release)[p]) for p in t.filters}
        _, found = self._select(t.id, release, query, None)
        text = {p: every[p].loc[found.index] for p in t.filters}
        keeps = {p: text[p].isin([str(v) for v in values]) for p, values in filters.items() if values}
        out = {}
        for p in t.filters:
            others = np.ones(len(found), dtype=bool)
            for q, keep in keeps.items():
                if q != p:
                    others &= keep.to_numpy(dtype=bool)
            counts = text[p][others].value_counts()
            known = every[p].value_counts().index
            short = known if len(known) <= FACET_VALUES else []
            listed = list(dict.fromkeys([*counts.index[:FACET_VALUES], *map(str, filters.get(p, [])), *short]))
            out[p] = [{"value": v, "count": int(counts.get(v, 0))} for v in listed]
        return out

    def _select(self, type_id: str, release: str | None, query: str,
                filters: dict[str, list[str]] | None) -> tuple[ObjectType, pd.DataFrame]:
        """The objects of a type that match every word of the query and every filter."""
        t = self.onto.type(type_id)
        df = self.frame(type_id, release)
        if query.strip():
            df = df[matches(df, t, query, None if t.row_tier else release, self.root)]
        for prop, values in (filters or {}).items():
            if prop not in t.filters:
                raise ValueError(f"{t.label} objects are filtered on {t.filters}, not {prop!r}")
            if values:
                df = df[as_text(df[prop]).isin([str(v) for v in values])]
        return t, df

    def positions(self, type_id: str, release: str | None = None, query: str = "",
                  filters: dict[str, list[str]] | None = None, limit: int = 5000) -> dict[str, Any]:
        """Where the objects of a set are, for a map: columns of the same length, and the bounds of the set
        (of the study area when nothing narrows it: networks reach far beyond it).
        Above ``limit`` objects, an even sample of the set: the first ones would all lie in one corner."""
        t, df = self._select(type_id, release, query, filters)
        if not t.geometry:
            raise ValueError(f"{t.label} objects have no position")
        placed = df[df["lon"].notna() & df["lat"].notna()] if "lon" in df.columns else df.iloc[:0]
        page = placed.iloc[np.linspace(0, len(placed) - 1, limit).astype(int)] if len(placed) > limit else placed
        core = placed[placed["in_core"].eq(True)] if "in_core" in placed and not query and not filters else placed
        framed = core if len(core) else placed
        edges = EXTENT if "west" in framed.columns else ["lon", "lat", "lon", "lat"]
        bounds = [float(f(framed[c])) for f, c in zip((min, min, max, max), edges, strict=True)] if len(framed) else None
        coloured = next((c for c in ("layer", "hazard") if c in page.columns), None)
        group = as_text(page[coloured]).tolist() if coloured else [""] * len(page)
        return {"type": type_id, "release": release, "total": len(df), "shown": len(page), "bounds": bounds,
                "ids": page["id"].tolist(), "titles": page["title"].tolist(), "groups": group,
                "lon": page["lon"].tolist() if len(page) else [], "lat": page["lat"].tolist() if len(page) else []}

    def find(self, query: str, release: str | None = None, per_type: int = 5) -> list[dict[str, Any]]:
        """The best matches of every type at once. Types above the clearance, or needing a release, are left out."""
        groups = []
        words = fold(query)
        for t in self.onto.types.values():
            try:
                _, df = self._select(t.id, release, query, None)
            except (ObjectAccessDenied, ValueError):
                continue
            if not len(df) or not words.strip():
                continue
            title = df["title"].head(20_000).map(fold)
            rank = np.where(title == words, 0, np.where(title.str.startswith(words), 1, 2))
            best = df.head(20_000).iloc[np.argsort(rank, kind="stable")[:per_type]]
            groups.append({"type": t.id, "label": t.label, "total": len(df),
                           "objects": self._brief(t.id, best, release)})
        return groups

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
                             sample=self._brief(tgt_type, df.head(sample), tgt_release, _link_values(df)))
            except ObjectAccessDenied as exc:
                entry.update(count=None, hidden=str(exc), sample=[])
            except ValueError as exc:  # a link into release-scoped objects with no release in context
                entry.update(count=None, hidden=str(exc), sample=[])
            links.append(entry)
        geo = {"lon": clean(rec.get("lon")), "lat": clean(rec.get("lat"))} if t.geometry and "lon" in rec else None
        if geo and clean(rec.get("west")) is not None:
            geo["bounds"] = [clean(rec[c]) for c in EXTENT]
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
        return {"link": link_id, "direction": direction,
                "label": lt.label if direction == "forward" else lt.reverse_label, "target_type": tgt_type,
                "release": tgt_release, "total": len(df),
                "objects": self._brief(tgt_type, df.iloc[offset:offset + limit], tgt_release, _link_values(df),
                                       geometry=True)}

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
        source = get_source(self.dependencies, self.root)
        if TIERS[self.clearance] < TIERS[source.tier]:
            raise ObjectAccessDenied(f"the links of '{source.id}' need '{source.tier}' clearance (you have '{self.clearance}')")
        dep = dependency_frame(ref.release, str(self.root) if self.root else "", source.id)
        mine, other = ("dependent_rid", "supporter_rid") if direction == "forward" else ("supporter_rid", "dependent_rid")
        sel = dep[dep[mine] == ref.id].sort_values("p", ascending=False)
        values = [c for c in ("p", "basis", "rule_id", "mechanism", "distance_m") if c in sel.columns]
        edges = sel[[other, *values]].rename(columns={other: "id"})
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
