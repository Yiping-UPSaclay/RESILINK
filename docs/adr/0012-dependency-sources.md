# ADR-0012 — Where the links between systems come from is a choice
Status: accepted (2026-12-28, at the maintainer's request: "the interdependency relationship could be also referred from
a given method/model, or directly from an imported rules file, making it flexible, not rigid built-in")

**Context.** Experiments could already choose a dependency model and a rules file (ADR-0008). Everything else could not:
the workspace, the Object page and the operations always showed the links of one model with one file,
`knowledge/dependency_rules.yaml`. Links that somebody knows (an operator's list, the result of another method, a fact in
a report) had no way in. The rules also had one gap: a gas compressor station needed electricity only if its
compressors were electric, although every station needs it for its control and safety systems.

**Decision.**

1. **A dependency source** is one named answer to "who relies on whom". Four kinds exist, used the same way:

| Kind | What it is | Where it comes from |
|---|---|---|
| Rules | which class relies on which, and how far to look | a YAML file |
| Links | who relies on whom, one line per link, with a probability and a backup | a CSV, Parquet or YAML file |
| Model | any installed model of the `dependency` slot, such as a thesis package | the plugin registry |
| Run | the links a stored run used | the run |

2. **Sources are found, not coded.**
   - A file in `configs/dependencies/` is curated, in git. A file in `data/imports/dependencies/` stays on this computer.
   - `resilink dependencies import` checks a file on a release first, and keeps nothing if it fails.
   - An installed model appears by itself. A definition file gives a model its parameters.
   - A source that cannot work is listed with the reason, and does not stop the others.
3. **Stated links come before inferred ones.** The model `known_links` takes a file of links, and rules for the rest. A
   stated link replaces what the rules would infer for that asset (for the rule it names, else for its mechanism) and
   leaves every other asset as it was. `none` states that an asset relies on nobody.
4. **The approved source** is shown when nobody chooses: `knowledge/dependency_links.yaml` (links stated in documents, each
   with a quote that `resilink knowledge check` verifies) and `knowledge/dependency_rules.yaml` for everything else. It
   changes through a pull request, like the rest of the knowledge (I2).
5. **One mechanism everywhere.** The operations take a `dependencies` parameter. The workspace has a **Links from** button
   that every panel follows, and keeps the choice in the address. An experiment writes the same model and files under
   `components.dependency`, so what is shown is what a run would use. `network.compare_dependencies` counts how two
   sources differ.
6. **Sensitivity follows the links** (I4). An imported file is `restricted` unless the person importing it says
   otherwise. Below its clearance a source is neither named nor served. A run that uses it must be marked at least as
   sensitive, and so must one that names a file outside the repository that nobody described.
7. **Compressor stations** now need electricity in two separate ways: R-GAS-01 for electrically driven compressors, and
   the new R-GAS-03 for everything else in the station, with an emergency supply (A-GAS-05, a placeholder). The State's
   inspection report says that the station of Saint-Martin-de-Crau runs on gas turbines. That link is stated, so
   R-GAS-01 no longer applies to it.

**Acceptance** (`tests/acceptance/test_adr0012.py`).
- AC1: an imported rules file or list of links is usable without code, and gives the same links in the operations and in
  a run.
- AC2: an installed model is offered by itself; what cannot work is listed with the reason.
- AC3: a stated link replaces only what was inferred for that asset.
- AC4 (guard): restricted links are neither named nor served below their clearance, and a run cannot make them public.
- AC5: every panel of the workspace follows the choice (in a real browser).

**Out of scope.**
- Importing a file from the workspace: it writes, so it comes with the actions (UI4).
- Learning links from data. The slot is ready for such a model, and none is included.
- Several sources in one run, with the share of the uncertainty each explains: ADR-0008's ensembles (AC4).

**Consequences.**
- The campaigns of Bouches-du-Rhône now name the approved source, so their next run gets a new identifier. Stored runs keep
  their links and stay reproducible by their own configuration, with the code that made them.
- The synthetic territory keeps its frozen rules in experiments. The workspace shows it the approved ones first, like any
  other release.
