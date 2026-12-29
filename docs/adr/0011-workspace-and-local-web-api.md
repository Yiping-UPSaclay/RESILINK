# ADR-0011 — The workspace: one linked screen, on a local web API
Status: accepted (2026-12-28; the maintainer chose the React workspace now, before P2b, over keeping the order of
D-UI2)

**Context.** ADR-0010 made the lab ontology-first, on Streamlit pages. The model is right, but Streamlit limits how it
feels to use. Each click runs the page again. The list, the map, the graph and the object sit on separate pages, so a
selection made in one does not show in the others. Pointing at the map cannot look anything up.

The maintainer asked for an interface and an architecture like Palantir Foundry's, and for it to be easy to use. In
Foundry's documented model, one selection drives every panel. That needs a browser application. The P2b screens (risk,
sensitivity, interventions) would otherwise be built twice, so the application comes first.

**Decision.**

1. **One screen, one selection.** The workspace has five parts: a rail with the kinds of objects, the explorer (words,
   filters, results), the stage (map, graph or table), the object panel, and a search across everything (`/`). What is
   selected or pointed at in one part shows in all the others. The address holds the whole view, so a link brings it
   back.

```
+----------------------------------------------------------------------+
| RESILINK   [ Search anything: a place, a site, a run ... / ]  release |
+------+--------------+------------------------------+-----------------+
| rail | explorer     | [Map] [Graph] [Table]        | object panel    |
| kinds| words        |                              | properties      |
| of   | filters      |    the same selection        | relies on   3   |
| object| results     |    in every view             | supports   12   |
+------+--------------+------------------------------+-----------------+
```

2. **`apps/web`** is a React and TypeScript application.
   - Blueprint (Palantir's open-source toolkit, Apache-2.0) gives the dense desktop controls. The names, colours and
     icon choices are RESILINK's.
   - MapLibre draws the map and Cytoscape the graph. deck.gl waits until a view needs it (cascade replay, dense
     arcs).
   - A dependency is drawn the same way on the map and in the graph: from the asset that supports to the one that
     relies on it, from the colour of the first system to that of the second, with an arrow at the end, thicker when
     more likely. On the map it is a curve, to tell it from mapped lines. Blue means selected, nothing else.
   - Choosing in a filter list never hides the list's other choices. Each value shows how many objects it would give
     with the words and the *other* filters, so several can be chosen; one that would give none is greyed. The operation
     `objects.search` counts them.
   - Hazards are what can hit the networks, and a run says what each one breaks. Those listed are drawn as their shapes:
     past fires as burnt areas, one flood by its depth, several floods by how often they happen (their depths would hide
     each other). While results are shown the flood maps wait, and the map says so. An open flood or fire leads to its
     simulated results in one click.
   - It holds no lab logic and computes no lab number (I1). It shows what the operations return.
   - It draws every object type from the ontology, so a new type needs no new screen (ADR-0010).
3. **`apps/api`** is a FastAPI projection of the Operation Registry, started by `uv run resilink-web`.
   - It serves the *read* operations at `POST /api/v1/ops/<name>`, with an OpenAPI description. Each call goes through
     the registry's policy and is recorded in `op_calls` (I6). Since [ADR-0015](0015-adding-from-the-workspace.md) it
     also takes a few named actions of the person at this computer. Nothing else writes.
   - It is for the person at this computer: it listens on 127.0.0.1, answers only to its own host name and its own
     pages, and has no accounts. Serving other people needs the P3 work first (OAuth, tiers per person).
   - It gives at most `internal` data. A page may ask for less, never for more. Restricted results (ADR-0005) are not
     served.
   - It serves the map tiles from their files, with HTTP ranges and the tier of each tileset. The workspace needs
     neither Docker nor Martin.
4. **Two operations** for the workspace, open to agents and MCP clients like the others:
   - `objects.find`: the best matches of every type for some words, in any order, with or without accents;
   - `objects.positions`: where the objects of a set are, for a map.
5. **One outside server.** The base map comes from IGN's Géoplateforme. A strict content policy blocks any other
   address. IGN sees which map tiles are viewed, and nothing about the lab's objects. The map can be used without a
   base map.
6. **Streamlit stays until the workspace matches it.** Fire weather, the forecast, the Copilot, the Review queue and
   the Ops console are still there. A page is retired only when the workspace does the same with the same values and
   the maintainer agrees (ADR-0003). New screens are built in the workspace.

**Acceptance** (tests in `tests/acceptance/test_adr0011.py`; AC2, AC3 and AC5 run in a real browser,
`apps/web/e2e/`).
- AC1: the web API gives every read operation, with the same answer as the registry, and nothing that writes except the
  actions named in ADR-0015.
- AC2: one selection shows in the search, the list, the graph, the table and the object panel, and the way back works.
- AC3: pointing at an object on the map shows its main information, and a click opens it.
- AC4 (guard): the clearance can be lowered but not raised, and requests from other sites or host names are refused.
- AC5: choosing in a filter list leaves its other choices there, and hazards are drawn on the map and lead to who loses
  service.

**Out of scope.**
- Scenarios and runs started from the workspace. ADR-0015 since lets a person compute a study there.
- The Copilot and the actions on proposals (propose, decide): a later workspace step (UI4). Decisions stay with humans
  (I2), so writing through HTTP needs its own protection.
- Accounts, HTTPS and shared deployment (P3).

**Consequences.**
- Building the pages needs Node.js LTS. `resilink-web` builds them when they are missing or older than their sources.
- There are two front ends for a while. Labels and colours exist in both (`apps/web/src/labels.ts`,
  `apps/streamlit/lib/style.py`).
- The knowledge store now serves many calls at once from one process, because a page asks several things together.
- This brings forward parts of P3 (REST projection) and P4 (React canvas). ADR-0003's order changes; its principle, a
  core that knows no interface, does not.
