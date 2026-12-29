# ADR-0015 — Adding studies, methods and answers from the workspace
Status: accepted (2026-12-29; the maintainer asked for it and approved the three actions below)

**Context.** ADR-0014 put studies and methods in the workspace, but only to read them. Adding a study or an answer needed
the terminal, and adding a method meant editing the lab's files. The people who have the questions and the methods should
not need either. ADR-0011 had made the web API read-only, so this changes one of its rules.

**Decision.**

1. **A "+" where the need appears.** On *What do you want to know?*, each question has one "+" for studies and one for
   methods, with the question already filled in. The lists of studies and methods have the same button, and there the
   form asks for the question first.
2. **A study starts from an existing simulation.** The person chooses the territory, the disasters, the actions allowed,
   a limit and the methods to compare. Before anything is saved, the lab says what cannot be computed and why, and about
   how long the rest takes, from the time earlier runs took. Then *Compute* does it.
   - With every disaster kept, the study shares the results of the simulation it starts from.
   - Floods of today's climate and of a future climate are not mixed in one study: the average year would count the same
     flood twice.
3. **A method is described, not programmed.** The form takes its name, what it does, its paper, what it gives and the data
   it needs. The lab says which of those data the territory lacks. The method starts as *experimental*, with its checks
   *not yet* done, and is used by uploading its results. **Its code never comes through the form:** that stays an
   installed package, reviewed in a pull request.
4. **An answer is a file**, added on the study's page. The lab checks it, then judges it like every other plan.
5. **The rule that changes.** The web API still gives the read operations, plus four named ones and no other:

| Action | Operation | How it runs |
|---|---|---|
| Add a study | `studies.create` | at once |
| Add a method | `methods.create` | at once |
| Compute a study | `studies.compute` | as a job |
| Add an answer | `studies.add_answer` | as a job, because the simulation judges it |

   - **Only a person takes them.** The first two and the last have the `ADMIN` side effect, which no agent and no MCP
     client can hold (I2). `studies.compute` is a computation that agents may already ask for within their quota; the
     web API runs it only for the person at this computer.
   - **Only from the lab's own pages.** A request must say which page it comes from, and any other site is refused.
     `internal` clearance is needed.
   - **Each use is recorded** (I6). The content of an uploaded file is not copied into the call log.
   - **One computation at a time**, in its own process. It goes on when the page is closed, and stopping it leaves no
     half-written result.
6. **Saved on this computer only**, under `data/studies/` and `data/methods/`, which git ignores. An entry of the lab
   always wins over a local one of the same name. Sharing one with the team is still a pull request.

**Acceptance** (tests in `tests/acceptance/test_adr0015.py`; AC6 runs in a real browser).
- AC1: a study added from the form is computed and its answers are compared.
- AC2: a method added from the form is offered for its question, and its uploaded answer is judged.
- AC3 (guard): only a person, from the lab's own pages, can add or compute; agents and MCP clients are not offered it.
- AC4 (guard): what is added stays on this computer, and never replaces an entry of the lab.
- AC5: one computation runs at a time, and stopping it leaves nothing half-written.
- AC6: from a "+" to a computed study, a method with its answer by file, and what cannot be added says why.

**Out of scope.**
- Exporting a real territory's case: it is `restricted`, so it stays in the terminal.
- Adding a question. Each one decides which results and actions are possible, so a new one is a change to the lab.
- Changing or removing a study or a method from the pages. Their files can be edited or deleted by hand.
- A limit in money: it needs costs of protection, which no open source gives (ADR-0014).

**Consequences.**
- The workspace is no longer read-only. A new action needs its own decision and its name in `ACTIONS` or `LONG`
  (`apps/api/src/resilink_web/server.py`); a test fails otherwise.
- A bad file in `data/methods/` is left out with its reason, so it cannot stop the lab.
- Approving proposals from the workspace (UI4) can reuse the same protection, but remains a separate decision.
