# ADR-0010 — Ontology-first lab UI (UI v2)
Status: accepted (2026-12-04; option B of the architecture review of 2026-12-04, chosen by the maintainer)

**Context.** UI v1 (ADR-0009) organises the lab by pages: Territory, Data & QA, Network, Risk, Knowledge. What the lab
knows about one thing is spread across them. A substation's attributes, its sources, what it relies on, the rules
behind those links and the runs that used it sit on different pages. Knowledge objects (rules, assumptions, evidence,
documents) and provenance (sources → releases → runs → scores) have no shared navigation at all.

We reviewed the lab against the interaction model Palantir documents for Foundry:
- an ontology of object types, properties, links and governed actions;
- an explorer that narrows a search to a set of objects;
- one view per object;
- a cause-and-effect graph with what-if scenarios;
- a lineage graph.

The back end already matches. The Operation Registry plays the part of actions and functions, with a stricter human
gate (I2). Provenance is complete (I6), and answers are grounded on stored values (I1). The front end is the
difference: it is organised by pages, not by objects. Doing the change now lets the P2b pages (risk, sensitivity,
interventions) be built object-first. It also gives the React canvas (P4, ADR-0003) the same ops and pages to reuse.

We borrow interaction patterns, not Palantir's look or product names. Blueprint (Palantir's open-source React toolkit,
Apache-2.0) may give the canvas a dense desktop feel.

**Decision.**

1. **The ontology is a runtime layer.** `knowledge/ontology.yaml` declares *object types* and *link types*.
   - Each object type has a key, a title property, properties, the properties to search and filter on, whether it has
     a geometry, a tier, and a data binding: a release table, the release catalogue, the results store, the benchmark
     scores, the source register, the corpus, the evidence ledger, the dependency rules, the assumption register or
     the Review queue.
   - Each link type has a source type, a target type, a label for each direction, and how it resolves: a key property,
     a list of keys, or a named resolver. Links marked `lineage: true` point from what is derived to what it was
     derived from.
   - The package `resilink.objects` serves them. No page reads tables to show an object.
2. **Five read ops**, projected to the CLI, MCP and agents like every op:
   - `objects.types`: the ontology;
   - `objects.search`: a set of objects by type, text, filters and release;
   - `objects.get`: one object's properties and links;
   - `objects.links`: the objects behind one link;
   - `lineage.graph`: upstream and downstream along lineage links.

   An object type takes the tier of its data. Asset-level types are internal on real territories and public on the
   synthetic one. A type whose rows have their own tier (documents, evidence) filters them by clearance. Restricted
   results (asset-level vulnerability, ADR-0005) are never properties of an object.
3. **Three pages.** Every object is reachable by a link from any page.
   - *Explorer* (Lab): choose a type, search and filter, and see the set as a table, counts and a map. Open an object
     from there.
   - *Object* (one page for every type): a header with type, title, key and tier; the properties; one tab per link
     type, listing the linked objects (each opens); a map for geographic objects; the object's lineage; and the
     actions available on it. Actions are ops that propose or decide, through the Review gate (I2).
   - *Lineage* (Governance): the provenance graph from sources and documents to releases, runs, scores, rules and
     assumptions.
4. **Copilot context.** The object on screen travels with each question, as the page, release and run already do.
5. **Names are RESILINK's**: Explorer, Object, Lineage. The React canvas keeps the same ops and shows these pages as
   panels: the object set on the left, a map or graph in the centre, the object on the right.

```
Explorer                                       Object
+---------+-------------------------------+   +---------+------------------------------------+
| context | type [Asset v]  search [....] |   | context | Asset · Poste source X · internal  |
|         | filters: class, layer, status |   |         | properties        | map            |
|         +-------------------------------+   |         +-------------------+----------------+
|         | table (select a row) | map    |   |         | [relies on 3] [supports 41] [rules] |
|         | counts by class      |        |   |         | linked objects -> open             |
|         | [Open object]                 |   |         | lineage: asset > release > sources  |
+---------+-------------------------------+   +---------+------------------------------------+
```

**Acceptance** (tests in `tests/acceptance/test_adr0010.py`).
- AC1: every declared object type can be searched and opened through the ops on the synthetic release, and every
  declared link type resolves in each declared direction.
- AC2: an object found in the Explorer opens on the Object page, and a linked object opens from its link.
- AC3: from a run, lineage reaches its release and the sources the release was built from. From an evidence-backed
  rule, it reaches the documents its evidence quotes.
- AC4: asset-level objects of a real territory are refused below internal clearance. No object exposes restricted
  results.

**Out of scope.**
- A graph canvas for dependencies and cascades: the Network page keeps its view, and the system graph with scenario
  comparison comes with P2b interventions.
- Saved explorations as ViewSpecs (P2c).
- The React canvas (P4).

**Consequences.**
- The P2b pages build on objects: a run, a scenario and an intervention are objects with links.
- `data.get_asset` and `network.dependencies_of` stay for agents, and could later become `objects.get` and
  `objects.links`.
- The ontology becomes the place to add a kind of thing to the lab. A new object type needs no new page.
