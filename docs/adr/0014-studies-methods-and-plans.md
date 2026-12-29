# ADR-0014 — Questions, methods, studies and plans: where the team's research plugs in
Status: proposed (2026-12-29). Nothing here is built. The maintainer has agreed to the chain
Question → Method → Study → Result; the rest is for review.

**Context.** Research models can plug in *inside* the simulation (the slots of ADR-0008). A method that works *on top*
of it, such as ranking assets, choosing investments or planning repairs, has no such place. ADR-0008 lets it in as an operation (level
L1), which is a function: it has no paper attached, no stored result, and nothing to compare it with. The workspace
shows the same gap. **Runs** lists computations without the question they answer. **Scores** holds one hard-coded
check, away from the model it judges. These functions are to come from the research team's publications, one by one,
not to be built into the platform.

## What the team's papers need

The maintainer gave five examples. Four were read from their abstracts on HAL and one (Li) from its title only; the
full texts are still to be read, and may change the last column.

| Paper | What it decides | What it guards against | What comes out |
|---|---|---|---|
| [Fang and Zio, 2019](https://hal.science/hal-02093096) | Where to invest before a hazard, within a budget, in linked power and gas networks | The likely worst set of failures | A plan |
| [Li et al., 2026](https://hal.science/hal-05776875) | Which disruptions are the worst, and how to reduce them | The worst case | A worst case, and a plan |
| [Bellè et al., 2023](https://hal.science/hal-04317599) | How to link the power and gas networks to each other | Random failures whose probabilities are not well known | A plan: a set of links |
| [Yin et al., 2025](https://hal.science/hal-05050541) | In which order to repair a power distribution grid | Uncertain repair times | A policy, learned by training |
| [Xuan et al., 2025](https://hal.science/hal-05464713) | When to replace each component of a large fleet | Wear, limited resources, required availability | A policy |

Four lessons:

1. **They decide; they do not only describe.** Their result is something to do, so a map or a ranking is not enough.
2. **They need more than simulation results.** They need the problem itself: networks, failure and repair
   probabilities, links, budgets. Release `bdr-2027.02.0` has networks, links and people served, but no table with line capacities,
   demand or costs.
3. **Each paper judges its result with its own model.** Two papers' figures cannot be compared as they stand.
4. **They act at different times:** before a hazard, during repairs, or over years with no hazard at all.

## Decision

1. **Five objects**, which people find, open and link like any other (ADR-0010):

| Object | What it is |
|---|---|
| **Question** | What we want to know or decide: what may be changed, the limits (budget, crews), what is uncertain, what is measured |
| **Method** | One way to answer it, usually one paper: authors, version, inputs, outputs, maturity, validation |
| **Study** | A question asked on one territory and one release, with the methods compared and their settings |
| **Result** | What a method answers: a map, a ranking, a curve over time, a worst case, or a plan |
| **Plan** | A result that acts: a list of actions with their costs (a *fixed plan*), or a rule that picks the next action as things unfold (a *policy*) |

2. **Questions follow the life of a crisis**, so that a new paper finds its place. The first list:

| When | Question | First methods |
|---|---|---|
| Any time | Who loses service, and for how long? | The lab's simulation, as today |
| Any time | Which assets or disruptions matter most? | Li et al. 2026 |
| Before | What should be protected, within a budget? | Fang and Zio 2019, Li et al. 2026 |
| Before | How should the systems be linked? | Bellè et al. 2023 |
| After | In which order should it be repaired? | Yin et al. 2025 |
| Over years | When should ageing components be replaced? | Xuan et al. 2025 |
| Any time | Which assumptions change the answer most? | None yet |

3. **Actions share one vocabulary:** protect an asset, add backup power, add or move a link, order repairs, replace a
   component. A question names the actions it allows. A new kind of action is added with the first paper that needs it.

4. **The lab prepares the case.** A *case* is one package of files holding everything a method needs for a question: the
   networks, probabilities, links, limits, and capacities, demand and costs when they exist. Every method in a study gets the
   same case. What is missing is named before anything is computed; an assumed value carries its assumption ID.

5. **The same simulation judges every plan.** The lab simulates each plan on the same simulated disasters, next to
   *do nothing* and a simple baseline. The paper's own objective is shown beside the lab's evaluation, labelled, never
   mixed with it. When the two disagree, that is a finding.

6. **Two ways in, one result.**
   - **By file:** export the case, solve it in any language with any solver, import the plan. The lab checks it (known
     assets, allowed actions, limits kept) and evaluates it. This needs no integration work, so it comes first.
   - **Installed:** a Python package with a card and a `solve(case, settings)` function, found by the registry like the
     models of ADR-0008. Other languages and separate environments come with roadmap item E7.

7. **Validation belongs to the method.** Its page shows, in this order: does it reproduce the result published in its
   paper, does it run on the synthetic territory, how does it compare on the same question, and, where it predicts something,
   does it match an observed event? The October 2026 check becomes the first entry, on the simulation it judges.

8. **Several methods stay side by side.** None is "the production model". Maturity (experimental, validated, reference)
   informs the reader and hides nothing.

9. **What the invariants require.**
   - A plan is stored by its content, and a trained policy with the hash of its weights. Reproducing a study
     re-evaluates the stored plan (I3); it does not retrain, or solve again.
   - A plan or a worst case that names assets of a real territory is `restricted`, like asset results today (ADR-0005).
     The workspace shows its totals and its effect by commune, not its actions.
   - A plan changes no release. Keeping one as a recommendation is a human decision (I2).
   - People and agents use the same operations (I7).

```mermaid
flowchart LR
  R[Release and<br/>simulation inputs] --> C[Case]
  Q[Question<br/>actions, limits, measure] --> C
  C -->|file| X[Solved outside,<br/>any language]
  C -->|installed| M[Method in the lab]
  X --> P[Plans]
  M --> P
  B[Do nothing,<br/>simple baseline] --> P
  P --> E[Same simulation<br/>for every plan]
  E --> S[Study: plans compared]
  S --> H[Human decision]
```

## In the workspace

**Studies** and **Methods** replace Runs and Scores in the left bar. Runs stay readable inside a study, under "How it
was computed". The sketch shows the layout only; its bars are not results.

```
+-----------+-------------------------------------------------+---------------------------+
| EXPLORE   | What should be protected before a storm?        | PLAN  Robust planning     |
|  Assets   | Synthetic territory · power and gas · budget 10 | Fang and Zio, 2019        |
|  Lines    |                                                 |                           |
|  Communes | Plan                  Cost  Mean loss  Bad case | Actions               3   |
|  Hazards  | Do nothing             0    ########   ######## |  protect   Substation A   |
| ANALYSE   | Most affected first   10    ######     #######  |  protect   Line B-C       |
| >Studies  | Robust planning     * 10    #####      ####     |  backup    Station D      |
|  Methods  | + Add a plan (method or file)                   |                           |
| KNOWLEDGE |-------------------------------------------------| Lab's evaluation          |
|  ...      | [ map: what this plan changes, by commune ]     | The paper's own objective |
| DATA      |                                                 | How it was computed       |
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
| A1 | The five objects, the case, plans by file, evaluation against *do nothing*, the two screens. Today's loss calculation and October 2026 check move in. | No new science: it tests the structure |
| A2 | Fang and Zio 2019: reproduce the published case, then the synthetic territory | Uses hazard, failure, repair, links and budget at once: the hardest test of the design |
| A3 | Bellè et al. 2023 | Its plan is a set of links, which ADR-0012 already accepts |
| A4 | Li et al. 2026 | Expected to share much with A2; to confirm from the full text |
| A5 | Yin et al. 2025 | Needs repairs that can be re-planned during an event (E4) |
| A6 | Xuan et al. 2025 | Needs time in years and component wear, which the lab does not have |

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
  how much power or gas can flow. A plan optimised on flows may be judged unfairly until a flow model is in the
  `service` slot (planned in P4a). A2 will show whether that model must come earlier.
- **Bouches-du-Rhône comes last for each method.** Capacities, demand and costs are missing from the release. Published
  cases and the synthetic territory come first.
- Level L1 of the ADR-0008 ladder becomes "a method with a card and stored results". Operations remain the way to call
  things.
- `run` and `benchmark_score` stay as records; only their place on screen changes.

## Open questions for the maintainer

1. Is Fang and Zio 2019 the right first method? It needs the full text, and the code or the data of its case study.
2. Is the list of questions complete for the team's work?
3. Which solver may the lab rely on? Proposed: HiGHS, which is open source and already comes with SciPy. A commercial solver stays
   possible through files.
