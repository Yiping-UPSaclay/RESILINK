"""Operations on questions, methods, studies and plans (ADR-0014). The CLI, the workspace and the agents call the same ones."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, ValidationError, model_validator

from resilink.domain.vocab import Tier
from resilink.experiments.dependency_sources import links_tier
from resilink.objects.service import ObjectService
from resilink.ops.registry import OpContext, OpDenied, SideEffect, op
from resilink.plugin_api import Action, Objective, Plan
from resilink.studies import new, service
from resilink.studies.case import missing_on
from resilink.studies.files import parse_answer
from resilink.studies.model import Study
from resilink.studies.new import MethodDraft, StudyDraft
from resilink.studies.registers import BY_HAND, Method, registers


def _study(ctx: OpContext, study_id: str) -> Study:
    """A study the caller may know of. A restricted one is not even named below that clearance."""
    s = service.get_study(study_id, ctx.data)
    if ctx.tier < service.study_tier(s):
        raise ValueError(f"no study {study_id!r}")
    return s


def _totals(ctx: OpContext, s: Study) -> None:
    needed = service.totals_tier(s.release_id)
    if ctx.tier < needed:
        raise OpDenied(f"the results of {s.id} need '{needed.label}' clearance (principal has '{ctx.tier.label}')")


def _visible(ctx: OpContext) -> list[Study]:
    return [s for s in service.list_studies(ctx.data) if service.study_tier(s) <= ctx.tier]


def _brief(ctx: OpContext, m: Method) -> dict[str, Any]:
    paper = registers(ctx.data).papers.get(m.paper or "")
    return {"method_id": m.id, "title": m.title, "way": m.way, "maturity": m.maturity, "gives": m.gives,
            "paper": paper.short if paper else None, "paper_id": m.paper, "step": m.step, "origin": m.origin}


# ------------------------------------------------------------------------------------------------ questions
class QuestionsIn(BaseModel):
    pass


class QuestionsOut(BaseModel):
    questions: list[dict[str, Any]] = Field(description="In the order of a crisis: question_id, when (any time, before, after, "
                                                        "over years), text, about, gives, actions a plan may take, its methods, "
                                                        "the studies that ask it, and cannot: why no study can ask it yet")


@op("studies.questions", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def questions(inp: QuestionsIn, ctx: OpContext) -> QuestionsOut:
    """The questions the lab can be asked, with the methods that answer each one (also those planned) and the studies that
    already ask it. Call first when the user wants to know, decide or compare something about risk or resilience."""
    reg, studies = registers(ctx.data), _visible(ctx)
    return QuestionsOut(questions=[{
        "question_id": q.id, "when": q.when, "text": q.text, "about": q.about, "gives": q.gives, "actions": q.actions,
        "cannot": new.cannot_ask(q),
        "methods": [_brief(ctx, m) for m in reg.methods.values() if q.id in m.questions],
        "studies": [{"study_id": s.id, "title": s.title, "release": s.release_id, "origin": s.origin,
                     "answers": len(service.answers_of(s))} for s in studies if s.question == q.id],
    } for q in reg.questions.values()])


# ------------------------------------------------------------------------------------------------ one study
class CompareIn(BaseModel):
    study_id: str
    scenario_id: str | None = Field(None, description="One of the study's scenarios, or 'annual' for an average year (the "
                                                      "default when the study has one)")
    system: str = Field(service.ALL, description="elec | gas | telecom | all")


class CompareOut(BaseModel):
    study_id: str
    title: str
    about: str
    origin: str = Field(description="lab, this computer, or runs (runs that no study asked for)")
    problem: str = Field("", description="Why the study cannot be used, if it cannot")
    question_id: str
    question: str
    release: str
    simulation: dict[str, Any] | None = Field(None, description="The simulation that judges every answer")
    actions: list[str] = Field(default_factory=list, description="The actions a plan may take")
    limits: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    takes_answers: bool = Field(False, description="Whether an answer can be added")
    file: str = Field("", description="Where the study is written, for a study of this computer")
    waiting: dict[str, Any] | None = Field(None, description="What is still to compute: answers, again (they are there, "
                                                             "with earlier inputs), worlds, seconds (about), and "
                                                             "problem: why the lab cannot, if it cannot")
    scenarios: list[dict[str, str]] = Field(default_factory=list)
    scenario_id: str = ""
    systems: list[str] = Field(default_factory=list)
    system: str = service.ALL
    unit: str = ""
    against: str = Field("", description="The answer the changes are measured from")
    answers: list[dict[str, Any]] = Field(default_factory=list, description=(
        "One row per answer: title, method, actions and cost, loss (mean, with the range p05-p95 when the uncertain inputs "
        "vary), worst (mean of the worst 5 % of the simulated worlds), change against `against` on the same disasters "
        "(clear: more than chance; most_in and most_share: the system where most of it is), objective: what the method itself optimised, in its own terms, not comparable; and readable: "
        "whether studies.answer may say what is in it"))


@op("studies.compare", side_effect=SideEffect.READ, min_tier="public", cost_hint="s")
def compare(inp: CompareIn, ctx: OpContext) -> CompareOut:
    """A study with its answers side by side, every plan judged by the same simulation of the same disasters and compared
    with doing nothing. Call to compare plans or methods, or to read what a study found; quote values exactly, and say
    when a change is not clear."""
    s = _study(ctx, inp.study_id)
    known = {"study_id": s.id, "title": s.title, "about": s.about, "origin": s.origin, "problem": s.problem,
             "question_id": s.question, "release": s.release_id}
    if s.origin == "problem":
        return CompareOut(**known, question="")
    _totals(ctx, s)
    d = s.definition
    if d is not None:
        known |= {"actions": list(d.allowed), "limits": {k: v for k, v in d.limits.model_dump().items() if v},
                  "takes_answers": True, "waiting": service.to_compute(s),
                  "file": f"studies/{s.id}/study.yaml" if s.origin == "this computer" else "",
                  "assumptions": sorted({*d.assumptions, *_assumptions(d.allowed)}),
                  "simulation": {"experiment": s.config.experiment, "worlds": s.config.design.samples_per_scenario,
                                 "file": d.simulation if isinstance(d.simulation, str) else None}}
    found = service.compare(s, inp.scenario_id, inp.system)
    for a in found["answers"]:
        a["readable"] = a["kind"] != "simulation" and ctx.tier >= service.content_tier(s.release_id, a.pop("names"))
    return CompareOut(**known, question=s.ask().text, **found)


def _assumptions(actions: tuple[str, ...]) -> list[str]:
    return [a for k, a in (("protect", "A-PLAN-01"), ("add_backup", "A-PLAN-02")) if k in actions]


class AnswerIn(BaseModel):
    study_id: str
    answer_id: str = Field(description="From studies.compare")
    limit: int = Field(200, ge=1, le=2000)


class AnswerOut(BaseModel):
    study_id: str
    answer_id: str
    title: str
    method_id: str
    kind: str
    total: int
    actions: list[dict[str, Any]] = Field(default_factory=list, description="action, asset (its id), type (asset or line), "
                                                                             "title, hours")
    finding: dict[str, Any] | None = None


@op("studies.answer", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def answer(inp: AnswerIn, ctx: OpContext) -> AnswerOut:
    """What an answer says: the actions of a plan, or the values of a finding. Which assets a plan protects is restricted
    on a real territory. Call when the user asks what is in a plan; for its effect, use studies.compare."""
    s = _study(ctx, inp.study_id)
    a = service.get_answer(s, inp.answer_id)
    content = service.content_of(s, a)
    kind = content["finding"]["kind"] if "finding" in content else a.kind
    needed = service.content_tier(s.release_id, kind)
    if ctx.tier < needed:
        raise OpDenied(f"which assets a plan or a finding names needs '{needed.label}' clearance on a real territory "
                       f"(principal has '{ctx.tier.label}'); studies.compare gives its totals")
    actions = content.get("plan", {}).get("actions", [])[: inp.limit]
    total = len(content.get("plan", {}).get("actions", []))
    finding = content.get("finding")
    if finding:
        finding = {**finding, "rows": list(finding["rows"])[: inp.limit]}
    return AnswerOut(study_id=s.id, answer_id=a.id, title=a.title, method_id=a.method, kind=a.kind,
                     total=len(content["finding"]["rows"]) if finding else total,
                     actions=_named(ctx, s.release_id, actions), finding=finding)


def _named(ctx: OpContext, release: str, actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The actions with the name people know each asset or line by."""
    objects = ObjectService(ctx.data, clearance=ctx.tier.label)
    titles: dict[str, tuple[str, str]] = {}
    for kind in ("asset", "line"):
        if left := {a["asset"] for a in actions} - set(titles):
            known = objects.frame(kind, release)
            known = known[known["id"].isin(left)]
            titles |= {i: (kind, t) for i, t in zip(known["id"], known["title"], strict=True)}
    return [{**a, "type": titles.get(a["asset"], ("asset", ""))[0], "title": titles.get(a["asset"], ("", a["asset"]))[1]}
            for a in actions]


