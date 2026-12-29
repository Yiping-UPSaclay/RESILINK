"""The registers of questions, papers and methods (``knowledge/*.yaml``), checked against each other and the plugins."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from resilink.io.paths import load_yaml, resolve
from resilink.plugin_api import DataNeed
from resilink.registry import get_registry

QUESTIONS, PAPERS, METHODS = "knowledge/questions.yaml", "knowledge/papers.yaml", "knowledge/methods.yaml"
SIMULATION, NOTHING, BY_HAND = "lab_simulation", "do_nothing", "by_hand"
Way = Literal["simulation", "reference", "installed", "by file", "planned"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Question(_Strict):
    id: str
    when: Literal["any time", "before", "after", "over years"]
    text: str
    about: str
    gives: list[Literal["finding", "plan"]] = Field(min_length=1)
    actions: list[str] = Field(default_factory=list)


class PaperPart(_Strict):
    brings: str
    becomes: Literal["system", "links", "model", "method", "parameters"]
    status: Literal["planned", "in the lab"]
    method: str | None = None
    step: str = ""


class Paper(_Strict):
    id: str
    title: str
    authors: list[str] = Field(min_length=1)
    year: int
    journal: str
    doi: str
    hal: str = ""
    read: Literal["full text", "abstract", "title"]
    summary: str
    parts: list[PaperPart]

    @property
    def short(self) -> str:
        """'Bellè et al., 2022', 'Fang and Zio, 2019'."""
        names = [a.split()[-1] for a in self.authors]
        who = names[0] if len(names) == 1 else " and ".join(names) if len(names) == 2 else f"{names[0]} et al."
        return f"{who}, {self.year}"


class Method(_Strict):
    """A method as people find it: from the register, or from the card of an installed package."""

    id: str
    title: str
    way: Way
    version: str = ""
    maturity: Literal["experimental", "validated", "reference"]
    questions: list[str] = Field(min_length=1)
    gives: Literal["finding", "plan"]
    summary: str
    paper: str | None = None
    step: str = ""  # planned ones: the step of ADR-0014 that brings it
    actions: list[str] = Field(default_factory=list)
    needs: list[DataNeed] = Field(default_factory=list)
    simplifies: str = ""
    assumptions: list[str] = Field(default_factory=list)
    equations: str = ""
    judges: bool = False
    settings_about: str = ""


def _installed() -> list[Method]:
    return [Method(id=c.id, title=c.title, way="installed", version=c.version, maturity=c.maturity,
                   questions=list(c.questions), gives=c.gives, summary=c.summary, paper=c.paper, actions=list(c.actions),
                   needs=list(c.requires), simplifies=c.simplifies, assumptions=list(c.assumptions),
                   equations=c.equations)
            for c in (r.obj.card for r in get_registry().methods.values())]


def _known(items: list[Any], what: str, file: str) -> dict[str, Any]:
    out = {x.id: x for x in items}
    if len(out) != len(items):
        raise ValueError(f"{file}: two {what} have the same id")
    return out


class Registers(BaseModel):
    questions: dict[str, Question]
    papers: dict[str, Paper]
    methods: dict[str, Method]

    def question(self, ident: str) -> Question:
        return _one(self.questions, ident, "question")

    def paper(self, ident: str) -> Paper:
        return _one(self.papers, ident, "paper")

    def method(self, ident: str) -> Method:
        return _one(self.methods, ident, "method")


def _one(table: dict[str, Any], ident: str, what: str) -> Any:
    if ident not in table:
        raise ValueError(f"no {what} {ident!r}; there are: {', '.join(table)}")
    return table[ident]


@lru_cache(maxsize=2)
def _read(stamps: tuple[tuple[str, float], ...]) -> Registers:
    questions = _known([Question.model_validate(q) for q in load_yaml(QUESTIONS)["questions"]], "questions", QUESTIONS)
    papers = _known([Paper.model_validate(p) for p in load_yaml(PAPERS)["papers"]], "papers", PAPERS)
    methods = _known([*[Method.model_validate(m) for m in load_yaml(METHODS)["methods"]], *_installed()], "methods",
                     METHODS)
    for m in methods.values():
        for q in m.questions:
            if q not in questions:
                raise ValueError(f"method {m.id} answers {q!r}, which is not in {QUESTIONS}")
            if m.gives not in questions[q].gives and m.gives == "plan":
                raise ValueError(f"method {m.id} gives a plan, but {q} asks for a finding")
        if m.paper and m.paper not in papers:
            raise ValueError(f"method {m.id} comes from {m.paper!r}, which is not in {PAPERS}")
    for p in papers.values():
        for part in p.parts:
            if part.method and part.method not in methods:
                raise ValueError(f"paper {p.id} brings method {part.method!r}, which is not in {METHODS}")
    return Registers(questions=questions, papers=papers, methods=methods)


def registers() -> Registers:
    """The three registers, read again when a file changes."""
    files: list[Path] = [resolve(f) for f in (QUESTIONS, PAPERS, METHODS)]
    return _read(tuple((str(f), f.stat().st_mtime) for f in files))
