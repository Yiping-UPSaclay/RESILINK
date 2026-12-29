"""What a study is: a question, asked on one territory, judged by one simulation (ADR-0014 decision 1).

Studies kept with the lab are files in ``configs/studies/``; those of this computer lie in ``data/studies/<id>/``. The
runs that no study asked for are shown as studies too, one per experiment, so that every run answers a question.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import Any

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from resilink.domain.config import ExperimentConfig
from resilink.domain.vocab import Tier
from resilink.experiments.dependency_sources import links_tier
from resilink.io.paths import data_root, load_yaml, resolve
from resilink.plugin_api import Limits
from resilink.plugin_api.versioning import check_id
from resilink.studies.registers import NOTHING, SIMULATION, Question, registers

CURATED = "configs/studies"
OVERRIDES = ("components", "orchestrator")  # what the settings of the lab's simulation may change


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnswerSpec(_Strict):
    """An answer the lab can compute by itself: an installed method, or the simulation with other settings."""

    method: str = SIMULATION
    title: str = ""
    settings: dict[str, Any] = Field(default_factory=dict)


class Cost(_Strict):
    action: str
    asset_class: str = Field(alias="class")
    cost: float = Field(gt=0)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class StudyDefinition(_Strict):
    id: str = Field(pattern=r"^\w[\w-]*$")  # also the name of the folder that keeps its answers
    title: str = Field(min_length=3)
    question: str
    about: str = ""
    simulation: str | dict[str, Any]  # an experiment file, or its content: the judge
    actions: list[str] = Field(default_factory=list)  # empty: all those of the question
    limits: Limits = Limits()
    costs: list[Cost] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)  # e.g. where the costs come from
    answers: list[AnswerSpec] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        return check_id(v, "study id")

    @model_validator(mode="after")
    def _fits_its_question(self, info: ValidationInfo) -> StudyDefinition:
        reg = registers((info.context or {}).get("data"))  # with the methods added on this computer
        q = reg.question(self.question)
        extra = [a for a in self.actions if a not in q.actions]
        if extra:
            raise ValueError(f"the question {q.id} does not allow {', '.join(extra)} (it allows: "
                             f"{', '.join(q.actions) or 'no action'})")
        if q.gives == ["plan"] and self.limits.max_actions is None and self.limits.budget is None:
            raise ValueError("a study that asks for a plan needs a limit: max_actions, or a budget with costs")
        if self.limits.budget is not None and not self.costs:
            raise ValueError("a budget needs costs: the cost of each action by class of asset")
        for a in self.answers:
            m = reg.method(a.method)
            if m.id != SIMULATION and self.question not in m.questions:
                raise ValueError(f"method {m.id} does not answer {self.question} (it answers {', '.join(m.questions)})")
        return self

    @property
    def allowed(self) -> tuple[str, ...]:
        return tuple(self.actions or registers().question(self.question).actions)


@dataclass(frozen=True)
class Study:
    id: str
    title: str
    question: str
    release_id: str
    origin: str  # "lab" (kept with the code), "this computer", "runs" (runs that no study asked for), "problem"
    about: str = ""
    definition: StudyDefinition | None = None
    runs: tuple[str, ...] = ()  # origin "runs": its runs, newest first
    file: Path | None = None
    problem: str = ""
    root: Path | None = field(default=None, compare=False)

    @cached_property
    def config(self) -> ExperimentConfig:
        """The simulation that judges every answer of the study."""
        assert self.definition is not None
        return simulation_config(self.definition)

    @cached_property
    def tier(self) -> Tier:
        """Restricted when its simulation is: such a study is not even named below that clearance."""
        if self.definition is None:
            return Tier.PUBLIC
        cfg = self.config
        return Tier.RESTRICTED if max(Tier.parse(cfg.outputs.tier), links_tier(cfg, self.root)) >= Tier.RESTRICTED else Tier.PUBLIC

    def ask(self) -> Question:
        return registers().question(self.question)


def read_definition(raw: Any, data: Path | None = None) -> StudyDefinition:
    return StudyDefinition.model_validate(raw, context={"data": data})


def simulation_config(d: StudyDefinition) -> ExperimentConfig:
    raw = load_yaml(d.simulation) if isinstance(d.simulation, str) else d.simulation
    return ExperimentConfig.model_validate(raw)


def with_settings(cfg: ExperimentConfig, settings: dict[str, Any]) -> ExperimentConfig:
    """The same simulation with some of its models or parameters changed, on the same drawn worlds."""
    wrong = sorted(set(settings) - set(OVERRIDES))
    if wrong:
        raise ValueError(f"the settings of the simulation may change {' and '.join(OVERRIDES)}, not {', '.join(wrong)}")

    def merged(a: Any, b: Any) -> Any:
        if not (isinstance(a, dict) and isinstance(b, dict)):
            return b
        if "model" in b and b["model"] != a.get("model"):  # another model does not take the parameters of the first
            return b
        return {**a, **{k: merged(a.get(k), v) for k, v in b.items()}}

    return ExperimentConfig.model_validate(merged(cfg.model_dump(mode="json", by_alias=True), settings))


def studies_root(data: Path | None) -> Path:
    return (data or data_root()) / "studies"


def _read(path: Path, origin: str, data: Path | None) -> Study:
    try:
        d = read_definition(yaml.safe_load(path.read_text(encoding="utf-8")), data)
        cfg = simulation_config(d)
        return Study(id=d.id, title=d.title, question=d.question, release_id=cfg.release, origin=origin, about=d.about,
                     definition=d, file=path, root=data)
    except (ValidationError, ValueError, FileNotFoundError, yaml.YAMLError) as exc:
        why = exc.errors()[0]["msg"].removeprefix("Value error, ") if isinstance(exc, ValidationError) else str(exc)
        name = path.parent.name if path.name == "study.yaml" else path.stem
        return Study(id=name, title=name.replace("_", " "), question="", release_id="", origin="problem", file=path,
                     problem=why, root=data)


def defined_studies(data: Path | None = None) -> list[Study]:
    """The studies written down, those of the lab first. One that cannot be read is listed with the reason."""
    found = [_read(p, "lab", data) for p in sorted(resolve(CURATED).glob("*.yaml"))]
    found += [_read(p, "this computer", data) for p in sorted(studies_root(data).glob("*/study.yaml"))]
    seen: set[str] = set()
    out = []
    for s in found:
        if s.id in seen:
            s = replace(s, id=f"{s.id}_2", origin="problem", definition=None, problem=f"another study is called {s.id}")
        seen.add(s.id)
        out.append(s)
    return out


def keep_study(path: Path, data: Path | None = None, replace_existing: bool = False) -> Study:
    """Keep a study file on this computer, checked first."""
    return keep_text(path.read_text(encoding="utf-8"), data, replace_existing)


def keep_text(text: str, data: Path | None = None, replace_existing: bool = False) -> Study:
    """Keep a study on this computer from the text of its file, checked first."""
    d = read_definition(yaml.safe_load(text), data)
    simulation_config(d)
    if any(s.id == d.id and s.origin == "lab" for s in defined_studies(data)):
        raise ValueError(f"the lab already has a study called {d.id}: give yours another id")
    kept = studies_root(data) / d.id / "study.yaml"
    if kept.is_file() and not replace_existing:
        raise ValueError(f"a study called {d.id} is already kept on this computer; add --replace to change it")
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(text, encoding="utf-8")
    return _read(kept, "this computer", data)


__all__ = ["NOTHING", "SIMULATION", "AnswerSpec", "Cost", "Study", "StudyDefinition", "defined_studies", "keep_study", "keep_text",
           "read_definition", "simulation_config", "studies_root", "with_settings"]
