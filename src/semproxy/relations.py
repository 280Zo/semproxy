from typing import Literal

from pydantic import BaseModel, ConfigDict

from semproxy.frame import Frame, Side
from semproxy.llm.base import LocalModel, Message
from semproxy.validation import normalize_term

__all__ = [
    "ActionKind",
    "Extraction",
    "MappingResult",
    "NumericClaim",
    "Relation",
    "extract",
    "map_relations",
    "normalize_term",
]

ActionKind = Literal["raise_limit", "lower_limit", "increase", "decrease", "add", "remove"]
OPERATOR = "operator"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Relation(_Model):
    subject: str
    predicate: str
    object: str
    kind: Literal["process", "action", "causal", "state"]
    action: ActionKind | None = None


class NumericClaim(_Model):
    element: str
    ratio: str
    value: float


class Extraction(_Model):
    relations: list[Relation]
    terms: list[str]
    numeric_claims: list[NumericClaim]
    mechanisms: list[str]


class MappingResult(_Model):
    mapped: list[Relation]
    unmapped_terms: list[str]


_EXTRACT_INSTRUCTIONS = """You extract the structure of a text as typed relations.
Return JSON with:
- relations: (subject, predicate, object, kind). kind is "process" (something moves or changes between two things), "action" (someone acts on a thing; predicate and action are one of raise_limit, lower_limit, increase, decrease, add, remove; use subject "operator" when no actor is named), "causal" (one thing causes or prevents another), or "state" (a thing is in or enters a condition).
- terms: every domain-specific noun or verb phrase the text uses.
- numeric_claims: stated ratios as (element, ratio, value).
- mechanisms: named mechanisms or failure modes the text relies on.
Use exactly the known terms below when the text refers to them. Do not invent relations the text does not state."""


def extract(text: str, side: Side, frame: Frame, model: LocalModel) -> Extraction:
    known = ", ".join(sorted(frame.terms(side))) or "(none)"
    messages = [
        Message(role="system", content=f"{_EXTRACT_INSTRUCTIONS}\nKnown terms: {known}"),
        Message(role="user", content=text),
    ]
    return model.complete_json(messages, Extraction)


def map_relations(relations: list[Relation], frame: Frame, to: Side) -> MappingResult:
    from_side: Side = "target" if to == "source" else "source"
    mapped: list[Relation] = []
    unmapped: dict[str, None] = {}

    def translate(term: str) -> str | None:
        if normalize_term(term) == OPERATOR:
            return OPERATOR
        entry = frame.lookup(term, from_side)
        return None if entry is None else getattr(entry, to)

    for relation in relations:
        missing: list[str] = []
        subject = translate(relation.subject)
        obj = translate(relation.object)
        if subject is None:
            missing.append(relation.subject)
        if obj is None:
            missing.append(relation.object)
        predicate = relation.predicate
        if relation.kind == "process":
            entry = frame.lookup(relation.predicate, from_side)
            if entry is None:
                missing.append(relation.predicate)
            else:
                predicate = getattr(entry, to)
        if missing:
            for term in missing:
                unmapped.setdefault(term, None)
            continue
        mapped.append(relation.model_copy(update={"subject": subject, "predicate": predicate, "object": obj}))
    return MappingResult(mapped=mapped, unmapped_terms=list(unmapped))
