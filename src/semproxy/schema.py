import json
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

EntryStatus = Literal["confirmed", "provisional", "rejected", "deprecated"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Provenance(_Model):
    proposed_by: Literal["curator", "local", "user"]
    confirmed_by: Literal["user"] | None = None
    confirmed_at: date | None = None
    rationale: str


class Condition(_Model):
    expr: str | None = None
    text: str | None = None
    judge_only: bool = False

    @model_validator(mode="after")
    def _check(self) -> "Condition":
        if self.expr is None and self.text is None:
            raise ValueError("a condition needs expr or text")
        expected = self.expr is None
        if "judge_only" in self.model_fields_set and self.judge_only != expected:
            raise ValueError("judge_only must be true exactly when expr is absent")
        self.judge_only = expected
        return self


class QuantityBinding(_Model):
    ratio: str
    numerator: str
    denominator: str


class Element(_Model):
    kind: Literal["element"] = "element"
    id: str
    source: str
    target: str
    source_aliases: list[str] = []
    target_aliases: list[str] = []
    role: str
    framework: str
    governs: str | None = None
    validity: list[Condition] = []
    quantities: list[QuantityBinding] = []
    status: EntryStatus
    provenance: Provenance


class Process(_Model):
    kind: Literal["process"] = "process"
    id: str
    source: str
    target: str
    source_aliases: list[str] = []
    target_aliases: list[str] = []
    role: str
    from_id: str
    to_id: str
    status: EntryStatus
    provenance: Provenance


class State(_Model):
    kind: Literal["state"] = "state"
    id: str
    source: str
    target: str
    condition: Condition
    status: EntryStatus
    provenance: Provenance


class Transition(_Model):
    from_id: str
    to_id: str
    trigger: Condition


class Constraint(_Model):
    id: str
    ratio: str
    of: str
    value: float
    source_basis: str


class Breakpoint(_Model):
    target_mechanism: str
    reason: str


MapEntry = Annotated[Element | Process | State, Field(discriminator="kind")]


class IsomorphismMap(_Model):
    map_id: str
    version: int
    domain_key: str
    source_domain: str
    target_domain: str
    role_vocabulary_version: str
    elements: list[Element]
    processes: list[Process]
    states: list[State]
    transitions: list[Transition]
    constraints: list[Constraint] = []
    breakpoints: list[Breakpoint] = []


def export_json_schema(path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(IsomorphismMap.model_json_schema(), indent=2) + "\n", encoding="utf-8")
