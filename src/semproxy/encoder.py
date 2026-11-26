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

MIN_SECRET_NUMBER = 10
_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?$", re.IGNORECASE)


class LeakError(RuntimeError):
    def __init__(self, leaked: list[str]):
        super().__init__(f"target text still contains {len(leaked)} forbidden term(s)")
        self.leaked = leaked


def _number_forms(item: str) -> set[str]:
    """The spellings a number is likely to take in prose: 46000, 46000.0, 46000.00, 46,000, 46 000."""
    value = float(item)
    forms = {item, str(value), f"{value:g}", f"{value:.2f}", f"{value:.1f}"}
    if value.is_integer():
        whole = int(value)
        forms |= {str(whole), f"{whole:,}", f"{whole:,}".replace(",", " ")}
    return forms


def _number_pattern(form: str) -> re.Pattern:
    # Not part of a longer number: no digit, or digit-and-point, on either side ("46." at a sentence end still counts).
    return re.compile(rf"(?<!\d)(?<!\d\.){re.escape(form)}(?!\d)(?![.,]\d)")


_NUMBER_IN_TEXT = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?![\w])")


def numbers_in(text: str) -> set[str]:
    """Every number in free text, with thousands separators removed, so the leak check can guard them."""
    found = set()
    for match in _NUMBER_IN_TEXT.findall(text):
        plain = match.replace(",", "")
        if _NUMBER.match(plain):
            found.add(plain)
    return found


def secrets_for(frame: Frame, constraints: list[Constraint] = ()) -> set[str]:
    """Secrets the encoder always protects: the domain key, the source domain and measurement names."""
    found = {frame.map.domain_key, frame.map.source_domain}
    for c in constraints:
        basis = c.source_basis.removeprefix("telemetry:")
        found |= {part for part in basis.split("/") if part}
    return found


def _confirmed_targets(frame: Frame) -> set[str]:
    """Target vocabulary that can excuse a source word: confirmed map entries only, never provisional ones."""
    entries = [e for e in [*frame.map.elements, *frame.map.processes, *frame.map.states] if e.status == "confirmed"]
    return {normalize_term(t) for e in entries for t in [e.target, *getattr(e, "target_aliases", [])]}


def find_leaks(text: str, frame: Frame, extra: set[str] = frozenset()) -> list[str]:
    """Source-side words, and any extra secrets, that appear in text as whole words or numbers."""
    allowed = _confirmed_targets(frame)
    padded = f" {normalize_term(text)} "
    leaks: set[str] = set()
    words = set(frame.terms("source"))
    for item in extra:
        item = item.strip()
        if _NUMBER.match(item):
            # Single-digit values reveal little and collide with ordinary law text ("reaches 1"), so they are not secrets.
            if abs(float(item)) < MIN_SECRET_NUMBER:
                continue
            # Numbers are matched on the raw text so "92" does not match inside "0.92".
            if any(_number_pattern(form).search(text) for form in _number_forms(item)):
                leaks.add(item)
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

        # Numbers typed into the message are secrets too, not only those from a telemetry file.
        secrets = set(extra_secret_terms) | secrets_for(frame, constraints) | numbers_in(user_text)
        mapped = map_relations(extraction.relations, frame, to="target")
        unmapped = _unmapped_terms(extraction.terms, mapped.unmapped_terms, frame, "source")

        # A relation carrying a secret (a raw number in a predicate, say) never reaches the writer.
        relations = []
        for relation in mapped.mapped:
            hits = find_leaks(f"{relation.subject} {relation.predicate} {relation.object}", frame, secrets)
            if relation.kind in ("causal", "state") and any(ch.isdigit() for ch in relation.predicate):
                # Free-text predicates carry no numbers: quantities reach the target world only as ratios.
                hits = hits or [relation.predicate]
            if hits:
                unmapped.extend(h for h in hits if h not in unmapped)
            else:
                relations.append(relation)

        laws = render_laws(constraints, frame, library)
        law_leaks = find_leaks(laws, frame, secrets)
        if law_leaks:
            raise LeakError(law_leaks)
        allowed_terms = ", ".join(sorted(frame.terms("target")))

        base = [
            Message(
                role="system",
                content=f"""Write a short, self-contained problem statement about a {library.domain} system.
State exactly the relations listed, in plain sentences, and nothing else. Do not add causes, numbers or advice.
Name things only with these terms: {allowed_terms}.""",
            ),
            Message(role="user", content=f"Relations (subject | predicate | object):\n{_describe(relations)}"),
        ]
        messages = list(base)
        retries = 0
        forbidden: list[str] = []
        while True:
            prose = self.model.complete_text(messages).strip() if relations else ""
            target_text = f"{prose}\n\n{laws}" if prose else laws
            leaked = find_leaks(target_text, frame, secrets)
            if not leaked:
                break
            if retries >= self.max_leak_retries:
                raise LeakError(leaked)
            retries += 1
            forbidden.extend(word for word in leaked if word not in forbidden)
            messages = [
                *base,
                Message(role="assistant", content=prose),
                Message(role="user", content="Rewrite it. These words are not allowed: " + ", ".join(forbidden) + "."),
            ]

        turn = EncodedTurn(
            source_text=user_text,
            source_extraction=extraction,
            target_relations=relations,
            target_text=target_text,
            constraints=constraints,
            proposals=proposals,
            unmapped=unmapped,
            leak_retries=retries,
        )
        return turn, frame
