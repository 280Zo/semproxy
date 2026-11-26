import re

from pydantic import BaseModel, ConfigDict

from semproxy.constraints import render_laws
from semproxy.frame import Frame
from semproxy.laws import TargetLibrary
from semproxy.llm.base import LocalModel, Message
from semproxy.relations import Extraction, Relation, extract, map_relations
from semproxy.schema import Constraint
from semproxy.store import Proposal
from semproxy.teacher import Teacher
from semproxy.validation import normalize_term

_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?$", re.IGNORECASE)


class LeakError(RuntimeError):
    def __init__(self, leaked: list[str]):
        super().__init__(f"target text still contains {len(leaked)} forbidden term(s)")
        self.leaked = leaked


def find_leaks(text: str, frame: Frame, extra: set[str] = frozenset()) -> list[str]:
    """Source-side words, and any extra secrets, that appear in text as whole words or numbers."""
    allowed = frame.terms("target")
    padded = f" {normalize_term(text)} "
    leaks: set[str] = set()
    words = set(frame.terms("source"))
    for item in extra:
        if _NUMBER.match(item.strip()):
            # Numbers are matched on the raw text so "92" does not match inside "0.92".
            if re.search(rf"(?<![\d.]){re.escape(item.strip())}(?![\d.])", text):
                leaks.add(item.strip())
        elif normalize_term(item):
            words.add(normalize_term(item))
    for term in words:
        if term not in allowed and f" {term} " in padded:
            leaks.add(term)
    return sorted(leaks)


class EncodedTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_text: str
    source_extraction: Extraction
    target_relations: list[Relation]
    target_text: str
    constraints: list[Constraint]
    proposals: list[Proposal]
    unmapped: list[str]
    leak_retries: int


def _describe(relations: list[Relation]) -> str:
    return "\n".join(f"- {r.subject} | {r.predicate} | {r.object} ({r.kind})" for r in relations) or "- (none)"


def _unmapped_terms(terms: list[str], relation_terms: list[str], frame: Frame, side: str) -> list[str]:
    seen: dict[str, str] = {}
    for term in [*relation_terms, *terms]:
        key = normalize_term(term)
        if key and key != "operator" and frame.lookup(term, side) is None:
            seen.setdefault(key, term)
    return list(seen.values())


class Encoder:
    def __init__(self, model: LocalModel, teacher: Teacher, max_leak_retries: int = 2):
        self.model = model
        self.teacher = teacher
        self.max_leak_retries = max_leak_retries

    def encode(
        self,
        user_text: str,
        frame: Frame,
        constraints: list[Constraint],
        library: TargetLibrary,
        extra_secret_terms: set[str],
        session_id: str,
    ) -> tuple[EncodedTurn, Frame]:
        extraction = extract(user_text, "source", frame, self.model)

        first = map_relations(extraction.relations, frame, to="target")
        proposals: list[Proposal] = []
        for term in _unmapped_terms(extraction.terms, first.unmapped_terms, frame, "source"):
            proposal = self.teacher.propose(term, "source", user_text, frame, session_id)
            if proposal is not None:
                frame = frame.with_provisional(proposal.entry)
                proposals.append(proposal)

        mapped = map_relations(extraction.relations, frame, to="target")
        unmapped = _unmapped_terms(extraction.terms, mapped.unmapped_terms, frame, "source")
        laws = render_laws(constraints, frame, library)
        allowed_terms = ", ".join(sorted(frame.terms("target")))

        base = [
            Message(
                role="system",
                content=f"""Write a short, self-contained problem statement about a {library.domain} system.
State exactly the relations listed, in plain sentences, and nothing else. Do not add causes, numbers or advice.
Name things only with these terms: {allowed_terms}.""",
            ),
            Message(role="user", content=f"Relations (subject | predicate | object):\n{_describe(mapped.mapped)}"),
        ]
        messages = list(base)
        retries = 0
        while True:
            prose = self.model.complete_text(messages).strip()
            target_text = f"{prose}\n\n{laws}"
            leaked = find_leaks(target_text, frame, extra_secret_terms)
            if not leaked:
                break
            if retries >= self.max_leak_retries:
                raise LeakError(leaked)
            retries += 1
            messages = [
                *base,
                Message(role="assistant", content=prose),
                Message(role="user", content="Rewrite it. These words are not allowed: " + ", ".join(leaked) + "."),
            ]

        turn = EncodedTurn(
            source_text=user_text,
            source_extraction=extraction,
            target_relations=mapped.mapped,
            target_text=target_text,
            constraints=constraints,
            proposals=proposals,
            unmapped=unmapped,
            leak_retries=retries,
        )
        return turn, frame
