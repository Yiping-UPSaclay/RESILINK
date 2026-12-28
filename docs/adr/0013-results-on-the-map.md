# ADR-0013 — What a run says, on the map
Status: accepted (2026-12-28; second step of P2b, in the workspace the maintainer chose with ADR-0011)

**Context.** The results of a campaign were on a Streamlit page: a table of metrics, a curve, and a separate map. The
workspace showed the networks and who relies on whom, but not what a flood or a fire does to people. Seeing a result
and the assets behind it meant going back and forth between two applications.

**Decision.**

1. **A scenario bar under the map** makes four choices: a run, one of its scenarios, a system and a measure. The map and
   the object panel follow, and the address keeps the choices.
   - Scenarios have names people use ("River flood, 100 years", "Martigues fire, 4 August 2020"). Past events come
     costliest first, because most of them cost nothing.
   - A run speaks of the data it was made on. Choosing one moves the whole screen to that release, and the menu says so
     before the click.
   - Results are shown with the range that holds 90 % of them when the uncertain inputs vary.
2. **Places, not assets.** Results are drawn by commune, and by 200 m square when zoomed in. Which asset fails stays
   restricted (ADR-0005) and is not served by the workspace. Results by place need `internal` clearance on a real
   territory.
3. **Three measures**, each with fixed classes, so the same colour means the same value in every scenario and run:

| Measure | For a square | For a commune |
|---|---|---|
| Chance of disruption | chance of an outage longer than the run's threshold (4 h) | the same, averaged over its people |
| Hours without service | mean hours | the same, averaged over its people |
| People-hours lost | mean hours x people | the sum |

4. **An average year** is offered beside the scenarios. It is the same weighted sum as the expected annual loss
   (A-RISK-01 for return periods, A-RISK-03 for past events, summed over hazards as in A-RISK-02), applied to each
   square. The lab checks that the scenarios give the stored annual loss, and does not offer the year otherwise. It has
   no chance of disruption, because chances of several scenarios do not add up to a chance.
5. **A commune is an object** (ADR-0010): it is found, selected and linked to its assets and lines like any other. Its
   panel says what the chosen scenario does there, for every system.
6. **One colour scale**, violet, from light (little) to dark (much), turned round on the dark theme. Violet is the
   runs' colour. Blue means selected and floods; orange, blue and pink are the systems. The networks fade while results
   are shown.
7. **Three read operations**, for people and agents alike (I7): `experiments.run_scenarios`,
   `experiments.results_by_place` (worst first, for answering questions) and `experiments.results_map` (the same with
   outlines, for drawing). The browser colours what it receives and computes nothing (I1).
8. **Drawings are logged without their shapes.** `op_calls` keeps who asked, what, and the hash of the answer, not the
   megabytes of outlines. No number can cite such a call.
9. **A restricted run is restricted everywhere.** A run whose experiment says `outputs.tier: restricted` is not named or
   read below that clearance by any operation, view or page. ADR-0012 protected its links only; no stored run was
   restricted when this was found.

**Acceptance** (`tests/acceptance/test_adr0013.py`; AC4 in a real browser, `apps/web/e2e/`).
- AC1: for every scenario, system and the average year, results by commune and by square add up to the stored losses.
- AC2 (guard): an average year that does not add up to the stored expected annual loss is not shown.
- AC3 (guard): results by place need `internal` clearance on a real territory, those of a restricted run are refused,
  and no asset is named.
- AC4: the bar, the map and the object panel show the same result, and the address keeps the choice.

**Out of scope.**
- Starting a run from the workspace (it needs the actions and approvals of the next workspace step).
- Comparing two runs, sensitivity and interventions: the next steps of P2b, on the same bar.

**Consequences.**
- The Streamlit risk page still has the exceedance curve, so it stays for now.
- Results carry the links the run was given. The information button says so and can show those links.
- A measure of a run by another consequence model needs its own entry in `resilink.experiments.places`.
