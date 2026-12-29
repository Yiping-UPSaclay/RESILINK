# ADR-0014 — Questions, methods, studies and plans: where the team's research plugs in
Status: accepted (2026-12-29). Step A1 is built; see "What A1 built". The maintainer set its aim: "I don't want to
replicate the case studies in those papers [...] the main idea is the implement the methodologies and frameworks in our
lab for targeted more realistic systems", and agreed that Bouches-du-Rhône, with its 30 km buffer, is the first one.

**Context.** Research models can plug in *inside* the simulation (the slots of ADR-0008). A method that works *on top*
of it, such as ranking assets, choosing investments or planning repairs, has no such place. ADR-0008 lets it in as an
operation (level L1), which is a function: it has no paper attached, no stored result, and nothing to compare it with.
The workspace shows the same gap. **Runs** lists computations without the question they answer. **Scores** holds one
hard-coded check, away from the model it judges. These functions are to come from the research team's publications, one
by one, not to be built into the platform.

## What the team's papers need

The maintainer gave six examples. Bellè et al. 2022 and Fang and Zio 2019 were read in full (2026-12-29), three from
their abstracts and one (Li) from its title only.

| Paper | What it does | Against what | What comes out |
|---|---|---|---|
| [Bellè et al., 2022](https://hal.science/hal-03464065) | Measures how a railway and the power network behind it suffer together as power lines fail | Random failures of 0 to 100 % of the lines, with and without cascades, for three levels of tolerance to a lack of power | A finding: vulnerability curves |
| [Fang and Zio, 2019](https://hal.science/hal-02093096) | Decides which power lines to harden and where to place generators, within a budget, in linked power and gas networks | The likely worst set of failures in each of four simulated typhoons | A plan |
| [Li et al., 2026](https://hal.science/hal-05776875) | Finds the worst disruptions, and how to reduce them | The worst case | A finding, and a plan |
| [Bellè et al., 2023](https://hal.science/hal-04317599) | Decides how to link the power and gas networks to each other | Random failures whose probabilities are not well known | A plan: a set of links |
| [Yin et al., 2025](https://hal.science/hal-05050541) | Decides in which order to repair a power distribution grid | Uncertain repair times | A policy, learned by training |
| [Xuan et al., 2025](https://hal.science/hal-05464713) | Decides when to replace each component of a large fleet | Wear, limited resources, required availability | A policy |

Six lessons:

1. **Some explain, others decide.** Bellè et al. 2022 describes how systems behave; most of the others say what to do.
   The lab needs both kinds of result.
2. **One paper can bring several parts.** Bellè et al. 2022 brings a system the lab does not have (railway), a coupling,
   a cascade model and an analysis. The first three belong *inside* the simulation, the last *on top* of it.
3. **Failures do not always start from a hazard.** They can be random, chosen, or the worst possible. Today every
   failure in the lab comes from a flood or a fire.
4. **Methods that decide need more than simulation results.** They need the problem itself: networks, failure and repair
   probabilities, links, budgets. Release `bdr-2027.02.0` has networks, links and people served, but no table with line
   capacities, demand or costs.
5. **Each paper judges its result with its own model.** Two papers' figures cannot be compared as they stand.
6. **They act at different times:** before a hazard, during repairs, or over years with no hazard at all.

**What the two full texts add.**

- **Both rest on the same model:** direct-current power flow, with line capacities, generation and demand. Bellè et al.
  add lines that trip when overloaded; Fang and Zio add a simple flow model for gas.
- **They question the lab's own model.** Bellè et al. argue that models of connection alone agree with flow models at
  global scale but not at local scale, and so do not suit linked systems. The lab's current model is of that kind.
- **A link between systems is more than yes or no.** A traction substation can work on part of its power; a gas line
  whose compressor loses electricity keeps a reduced capacity; and a failed railway line lowers the demand on the power
  network.
- **A study compares settings as well as methods:** with and without cascades, three budgets, planning together or each
  system for itself.
- **Their case studies are small:** 29 power nodes and 99 lines for one, 24 power nodes for the other. The high-voltage
  network of Bouches-du-Rhône and its 30 km buffer has 718 lines in release `bdr-2027.02.0`.

The group's titles on HAL show more studies like the first one: electrified roads and their charging stations (2021,
2025), heating networks (2023, 2024) and gas pipelines (2018). New systems will be common, not an exception.

## Decision

1. **Six objects**, which people find, open and link like any other (ADR-0010):

| Object | What it is |
|---|---|
| **Paper** | A publication, with every part the lab took from it |
| **Question** | What we want to know or decide: what may be changed, the limits (budget, crews), what is uncertain, what is measured |
| **Method** | One way to answer it: its paper, version, inputs, outputs, maturity, validation |
| **Study** | A question asked on one territory, with the answers compared side by side: several methods, or one method with several settings |
| **Result** | What a method answers. Either a *finding* (a map, a ranking, a curve, a worst case) or a plan |
| **Plan** | A result that acts: a list of actions with their costs (a *fixed plan*), or a rule that picks the next action as things unfold (a *policy*) |

2. **A paper is taken apart, and each part goes where it can be reused.** The paper's page lists them.

| The paper brings | It becomes | Used by |
|---|---|---|
| A new system, such as railway | A system pack (ADR-0008) | Every study on that system |
| A coupling between systems | A dependency source (ADR-0012), extended to say what a link does: stop an asset, reduce a capacity, or lower a demand | The map, and every simulation |
| A cascade, flow or repair model | A model in a slot (ADR-0008) | Every simulation that chooses it |
| An analysis, or a way to decide | A **method** | Every study that asks its question |
| Parameters, such as fragility or repair times | Evidence, once a person accepts it | Every model that needs them |
| A case study | Nothing: it stays in the paper | |

3. **Methods are built for real size.** The lab takes the methodology and applies it to a real territory. If a paper's
   exact algorithm is too slow there, the lab uses a simplification, says which one, and shows how far the answer may be
   from the best one. High voltage is modelled by power flow; medium voltage stays modelled by connection.

4. **Questions follow the life of a crisis**, so that a new paper finds its place. The first list:

| When | Question | First methods |
|---|---|---|
| Any time | Who loses service, and for how long? | The lab's simulation, as today |
| Any time | Which assets or disruptions matter most? | Li et al. 2026 |
| Any time | How do failures spread from one system to another? | Bellè et al. 2022 |
| Before | What should be protected, within a budget? | Fang and Zio 2019, Li et al. 2026 |
| Before | How should the systems be linked? | Bellè et al. 2023 |
| After | In which order should it be repaired? | Yin et al. 2025 |
| Over years | When should ageing components be replaced? | Xuan et al. 2025 |
| Any time | Which assumptions change the answer most? | None yet |

5. **Actions share one vocabulary:** protect an asset, add backup power, add or move a link, order repairs, replace a
   component. A question names the actions it allows. A new kind of action is added with the first paper that needs it.

6. **The lab prepares the case.** A *case* is one package of files holding everything a method needs for a question: the
   networks, probabilities, links, limits, and capacities, demand and costs when they exist. It also names the
   **disruptions**: a hazard, random failures, a chosen set of failures, the worst case, or none (wear over years).
   Every method in a study gets the same case. What is missing is named before anything is computed; an assumed value
   carries its assumption ID.

7. **The same simulation judges every plan.** The lab simulates each plan on the same simulated disasters, next to
   *do nothing* and a simple baseline. The paper's own objective is shown beside the lab's evaluation, labelled, never
   mixed with it. When the two disagree, that is a finding.

8. **Two ways in, one result.**
   - **By file:** export the case, solve it in any language with any solver, import the plan or the finding. The lab
     checks it (known assets, allowed actions, limits kept), and evaluates a plan. This needs no integration work, so it
     comes first.
   - **Installed:** a Python package with a card and a `solve(case, settings)` function, found by the registry like the
     models of ADR-0008. Other languages and separate environments come with roadmap item E7.

9. **Validation belongs to the method.** Its page shows, in this order: does the code do what the paper's equations say,
   does it run at the size of a real territory and in what time, how does it compare on the same question, and, where it
   predicts something, does it match an observed event? The first point is checked by small automatic tests that never
   appear in the lab. The October 2026 check becomes the first entry of the last kind, on the simulation it judges.

10. **Several methods stay side by side.** None is "the production model". Maturity (experimental, validated, reference)
   informs the reader and hides nothing.

11. **What the invariants require.**
    - A plan is stored by its content, and a trained policy with the hash of its weights. Reproducing a study
      re-evaluates the stored plan (I3); it does not retrain, or solve again.
    - A plan, a worst case or a chosen set of failures that names assets of a real territory is `restricted`, like asset
      results today (ADR-0005). The workspace shows its totals and its effect by commune, not its actions.
    - A plan changes no release. Keeping one as a recommendation is a human decision (I2).
    - People and agents use the same operations (I7).

```mermaid
flowchart LR
  PA[Paper] -->|system, coupling,<br/>cascade model| SIM[Release and<br/>simulation]
  PA -->|analysis, or<br/>way to decide| M[Method]
  Q[Question] --> C[Case]
  SIM --> C
  C --> M
  M --> F[Findings]
  M --> P[Plans]
  B[Do nothing,<br/>simple baseline] --> P
  P --> E[Same simulation<br/>for every plan]
  E --> S[Study: results compared]
  F --> S
  S --> H[Human decision]
```

## In the workspace

**Studies** and **Methods** replace Runs and Scores in the left bar. Runs stay readable inside a study, under "How it
was computed". **Papers** join the Knowledge part of the bar. The sketch shows the layout only; the dots stand for
figures the lab has not computed.

```
+-----------+--------------------------------------------------+----------------------------+
| EXPLORE   | What should be protected before a flood?         | PLAN  Robust planning      |
|  Assets   | Bouches-du-Rhône · power and gas · 100-year flood| Method: Fang and Zio, 2019 |
|  Lines    |                                                  |                            |
|  Communes | Answer               Cost  Mean loss  Bad case   | Actions: restricted        |
|  Hazards  | Do nothing             -       .          .      | Effect by commune          |
| ANALYSE   | Most affected first    .       .          .      |                            |
| >Studies  | Robust planning      * .       .          .      | Lab's evaluation           |
|  Methods  | + Add an answer (method or file)                 | The method's own objective |
| KNOWLEDGE |                                                  | What was assumed           |
|  Papers   | [ map: what this plan changes, by commune ]      | How it was computed        |
|  ...      |                                                  |                            |
| DATA      |                                                  | Open the method            |
+-----------+--------------------------------------------------+----------------------------+

+-----------+-------------------------------------------------------------------------------+
| ANALYSE   | Robust planning before a hazard                 Fang and Zio, EJOR 2019 · v1  |
|  Studies  | [ About ]  [ What it needs ]  [ Validation ]  [ Studies using it ]            |
| >Methods  |                                                                               |
|           | Does what the paper's equations say     not yet                               |
|           | Runs at the size of a real territory    not yet                               |
|           | Compared on the same question           not yet                               |
|           | Matches an observed event               not applicable                        |
+-----------+-------------------------------------------------------------------------------+
```

## Compared with other platforms (documentation read on 2026-12-29)

| Platform | What we take | What we do differently |
|---|---|---|
| Palantir Foundry | A [modeling objective](https://www.palantir.com/docs/foundry/model-integration/objectives/) defines a problem that several models answer; a [model adapter](https://www.palantir.com/docs/foundry/integrate-models/model-adapter-api/) declares inputs and outputs; [scenarios](https://www.palantir.com/docs/foundry/ontology/overview-ontology-scenario) are sandboxes of changes, compared side by side | Foundry [releases one best model](https://www.palantir.com/docs/foundry/manage-models/release-model/) to production; we keep competing methods, with their papers |
| IN-CORE | Each analysis [declares its parameters, inputs and outputs](https://github.com/IN-CORE/pyincore/blob/main/pyincore/baseanalysis.py), and typed inputs are checked | We add the question, the comparison and the common evaluation |
| DAFNI | Researchers bring [models in containers with a definition file](https://dafni.ac.uk/the-national-infrastructure-modelling-service-nims) | Files first; containers later (E7) |

## A realistic power-flow model of the territory

Checked on 2026-12-29. Only the network is in the lab today; the other rows are what can be connected.

| What it needs | Where it comes from | How good it is |
|---|---|---|
| The high-voltage network | Already in the release, from OpenStreetMap: 51 lines at 400 kV, 238 at 225 kV, 3 at 150 kV, 422 at 63 kV | Real, with voltages and lengths |
| Limits and reactances at 400 and 225 kV | The grid operators' [static grid model](https://www.jao.eu/static-grid-model). Its handbook gives a maximum current for each line and describes RTE's four seasonal limits | Real, if our lines are in it: the file and its terms of use are still to be checked, and lines are matched by name |
| Demand | [Enedis](https://opendata.enedis.fr): yearly electricity use by neighbourhood (IRIS) and by commune, 2011 to 2025, by sector | Real by year; the share of each substation and the peak are estimated |
| Demand of large industry fed directly by RTE (Fos, Berre) | Not in Enedis' figures; no source found yet by site | Estimated, as graded assumptions |
| Generation | The national register on [ODRÉ](https://odre.opendatasoft.com), already registered as a source | Real installed power; what runs on a given day is assumed |
| Limits and reactances at 63 kV | Typical values by voltage and type of line | Estimated, as graded assumptions |
| Exchanges across the edge of the territory | Not published by line | Estimated, as graded assumptions |

The railway for Bellè et al. 2022 is within reach too: 50 traction substations are already staged from OpenStreetMap, 25
of them in the département, and SNCF publishes its tracks, electrified lines and passengers by station.

## Order of work, once accepted

| Step | Content | Why here |
|---|---|---|
| A1 | The six objects, the case, plans and findings by file, evaluation against *do nothing*, the two screens. Today's loss calculation and October 2026 check move in. | No new science: it tests the structure |
| A2 | The real high-voltage network of Bouches-du-Rhône as a power-flow model, with lines that trip when overloaded | Both papers need it, and the lab's own electricity results rest on a simpler model today; it was planned much later (P4a) |
| A3 | The framework of Bellè et al. 2022 on Bouches-du-Rhône: failures without a hazard, the real railway as a new system, links with partial and two-way effects | First system from outside the core (ADR-0008/AC3, designed but not yet proven) |
| A4 | The framework of Fang and Zio 2019 on Bouches-du-Rhône, with the lab's floods and fires in place of typhoons | First plans. The exact algorithm must be made to work on a much larger network |
| A5 | Bellè et al. 2023 | Its plan is a set of links, which ADR-0012 already accepts |
| A6 | Li et al. 2026 | Expected to share much with A4; to confirm from the full text |
| A7 | Yin et al. 2025 | Needs repairs that can be re-planned during an event (E4) |
| A8 | Xuan et al. 2025 | Needs time in years and component wear, which the lab does not have |

Sensitivity analysis and new campaigns wait for A1. They then enter as methods and studies like the rest.

**Acceptance for A1** (tests to be written with the code).
- A plan imported from a file is checked, evaluated and compared with *do nothing*, with no code written.
- Every plan of a study is evaluated on the same simulated disasters, and an empty plan gives exactly *do nothing*.
- A method that needs data the release lacks is refused before any computation, and the missing data are named.
- A plan for a real territory shows its totals and places, never its assets, below `restricted`.
- Reproducing a study calls neither a solver nor a language model.
- In a real browser: open a study, compare two plans, open the method behind one, and reach its paper.

## What A1 built

- **Registers:** `knowledge/questions.yaml`, `papers.yaml` and `methods.yaml`. An installed method brings its own card
  (entry-point group `resilink.methods`; it imports only `resilink.plugin_api`).
- **Studies:** a file in `configs/studies/`, or one kept on this computer. It names its question, the simulation that
  judges, the actions and limits, and the answers to compute. Runs that no study asked for are listed as studies too.
- **The case:** eight tables made from the study's own simulation, exported as CSV files with a guide for whoever solves
  it elsewhere.
- **Plans:** two actions so far, *protect* (A-PLAN-01) and *add backup* (A-PLAN-02). A plan is applied after the random
  draws, so world by world it meets the same disaster as *do nothing*. A difference that chance could give is shown as
  "not clear".
- **One installed method**, *most affected first*: the simple plan that a paper's method should beat.
- **What stays restricted on a real territory:** the actions of a plan and the exported case; what a plan changes in a
  200 m square, because the square points at the asset; and evaluating chosen assets, because trying them one by one
  would rank them. Totals and effects by commune are `internal`.
- **Not built yet:** curves are shown as tables (their drawing comes with A3); policies come with A7. Studies,
  methods and answers are added from the workspace since [ADR-0015](0015-adding-from-the-workspace.md).

## Consequences and limits

- **The judge must be good enough.** The lab's simulation checks whether an asset is still *connected* to a source, not
  how much power or gas can flow. Plans optimised on flows would be judged unfairly, which is why the flow model comes
  second in the order of work.
- **Part of the flow model is estimated.** Results say which figures are real and which are assumed. Before it is used,
  the model must pass a simple test: with nothing broken, all demand is served and no line is over its limit.
- **Gas has no flow model yet.** The release has no pipeline capacities and no gas demand by place. Until they are found
  or estimated, step A4 covers the power network, and gas keeps the connection model.
- **Costs of protection are not open data.** A plan within a budget needs unit costs, from the papers or from the team,
  as graded assumptions.
- Level L1 of the ADR-0008 ladder becomes "a method with a card and stored results". Operations remain the way to call
  things.
- `run` and `benchmark_score` stay as records; only their place on screen changes.

## Open questions for the maintainer

1. Is the list of questions complete for the team's work, now that it has findings as well as plans?
2. Which solver may the lab rely on? Proposed: HiGHS, which is open source and already comes with SciPy. A commercial
   solver stays possible through files. Needed by A4.
