"""The ontology's object and link types (ADR-0010), as declared in ``knowledge/ontology.yaml``."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from resilink.io.paths import load_yaml, resolve

ONTOLOGY_FILE = "knowledge/ontology.yaml"
SourceKind = Literal["release_table", "releases", "runs", "benchmark_scores", "data_sources", "documents", "evidence",
                     "dependency_rules", "dependency_sources", "assumptions", "proposals", "questions", "papers",
                     "methods", "studies", "results"]
Resolver = Literal["dependency_candidates", "rules_of_class", "scope_release"]


class SourceBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: SourceKind
    table: str | None = None  # release_table only
    where: dict[str, str] = Field(default_factory=dict)  # release_table only: the rows that are this kind of thing

    @model_validator(mode="after")
    def _table(self) -> SourceBinding:
        if (self.kind == "release_table") != (self.table is not None):
            raise ValueError("a release_table binding names its table, and only it does")
        if self.where and self.table is None:
            raise ValueError("only a release_table binding chooses rows")
        return self


class Shapes(BaseModel):
    """Another table of the release that holds the shapes of the objects, several rows each."""

    model_config = ConfigDict(extra="forbid")
    table: str
    key: str  # its column naming the object


class ObjectType(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = ""
    label: str
    description: str
    source: SourceBinding
    scope: Literal["release"] | None = None
    key: str
    title: str
    class_property: str | None = None  # says what the thing is, and
    place_property: str | None = None  # where it is: together they title an object that has no name of its own
    properties: list[str]
    search: list[str] = Field(default_factory=list)
    filters: list[str] = Field(default_factory=list)
    geometry: bool = False
    shapes: Shapes | None = None  # where the objects are, when their own table does not say
    tier: Literal["public", "internal", "restricted"] = "public"
    row_tier: str | None = None

    @model_validator(mode="after")
    def _known_properties(self) -> ObjectType:
        known = {self.key, *self.properties}
        for group in ("search", "filters"):
            missing = [p for p in getattr(self, group) if p not in known]
            if missing:
                raise ValueError(f"{group} names unknown properties {missing}")
        if self.title not in known:
            raise ValueError(f"title {self.title!r} is not a property")
        for p in (self.class_property, self.place_property):
            if p and p not in self.properties:
                raise ValueError(f"{p!r} titles the object but is not a property")
        if self.shapes and not (self.geometry and self.source.table):
            raise ValueError("only the geographic objects of a release have shapes in another table")
        if self.row_tier not in (None, "tier", *self.properties):  # "tier": the column every object has
            raise ValueError(f"row_tier {self.row_tier!r} is not a property")
        return self


class LinkType(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    id: str = ""
    source: str = Field(alias="from")
    target: str = Field(alias="to")
    label: str
    reverse_label: str
    key: str | None = None  # a property of the source holding the target's key
    keys: str | None = None  # a property of the source holding a list of target keys
    resolver: Resolver | None = None
    lineage: bool = False

    @model_validator(mode="after")
    def _one_way(self) -> LinkType:
        if sum(x is not None for x in (self.key, self.keys, self.resolver)) != 1:
            raise ValueError("a link resolves by exactly one of key, keys or resolver")
        return self


@dataclass(frozen=True)
class Ontology:
    types: dict[str, ObjectType]
    links: dict[str, LinkType]
    class_labels: dict[str, str] = field(default_factory=dict)

    def class_label(self, class_id: object) -> str:
        """The short readable name of an asset or line class ('sub_mv_lv' -> 'MV/LV substation')."""
        return self.class_labels.get(str(class_id), str(class_id).replace("_", " "))

    def type(self, type_id: str) -> ObjectType:
        if type_id not in self.types:
            raise KeyError(f"unknown object type {type_id!r}; the ontology has {sorted(self.types)}")
        return self.types[type_id]

    def link(self, link_id: str) -> LinkType:
        if link_id not in self.links:
            raise KeyError(f"unknown link type {link_id!r}")
        return self.links[link_id]

    def links_of(self, type_id: str) -> list[tuple[LinkType, Literal["forward", "reverse"]]]:
        """Every link an object of this type has: forward where it is the source, reverse where it is the target."""
        out: list[tuple[LinkType, Literal["forward", "reverse"]]] = []
        for lt in self.links.values():
            if lt.source == type_id:
                out.append((lt, "forward"))
            if lt.target == type_id:
                out.append((lt, "reverse"))
        return out


def parse_ontology(raw: dict) -> Ontology:
    types = {k: ObjectType.model_validate({**v, "id": k}) for k, v in (raw.get("object_types") or {}).items()}
    links = {k: LinkType.model_validate({**v, "id": k}) for k, v in (raw.get("link_types") or {}).items()}
    for lt in links.values():
        for end in (lt.source, lt.target):
            if end not in types:
                raise ValueError(f"link {lt.id} refers to unknown object type {end!r}")
        prop = lt.key or lt.keys
        if prop and prop not in {types[lt.source].key, *types[lt.source].properties}:
            raise ValueError(f"link {lt.id}: {prop!r} is not a property of {lt.source}")
    return Ontology(types=types, links=links, class_labels=dict(raw.get("class_labels") or {}))


@lru_cache(maxsize=4)
def _cached(mtime: float, path: str) -> Ontology:
    return parse_ontology(load_yaml(ONTOLOGY_FILE))


def load_ontology() -> Ontology:
    """The ontology, re-read when the file changes."""
    p = resolve(ONTOLOGY_FILE)
    return _cached(p.stat().st_mtime, str(p))