# ------------------------------------------------------------------------------------------------ papers
class PaperIn(BaseModel):
    paper_id: str


class PaperOut(BaseModel):
    paper_id: str
    title: str
    short: str
    authors: list[str]
    journal: str
    year: int
    summary: str
    read: str = Field(description="What the lab read of it so far: full text, abstract or title")
    doi_url: str = Field(description="Empty when its DOI is not known")
    hal_url: str | None
    origin: str = Field(description="lab, or this computer (added here)")
    parts: list[dict[str, Any]] = Field(description="Each thing it brings, what it becomes in the lab, its status and method")


@op("papers.get", side_effect=SideEffect.READ, min_tier="public", cost_hint="ms")
def paper(inp: PaperIn, ctx: OpContext) -> PaperOut:
    """One publication of the team and every part the lab takes from it (a method, a model, a system, links), with what is
    in the lab and what is planned. Call when the user asks about a paper, or where a method comes from."""
    reg = registers(ctx.data)
    p = reg.papers.get(inp.paper_id)
    if p is None:
        raise ValueError(f"no paper {inp.paper_id!r}; known: {', '.join(reg.papers)}")
    told = {x.method for x in p.parts}
    added = [m for m in reg.methods.values() if m.paper == p.id and m.id not in told and m.origin == "this computer"]
    return PaperOut(paper_id=p.id, title=p.title, short=p.short, authors=p.authors, journal=p.journal, year=p.year,
                    summary=p.summary, read=p.read, doi_url=f"https://doi.org/{p.doi}" if p.doi else "", origin=p.origin,
                    hal_url=f"https://hal.science/{p.hal}" if p.hal else None,
                    parts=[{"brings": x.brings, "becomes": x.becomes, "status": x.status, "step": x.step, "method_id": x.method}
                           for x in p.parts] + [{"brings": m.title, "becomes": "method", "status": "in the lab", "step": "",
                                                 "method_id": m.id} for m in added])


