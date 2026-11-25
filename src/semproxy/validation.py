import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict

from semproxy.expr import ExprError, parse
from semproxy.laws import TargetLibrary
from semproxy.roles import RoleVocabulary
from semproxy.schema import Condition, IsomorphismMap

# "+" and "#" carry meaning in terms like "C++" and "C#", so they are kept.
_NON_WORD = re.compile(r"[^\w\s+#]|_")
_SPACE = re.compile(r"\s+")


def normalize_term(term: str) -> str:
    folded = unicodedata.normalize("NFKC", term).casefold()
    return _SPACE.sub(" ", _NON_WORD.sub(" ", folded)).strip()


class MapIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Literal[
        "unknown_role",
        "duplicate_id",
        "non_injective_source",
        "non_injective_target",
        "dangling_ref",
        "bad_expr",
        "role_unsupported",
        "empty_term",
        "invalid_name",
    ]
    entry_id: str | None
    message: str


def validate_map(m: IsomorphismMap, vocab: RoleVocabulary, library: TargetLibrary | None = None) -> list[MapIssue]:
    issues: list[MapIssue] = []

    for entry in [*m.elements, *m.processes]:
        if not vocab.has(entry.role):
            issues.append(MapIssue(code="unknown_role", entry_id=entry.id, message=f"role {entry.role!r} is not in the vocabulary"))
        elif library is not None and entry.role not in library.supported_roles:
            issues.append(
                MapIssue(
                    code="role_unsupported",
                    entry_id=entry.id,
                    message=f"role {entry.role!r} is not supported by target library {library.domain!r}",
                )
            )

    seen_ids: set[str] = set()
    for entry in [*m.elements, *m.processes, *m.states]:
        if entry.id in seen_ids:
            issues.append(MapIssue(code="duplicate_id", entry_id=entry.id, message=f"id {entry.id!r} is used more than once"))
        seen_ids.add(entry.id)

    for entry in [*m.elements, *m.processes, *m.states]:
        for side in ("source", "target"):
            for raw in [getattr(entry, side), *getattr(entry, f"{side}_aliases", [])]:
                if not normalize_term(raw):
                    issues.append(
                        MapIssue(code="empty_term", entry_id=entry.id, message=f"{side} term {raw!r} is empty after normalization")
                    )

    confirmed = [e for e in [*m.elements, *m.processes, *m.states] if e.status == "confirmed"]
    for side, code in (("source", "non_injective_source"), ("target", "non_injective_target")):
        owners: dict[str, str] = {}
        for entry in confirmed:
            terms = [getattr(entry, side), *getattr(entry, f"{side}_aliases", [])]
            for term in dict.fromkeys(t for t in map(normalize_term, terms) if t):
                if term in owners and owners[term] != entry.id:
                    issues.append(
                        MapIssue(
                            code=code,
                            entry_id=entry.id,
                            message=f"{side} term {term!r} is also used by {owners[term]!r}",
                        )
                    )
                else:
                    owners[term] = entry.id

    element_ids = {e.id for e in m.elements}
    state_ids = {s.id for s in m.states}

    def dangling(entry_id: str | None, field: str, ref: str, allowed: set[str]) -> None:
        if ref not in allowed:
            issues.append(MapIssue(code="dangling_ref", entry_id=entry_id, message=f"{field} refers to unknown id {ref!r}"))

    for element in m.elements:
        if element.governs is not None:
            dangling(element.id, "governs", element.governs, element_ids)
    for process in m.processes:
        dangling(process.id, "from_id", process.from_id, element_ids)
        dangling(process.id, "to_id", process.to_id, element_ids)
    for transition in m.transitions:
        pair = f"transition {transition.from_id}->{transition.to_id}"
        dangling(None, f"{pair} from_id", transition.from_id, state_ids)
        dangling(None, f"{pair} to_id", transition.to_id, state_ids)

    def check_expr(entry_id: str | None, condition: Condition) -> None:
        if condition.expr is None:
            return
        try:
            parse(condition.expr)
        except ExprError as exc:
            issues.append(MapIssue(code="bad_expr", entry_id=entry_id, message=str(exc)))

    for element in m.elements:
        for condition in element.validity:
            check_expr(element.id, condition)
    for state in m.states:
        check_expr(state.id, state.condition)
    for transition in m.transitions:
        check_expr(None, transition.trigger)

    return issues
