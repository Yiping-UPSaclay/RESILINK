# ADR-0009 — Lab UI structure and visualisation conventions (UI v1)
Status: accepted (2026-11-29; proposed 2026-11-28, built as UI v1 in P1f; open questions decided as D-UI)

**Context.** The Streamlit lab grew page by page: a flat list (Copilot, Data, Network, Risk, Review, Ops console),
each page with its own release or run selector and its own map. Since P1c, maps work on the real territory (vector
tiles, CARTO base map), but there is no overview, no legend, no layer control, and the home page is a chat that
needs an API key. Six more pages arrive in P2 (hazards, cascade, sensitivity, interventions, runs, knowledge), and
the React canvas (P4, ADR-0003) will replace Streamlit page by page. The structure decided now should serve both.

**Decision.** Five rules, built as "UI v1" right after P1e and before the P2 pages.

1. **Three levels, one context.** Lab (France) → territory (a release) → run (an experiment). A context bar in the
   sidebar holds clearance, territory/release and run, chosen once and used by every page; no page keeps its own
   selector. (Clearance already works this way.)
2. **Home is a map of France.** Every territory with a release is drawn over the base map (core and buffer
   outlines), coloured by status: release built · campaign run · scored against an observed event. Selecting one
   sets the context and opens its overview. A strip below gives lab status (releases, latest runs,
   proof-of-concept criteria). The Copilot is a side panel beside every page when AI is on (a sidebar switch opens
   and closes it; the conversation follows the user from page to page); it is no longer the landing page.
3. **Navigation in sections** (`st.navigation`, replacing numbered files):
   *Lab* — Overview · *Territory* — Overview, Data & QA, Network, Hazards · *Analysis* — Risk, Cascade,
   Sensitivity, Interventions, Runs · *Governance* — Review, Knowledge, Ops console. Pages not yet built are not listed.
4. **One map component** for every page: base map following the theme; a layer panel grouped as Context (communes,
   200 m grid), Networks (electricity HV/MV/MV-LV, gas, telecom), Hazard (one scenario), Results (one run metric);
   a legend generated from the layer styles, with units; zoom hints ("MV lines from zoom 10"); layers above the
   viewer's tier listed as hidden, never silently dropped; clicking an asset opens an asset card (name, class,
   source, and its dependencies). Values only through `ValueRef` (invariant I1), so the Copilot's generated views
   (ViewSpec) use the same component.
5. **Visual conventions**, written once in `apps/streamlit/lib/style.py` (later the React theme):
   - systems: electricity amber, gas blue, telecom magenta (Okabe-Ito, colour-blind safe; as today);
   - hazard: one sequential blue scale by depth class; results: one sequential scale per metric, fixed legend;
   - every estimate with its band (p05–p95) where one exists; people-hours as k / M; tiers as badges;
   - budgets: ≤ 5 MB of map data per view (vector tiles beyond), real-territory page ≤ 3 s.

```
Home (Lab overview)                          Territory overview
+---------+--------------------------------+ +---------+--------------------------------+
| context | France, base map               | | context | Bouches-du-Rhône  [QA pass]    |
| clear.  |   [BdR outline: campaign run]  | | clear.  | assets · pop · release · run   |
| terr.   |   (future territories)         | | terr.   +--------------------+-----------+
| release |                                | | release | map: layer panel + | legend    |
| run     +--------------------------------+ | run     | legend             | asset card|
| nav ... | releases · runs · POC criteria | | nav ... | headline EAL (tier-aware), links|
+---------+--------------------------------+ +---------+--------------------------------+
```

**Acceptance (UI v1).** Home shows France with every territory that has a release, and selecting one sets the
context for all pages. Every map has a legend and a layer panel and lists the layers hidden by tier. No page has its
own release or run selector. Real-territory pages render in ≤ 3 s with ≤ 5 MB of map data. Every page has a render
test and the map-specification check (no malformed expressions).

**Out of scope.** New analysis pages (P2), the Copilot's agents (P2c), the React canvas (P4): they inherit this
structure. Restricted outputs (asset-level vulnerability) stay restricted on every page (ADR-0005).

**Open questions, decided by the maintainer (D-UI, 2026-11-29).**
- France map: territory outlines on the base map only (no layer of all département boundaries).
- Interface language: English.
- Copilot when AI is on: a side panel on every page (`apps/streamlit/lib/copilot.py`), not a page of its own. Each
  question carries the page, clearance, release and run on screen. With AI off the switch is disabled and pages take
  the full width (invariant I7).

**Consequences.** The P2 pages are built once, into a settled structure. The context bar, the map component and the
style file carry over to React (P4) as components and a theme. Existing pages are adapted, not rewritten.