# ------------------------------------------------------------------------------------------------ methods
class MethodIn(BaseModel):
    method_id: str
    release: str | None = Field(None, description="Also say what this territory lacks for the method")


class MethodOut(BaseModel):
    method_id: str
    title: str
    way: str = Field(description="simulation, reference, installed, by file, or planned")
    version: str
    maturity: str
    summary: str
    paper: dict[str, Any] | None
    step: str
    gives: str
    actions: list[str]
    questions: list[dict[str, str]]
    needs: list[dict[str, Any]] = Field(description="Data it needs: what, table, columns; here: whether the release has it")
    needs_from: str = Field("", description="What the needs were read from, when it was not the full paper")
    simplifies: str
    assumptions: list[str]
    settings_about: str
    validation: list[dict[str, Any]] = Field(description="Equations tested, real size, comparison, observed event: state (yes, "
                                                         "not yet, not applicable) and what is known")
    studies: list[dict[str, Any]]
    origin: str = Field(description="lab, or this computer (added here)")
    file: str = Field("", description="Where it is written, for a method of this computer")


@op("methods.get", side_effect=SideEffect.READ, min_tier="public", cost_hint="s")
def method(inp: MethodIn, ctx: OpContext) -> MethodOut:
    """One method: its paper, what it needs and what a territory lacks for it, how far it is validated, and the studies
    that use it. Call before proposing a method for a study, or when the user asks how far to trust one."""
    reg = registers(ctx.data)
    m = reg.method(inp.method_id)
    paper = reg.papers.get(m.paper or "")
    lacking = missing_on(inp.release, m.needs, ctx.data) if inp.release else []
    used = [(s, mine) for s, mine in service.studies_using(m.id, ctx.data) if service.study_tier(s) <= ctx.tier]
    return MethodOut(
        method_id=m.id, title=m.title, way=m.way, version=m.version, maturity=m.maturity, summary=m.summary, step=m.step,
        paper={"paper_id": paper.id, "short": paper.short, "title": paper.title, "read": paper.read} if paper else None,
        gives=m.gives, actions=m.actions, questions=[{"question_id": q, "text": reg.question(q).text} for q in m.questions],
        needs=[{"what": n.what or n.table, "table": n.table, "columns": n.columns,
                "here": None if not inp.release else n not in lacking} for n in m.needs],
        needs_from=f"Read from the paper's {paper.read} only: to confirm from its full text." if paper and paper.read != "full text"
        and m.origin == "lab" else "",
        origin=m.origin, file=f"methods/{m.id}.yaml" if m.origin == "this computer" else "",
        simplifies=m.simplifies, assumptions=sorted({*m.assumptions, *_assumptions(tuple(m.actions))}),
        settings_about=m.settings_about,
        validation=service.validation(m, ctx.data, internal=ctx.tier >= Tier.INTERNAL),
        studies=[{"study_id": s.id, "title": s.title, "release": s.release_id, "answers": len(mine)} for s, mine in used])


