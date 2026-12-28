"""Object ops (ADR-0010 rule 2): the ontology's objects for people, agents and MCP clients alike (invariant I7)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from resilink.objects import ObjectAccessDenied, ObjectService, Ref, load_ontology
from resilink.ops.registry import OpContext, OpDenied, SideEffect, op

DEPENDENCIES = ("Where the links between systems (relies on, supports) come from: an id from "
                "network.dependency_sources; the approved ones when omitted")


def _service(ctx: OpContext, release: str | None, dependencies: str | None = None) -> ObjectService:
    return ObjectService(root=ctx.data, clearance=ctx.tier.label, context_release=release, dependencies=dependencies)


def _guard(fn: Any) -> Any:
    try:
        return fn()
    except ObjectAccessDenied as exc:
        raise OpDenied(str(exc)) from exc
    except KeyError as exc:
        raise ValueError(str(exc).strip("'\"")) from exc


class TypesIn(BaseModel):
    pass


class TypesOut(BaseModel):
    types: list[dict[str, Any]]
    links: list[dict[str, Any]]
    class_labels: dict[str, str] = Field(default_factory=dict, description="Readable names of asset and line classes")


@op("objects.types", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def object_types(inp: TypesIn, ctx: OpContext) -> TypesOut:
    """The lab's ontology: every object type (asset, line, hazard scenario, release, run, benchmark score, data
    source, document, evidence, dependency rule, assumption, proposal) with its properties, the properties to search
    and filter on, its tier, and the link types between them. Call first to learn what kinds of things the lab knows
    and how they connect, before objects.search."""
    onto = load_ontology()
    types = [{"id": t.id, "label": t.label, "description": t.description, "scope": t.scope, "tier": t.tier,
              "key": t.key, "title": t.title, "properties": t.properties, "search": t.search, "filters": t.filters,
              "geometry": t.geometry} for t in onto.types.values()]
    links = [{"id": lt.id, "from": lt.source, "to": lt.target, "label": lt.label, "reverse_label": lt.reverse_label,
              "lineage": lt.lineage} for lt in onto.links.values()]
    return TypesOut(types=types, links=links, class_labels=onto.class_labels)


class SearchObjectsIn(BaseModel):
    type: str = Field(description="An object type id from objects.types, e.g. asset, rule, run, evidence")
    release: str | None = Field(None, description="The release, for release-scoped types (asset, line, hazard_scenario)")
    query: str = Field("", description="Words that must all appear in the key, title or search properties, in any "
                                       "order; case and accents do not matter")
    filters: dict[str, list[str]] = Field(default_factory=dict,
                                          description="property -> accepted values (as text); properties from the "
                                                      "type's filters")
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)
    with_geometry: bool = Field(False, description="Add lon/lat of geographic objects (for a map)")


class ObjectSetOut(BaseModel):
    type: str
    release: str | None
    total: int
    objects: list[dict[str, Any]]
    facets: dict[str, list[dict[str, Any]]] = Field(
        description="For each filter property its values, with how many objects each would give: the words and the other "
                    "filters are applied, not the property's own, so these are the choices, not the set returned")


@op("objects.search", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def objects_search(inp: SearchObjectsIn, ctx: OpContext) -> ObjectSetOut:
    """Find a set of objects of one type by text and filters, with counts per filter value. Call to answer 'which
    / how many' questions about things the lab knows (e.g. mobile sites of one operator, rules that are still
    placeholders, runs on a release), then objects.get on one of them. Asset-level types of a real territory need
    internal clearance."""
    svc = _service(ctx, inp.release)
    out = _guard(lambda: svc.search(inp.type, inp.release, inp.query, inp.filters, inp.limit, inp.offset,
                                    inp.with_geometry))
    return ObjectSetOut(**out)


class FindIn(BaseModel):
    query: str = Field(min_length=1, description="Words to look for, e.g. 'mobile marseille' or a run id")
    release: str | None = Field(None, description="Also search this release's assets, lines and hazard scenarios")
    per_type: int = Field(5, ge=1, le=20)


class FindOut(BaseModel):
    groups: list[dict[str, Any]] = Field(description="Per object type: its label, how many match, the best matches")


@op("objects.find", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def objects_find(inp: FindIn, ctx: OpContext) -> FindOut:
    """Search every kind of object at once by words, and get the best matches per type. Call when the user names
    something without saying what it is ('Marseille', 'R-TEL-01', 'Ofcom'); use objects.search to work with one type
    and its filters."""
    return FindOut(groups=_guard(lambda: _service(ctx, inp.release).find(inp.query, inp.release, inp.per_type)))


class PositionsIn(BaseModel):
    type: str
    release: str | None = None
    query: str = ""
    filters: dict[str, list[str]] = Field(default_factory=dict)
    limit: int = Field(500, ge=1, le=5000)


class PositionsOut(BaseModel):
    type: str
    release: str | None
    total: int
    shown: int = Field(description="Objects given: all of them, or an even sample above the limit")
    bounds: list[float] | None = Field(description="West, south, east, north of the set; of the study area when nothing narrows it")
    ids: list[str]
    titles: list[str]
    groups: list[str]
    lon: list[float]
    lat: list[float]


@op("objects.positions", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms", keep_output=False)
def objects_positions(inp: PositionsIn, ctx: OpContext) -> PositionsOut:
    """Where the objects of a set are (WGS84), as columns for drawing a map: the same type, query and filters as
    objects.search. For drawing, not for reading: to answer questions about a set, use objects.search."""
    return PositionsOut(**_guard(lambda: _service(ctx, inp.release).positions(
        inp.type, inp.release, inp.query, inp.filters, inp.limit)))


class GetObjectIn(BaseModel):
    type: str
    id: str = Field(description="The object's key (e.g. a rid, a run_id, a rule id, an evidence_id)")
    release: str | None = Field(None, description="The release, for release-scoped types; for other objects, the "
                                                  "release whose assets their links reach")
    dependencies: str | None = Field(None, description=DEPENDENCIES)


class ObjectOut(BaseModel):
    type: str
    label: str
    id: str
    release: str | None
    title: str
    tier: str
    description: str
    properties: dict[str, Any]
    geometry: dict[str, Any] | None
    links: list[dict[str, Any]] = Field(description="Each link: label, direction, target type, count and a sample")


@op("objects.get", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def objects_get(inp: GetObjectIn, ctx: OpContext) -> ObjectOut:
    """Open one object: its properties and every link it has (what it relies on, what it supports, its rules,
    evidence, documents, release, runs...), each with a count and a sample. Call when the user names or selects a
    thing and asks what it is or what it is connected to; follow one link with objects.links."""
    svc = _service(ctx, inp.release, inp.dependencies)
    return ObjectOut(**_guard(lambda: svc.get(Ref(inp.type, inp.id, inp.release))))


class LinksIn(BaseModel):
    type: str
    id: str
    link: str = Field(description="A link type id from the object's links (objects.get) or objects.types")
    direction: Literal["forward", "reverse"] = "forward"
    release: str | None = None
    dependencies: str | None = Field(None, description=DEPENDENCIES)
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class LinkedOut(BaseModel):
    link: str
    direction: str
    label: str
    target_type: str
    release: str | None
    total: int
    objects: list[dict[str, Any]]


@op("objects.links", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def objects_links(inp: LinksIn, ctx: OpContext) -> LinkedOut:
    """The objects at the other end of one link of an object, paged, with the link's own values where it has them
    (a dependency's probability p, rule and distance). Call to list, e.g., the substations a mobile site may rely on,
    or every rule citing a piece of evidence."""
    svc = _service(ctx, inp.release, inp.dependencies)
    out = _guard(lambda: svc.links(Ref(inp.type, inp.id, inp.release), inp.link, inp.direction, inp.limit,
                                   inp.offset))
    return LinkedOut(**out)


class LineageIn(BaseModel):
    type: str
    id: str
    release: str | None = None
    depth: int = Field(3, ge=1, le=4)


class LineageOut(BaseModel):
    root: str
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]


@op("lineage.graph", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def lineage_graph(inp: LineageIn, ctx: OpContext) -> LineageOut:
    """Provenance of an object: upstream, what it derives from (a run's release and the sources it was built from;
    a rule's evidence and the documents it quotes), and downstream, what derives from it (a release's runs and their
    scores). Call when the user asks where a number, a rule or a release comes from."""
    svc = _service(ctx, inp.release)
    return LineageOut(**_guard(lambda: svc.lineage(Ref(inp.type, inp.id, inp.release), inp.depth)))
