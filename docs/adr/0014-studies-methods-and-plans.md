# ADR-0014 — Questions, methods, studies and plans: where the team's research plugs in
Status: proposed (2026-12-29). Nothing here is built. The maintainer has agreed to the chain
Question → Method → Study → Result; the rest is for review.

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
- **Both power networks are open:** the reduced network of Great Britain (29 buses) and the IEEE 24-bus test system come
  with [pandapower](https://github.com/e2nIEE/pandapower) (BSD licence). The railway, the gas network and the typhoon
  data are not in the papers in a form a program can read.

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
| A test network | A small release of its own | Validation, and comparing methods |
| Published figures | Evidence, and the target to reproduce | Validation |

3. **Questions follow the life of a crisis**, so that a new paper finds its place. The first list:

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

4. **Actions share one vocabulary:** protect an asset, add backup power, add or move a link, order repairs, replace a
   component. A question names the actions it allows. A new kind of action is added with the first paper that needs it.

5. **The lab prepares the case.** A *case* is one package of files holding everything a method needs for a question: the
   networks, probabilities, links, limits, and capacities, demand and costs when they exist. It also names the
   **disruptions**: a hazard, random failures, a chosen set of failures, the worst case, or none (wear over years).
   Every method in a study gets the same case. What is missing is named before anything is computed; an assumed value
   carries its assumption ID.

6. **The same simulation judges every plan.** The lab simulates each plan on the same simulated disasters, next to
   *do nothing* and a simple baseline. The paper's own objective is shown beside the lab's evaluation, labelled, never
   mixed with it. When the two disagree, that is a finding.

7. **Two ways in, one result.**
   - **By file:** export the case, solve it in any language with any solver, import the plan or the finding. The lab
     checks it (known assets, allowed actions, limits kept), and evaluates a plan. This needs no integration work, so it
     comes first.
   - **Installed:** a Python package with a card and a `solve(case, settings)` function, found by the registry like the
     models of ADR-0008. Other languages and separate environments come with roadmap item E7.

8. **Validation belongs to the method.** Its page shows, in this order: does it reproduce the result published in its
   paper, does it run on the synthetic territory, how does it compare on the same question, and, where it predicts
   something, does it match an observed event? The October 2026 check becomes the first entry, on the simulation it
   judges.

9. **Several methods stay side by side.** None is "the production model". Maturity (experimental, validated, reference)
   informs the reader and hides nothing.

10. **What the invariants require.**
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
was computed". **Papers** join the Knowledge part of the bar. The sketch uses the results published in Fang and Zio
2019 (Table 5, typhoon 1; resilience is the share of demand served over time, 1 being no loss). The lab has computed
nothing yet.

```
+-----------+-------------------------------------------------+---------------------------+
| EXPLORE   | What should be protected before a typhoon?      | PLAN  40 M$               |
|  Assets   | IEEE 24-bus power network, linked gas network   | Fang and Zio, 2019        |
|  Lines    | Typhoon 1                                       |                           |
|  Communes |                                                 |                           |
|  Hazards  | Answer        Paper's measure   Lab's evaluation| Harden 4 power lines      |
| ANALYSE   | Do nothing         0.880        not yet         |  8-10, 10-11, 12-13, 14-16|
| >Studies  | 20 M$              0.911        not yet         |                           |
|  Methods  | 40 M$            * 0.970        not yet         | Three of them feed the gas|
| KNOWLEDGE | 60 M$              0.987        not yet         | network's equipment       |
|  Papers   | + Add an answer (method or file)                |                           |
|  ...      |                                                 | How it was computed       |
| DATA      | [ map: what this plan changes ]                 | Open the method           |
+-----------+-------------------------------------------------+---------------------------+

+-----------+-----------------------------------------------------------------------------+
| ANALYSE   | Robust planning before a hazard          Fang and Zio, EJOR 2019 · v1       |
|  Studies  | [ About ]  [ What it needs ]  [ Validation ]  [ Studies using it ]          |
| >Methods  |                                                                             |
|           | Reproduces the published case      not yet                                  |
|           | Runs on the synthetic territory    not yet                                  |
|           | Compared on the same question      not yet                                  |
|           | Matches an observed event          not applicable                           |
+-----------+-----------------------------------------------------------------------------+
```

## Compared with other platforms (documentation read on 2026-12-29)

| Platform | What we take | What we do differently |
|---|---|---|
| Palantir Foundry | A [modeling objective](https://www.palantir.com/docs/foundry/model-integration/objectives/) defines a problem that several models answer; a [model adapter](https://www.palantir.com/docs/foundry/integrate-models/model-adapter-api/) declares inputs and outputs; [scenarios](https://www.palantir.com/docs/foundry/ontology/overview-ontology-scenario) are sandboxes of changes, compared side by side | Foundry [releases one best model](https://www.palantir.com/docs/foundry/manage-models/release-model/) to production; we keep competing methods, with their papers |
| IN-CORE | Each analysis [declares its parameters, inputs and outputs](https://github.com/IN-CORE/pyincore/blob/main/pyincore/baseanalysis.py), and typed inputs are checked | We add the question, the comparison and the common evaluation |
| DAFNI | Researchers bring [models in containers with a definition file](https://dafni.ac.uk/the-national-infrastructure-modelling-service-nims) | Files first; containers later (E7) |

## Order of work, once accepted

| Step | Content | Why here |
|---|---|---|
| A1 | The six objects, the case, plans and findings by file, evaluation against *do nothing*, the two screens. Today's loss calculation and October 2026 check move in. | No new science: it tests the structure |
| A2 | A power-flow model in the `service` slot, with lines that trip when overloaded, and the two open test networks as small territories | Both papers need it; it was planned much later (P4a) |
| A3 | Bellè et al. 2022 on its own network: failures without a hazard, the railway as a system pack, links with partial and two-way effects. Target: Tables 1 to 4 | Open software and an open power network; first system from outside the core (ADR-0008/AC3, designed but not yet proven) |
| A4 | Fang and Zio 2019 on its own networks. Target: Table 5. Its plans are then judged by the lab's simulation | First plans; the paper used the commercial solver CPLEX, so the plans may first come in as files |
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

## Consequences and limits

- **The judge must be good enough.** The lab's simulation checks whether an asset is still *connected* to a source, not
  how much power or gas can flow. Plans optimised on flows would be judged unfairly, which is why the flow model comes
  second in the order of work.
- **The flow model will not cover Bouches-du-Rhône at first.** Open data gives no line capacities or demand there. Until
  they are estimated, with graded assumptions, results on the real territory keep the connection model, and say so.
- **Bouches-du-Rhône comes last for methods that need capacities, demand or costs,** because the release has none.
  Published cases and the synthetic territory come first.
- Level L1 of the ADR-0008 ladder becomes "a method with a card and stored results". Operations remain the way to call
  things.
- `run` and `benchmark_score` stay as records; only their place on screen changes.

## Open questions for the maintainer

1. Can the team share the case-study files? For Bellè et al. 2022: the railway, the traction substations and their
   links. For Fang and Zio 2019: the gas network, the line positions, and the wind, fragility and repair data. Without
   them the published figures can be approached, not reproduced.
2. Is the list of questions complete for the team's work, now that it has findings as well as plans?
3. Which solver may the lab rely on? Proposed: HiGHS, which is open source and already comes with SciPy. A commercial
   solver stays possible through files.