# ------------------------------------------------------------------------------------------------ computing
class ComputeIn(BaseModel):
    study_id: str


class ComputeOut(BaseModel):
    study_id: str
    answers: list[dict[str, Any]] = Field(description="answer_id, title, run_id")


def _quiet(_: str) -> None:
    """Nobody follows the steps of a computation."""


def _within_quota(ctx: OpContext, s: Study, worlds: int) -> None:
    if (needed := links_tier(s.config, ctx.data)) > ctx.tier:
        raise OpDenied(f"the dependency links of this study need '{needed.label}' clearance (principal has '{ctx.tier.label}')")
    if worlds > ctx.max_cascade_simulations:
        raise OpDenied(f"{worlds} simulations exceed quota {ctx.max_cascade_simulations}")


@op("studies.compute", side_effect=SideEffect.COMPUTE, min_tier="internal", cost_hint="min")
def compute(inp: ComputeIn, ctx: OpContext) -> ComputeOut:
    """Compute the answers a study asks for: run its installed methods and evaluate every plan on the same disasters. What
    is already computed is reused. Refused before any computation when the territory lacks data a method needs."""
    s = _study(ctx, inp.study_id)
    if s.definition is not None:
        _within_quota(ctx, s, service.cost_of(s)["cascade_simulations"])
    done = service.compute(s, created_by=ctx.principal, tell=ctx.extras.get("tell", _quiet))
    return ComputeOut(study_id=s.id, answers=[{"answer_id": a.id, "title": a.title, "run_id": a.run_id} for a in done])


class PlanIn(BaseModel):
    study_id: str
    title: str = Field(min_length=3, description="Its name in the comparison")
    actions: list[Action] = Field(description="action: protect, or add_backup with hours; asset: the rid of an asset or a line")
    method_id: str = Field(BY_HAND, description="The method that made it")
    objective: Objective | None = Field(None, description="What the method optimised, in its own terms")
    notes: str = ""

    @model_validator(mode="after")
    def _plan(self) -> PlanIn:
        self.plan()
        return self

    def plan(self) -> Plan:
        return Plan(actions=tuple(self.actions), objective=self.objective, notes=self.notes)


class PlanOut(BaseModel):
    study_id: str
    answer_id: str
    run_id: str | None
    actions: int
    cost: float | None
    notes: list[str]


@op("studies.evaluate_plan", side_effect=SideEffect.COMPUTE, min_tier="internal", cost_hint="min")
def evaluate_plan(inp: PlanIn, ctx: OpContext) -> PlanOut:
    """Check a plan and evaluate it in a study, on the same simulated disasters as its other answers. It is added to the
    comparison; it changes no data and recommends nothing (keeping a plan is a human decision). Call when the user gives
    a list of assets to protect, or asks what a plan would bring; then read studies.compare."""
    s = _study(ctx, inp.study_id)
    if ctx.tier < (needed := service.content_tier(s.release_id, "plan")):  # trying assets one by one would rank them
        raise OpDenied(f"evaluating chosen assets of a real territory needs '{needed.label}' clearance (principal has "
                       f"'{ctx.tier.label}'); a person can do it with `resilink studies import`")
    if s.definition is not None:
        _within_quota(ctx, s, 2 * service.cost_of(s)["cascade_simulations"] // max(1, service.cost_of(s)["answers"]))
    try:
        a = service.add_answer(s, inp.plan(), method=inp.method_id, title=inp.title, created_by=ctx.principal)
    except ValidationError as exc:
        raise ValueError(str(exc)) from None
    return PlanOut(study_id=s.id, answer_id=a.id, run_id=a.run_id, actions=a.actions or 0, cost=a.cost, notes=list(a.notes))


# ------------------------------------------------------------------------------------------------ adding (people only)
class StudyChoicesIn(BaseModel):
    question_id: str | None = Field(None, description="Also say which methods answer it on each territory")


class StudyChoicesOut(BaseModel):
    starts: list[dict[str, Any]] = Field(description="The simulations a new study can start from: study_id, title, release, "
                                                     "territory, hazard, scenarios to choose from, and those chosen at first")
    methods: dict[str, list[dict[str, Any]]] = Field(description="By release, the methods that answer the question: method_id, "
                                                                 "title, way, can (the lab can compute it) and why not")


@op("studies.choices", side_effect=SideEffect.READ, min_tier="internal", cost_hint="s")
def study_choices(inp: StudyChoicesIn, ctx: OpContext) -> StudyChoicesOut:
    """What a new study can be made of: the territories and disasters the lab can simulate, and the methods that answer a
    question there. Call before suggesting a study, then studies.preview; adding one is for a person."""
    found = [new.described_start(s) for s in new.starts(ctx.data, ctx.tier)]
    q = registers(ctx.data).question(inp.question_id) if inp.question_id else None
    return StudyChoicesOut(starts=found, methods={} if q is None else {
        r: new.methods_for(q, r, ctx.data) for r in dict.fromkeys(str(s["release"]) for s in found)})


class PreviewOut(BaseModel):
    problem: str = Field(description="What is missing or cannot be, in words; empty when the study can be added")
    title: str = Field(description="The name it would get")
    worlds: int = Field(description="Simulated worlds still to compute")
    seconds: float = Field(description="About how long that takes on this computer, from earlier runs")
    answers: int


@op("studies.preview", side_effect=SideEffect.READ, min_tier="internal", cost_hint="s")
def study_preview(inp: StudyDraft, ctx: OpContext) -> PreviewOut:
    """Whether a new study would hold, and about how long computing it takes. Keeps and computes nothing."""
    return PreviewOut(**new.preview_study(inp, ctx.data, ctx.tier))


class StudyCreated(BaseModel):
    study_id: str
    title: str


@op("studies.create", side_effect=SideEffect.ADMIN, min_tier="internal", cost_hint="s")
def study_create(inp: StudyDraft, ctx: OpContext) -> StudyCreated:
    """Add a study on this computer (a person's action). It computes nothing, and changes nothing of the lab's own files:
    sharing a study is a pull request."""
    s = new.create_study(inp, ctx.data, ctx.tier)
    return StudyCreated(study_id=s.id, title=s.title)


class AnswerFileIn(BaseModel):
    study_id: str
    file_name: str = Field(max_length=200, description="Its ending says how to read it: .csv, .json or .yaml")
    text: str = Field(max_length=20_000_000, description="What the file holds")
    title: str = Field("", max_length=140, description="Its name in the comparison; empty: that of the file")
    method_id: str = Field(BY_HAND, description="The method that made it")
    value_name: str = Field("", max_length=80, description="For a finding given as CSV: what the values are")
    unit: str = Field("", max_length=40)


@op("studies.add_answer", side_effect=SideEffect.ADMIN, min_tier="internal", cost_hint="min", keep_input=False)
def add_answer(inp: AnswerFileIn, ctx: OpContext) -> PlanOut:
    """Take in the plan or the finding of a file: check it, simulate a plan on the study's disasters, keep it on this
    computer (a person's action). Which assets it names is not repeated, in the answer or in the call log."""
    s = _study(ctx, inp.study_id)
    title = inp.title or inp.file_name.rsplit(".", 1)[0].replace("_", " ")
    f = parse_answer(inp.file_name, inp.text, title, inp.value_name or "Value", inp.unit)
    a = service.add_answer(s, f.answer, method=inp.method_id, title=title, case_id=f.case_id, settings=f.settings,
                           solve_s=f.solve_s, created_by=ctx.principal, tell=ctx.extras.get("tell", _quiet))
    return PlanOut(study_id=s.id, answer_id=a.id, run_id=a.run_id, actions=a.actions or 0, cost=a.cost, notes=list(a.notes))


class MethodChoicesIn(BaseModel):
    release: str | None = Field(None, description="Also say which data this territory has")


class MethodChoicesOut(BaseModel):
    needs: list[dict[str, Any]] = Field(description="Data that methods ask for: need_id, what, and here: whether the release has it")
    papers: list[dict[str, str]] = Field(description="The papers the lab knows: paper_id, short, title")


@op("methods.choices", side_effect=SideEffect.READ, min_tier="public", cost_hint="s")
def method_choices(inp: MethodChoicesIn, ctx: OpContext) -> MethodChoicesOut:
    """The data a method may need and whether a territory has them, and the papers a method may come from. Call before
    describing a new method; adding one is for a person."""
    known = new.known_needs(ctx.data)
    lacking = missing_on(inp.release, list(known.values()), ctx.data) if inp.release else []
    return MethodChoicesOut(
        needs=[{"need_id": k, "what": n.what or n.table, "here": None if not inp.release else n not in lacking} for k, n in known.items()],
        papers=[{"paper_id": p.id, "short": p.short, "title": p.title} for p in registers(ctx.data).papers.values()])


class MethodCreated(BaseModel):
    method_id: str
    title: str


@op("methods.create", side_effect=SideEffect.ADMIN, min_tier="internal", cost_hint="ms")
def method_create(inp: MethodDraft, ctx: OpContext) -> MethodCreated:
    """Describe a method on this computer (a person's action): its paper, what it gives, the data it needs. It holds no
    code; its answers come by file. Sharing it, or installing its code, is a pull request."""
    m = new.create_method(inp, ctx.data)
    return MethodCreated(method_id=m.id, title=m.title)
