import logging
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from semproxy.frame import Frame, Side
from semproxy.laws import TargetLibrary
from semproxy.llm.base import LocalModel, LocalModelError, Message
from semproxy.roles import RoleVocabulary
from semproxy.schema import Element, Provenance
from semproxy.store import Proposal
from semproxy.validation import normalize_term

log = logging.getLogger(__name__)


class TermProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str
    target_term: str
    source_term: str
    rationale: str


class _RoleAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str
    role: str


class _Classification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: list[_RoleAssignment]


def _role_list(vocab: RoleVocabulary, allowed: list[str] | None = None) -> str:
    return "\n".join(f"- {r.id}: {r.description}" for r in vocab.roles if allowed is None or r.id in allowed)


class Teacher:
    """Proposes typed mappings for terms the frame does not cover yet."""

    def __init__(self, model: LocalModel, vocab: RoleVocabulary, libraries: dict[str, TargetLibrary]):
        self.model = model
        self.vocab = vocab
        self.libraries = libraries

    def propose(self, term: str, side: Side, context: str, frame: Frame, session_id: str | None) -> Proposal | None:
        library = self.libraries.get(frame.map.target_domain)
        if library is None or not normalize_term(term):
            return None
        other: Side = "target" if side == "source" else "source"
        known = ", ".join(sorted(frame.terms(other))) or "(none)"
        messages = [
            Message(
                role="system",
                content=f"""A term appeared that the current map between two domains does not cover.
Propose its counterpart in the {other} domain ({frame.map.target_domain if other == "target" else "the original domain"}) that plays the same dynamic role, and name that role.
The counterpart must be new: it may not be any of these existing {other} terms: {known}.
Allowed roles:
{_role_list(self.vocab, library.supported_roles)}
Reply as JSON with role, source_term, target_term and a one-sentence rationale.""",
            ),
            Message(role="user", content=f"Term ({side} side): {term}\nWhere it appeared: {context}"),
        ]
        try:
            reply = self.model.complete_json(messages, TermProposal)
        except LocalModelError:
            # The term stays unmapped and is flagged by the verifier; a failed proposal never blocks a turn.
            log.warning("local model gave no usable term proposal")
            return None

        if not self.vocab.has(reply.role) or reply.role not in library.supported_roles:
            return None
        source = term if side == "source" else reply.source_term
        target = term if side == "target" else reply.target_term
        s, t = normalize_term(source), normalize_term(target)
        if not s or not t:
            return None
        if frame.lookup(source, "source") is not None or frame.lookup(target, "target") is not None:
            return None
        # A target that echoes a source word would whitelist that word for the hosted model.
        if s == t or t in frame.terms("source") or s in frame.terms("target"):
            return None

        # A random suffix keeps ids unique across processes, so confirming one never deprecates another.
        entry_id = f"prov-{uuid.uuid4().hex[:12]}"
        entry = Element(
            id=entry_id,
            source=source,
            target=target,
            role=reply.role,
            framework=library.framework,
            status="provisional",
            provenance=Provenance(proposed_by="local", rationale=reply.rationale),
        )
        return Proposal(
            id=uuid.uuid4().hex,
            domain_key=frame.map.domain_key,
            target_domain=frame.map.target_domain,
            entry=entry,
            rationale=reply.rationale,
            session_id=session_id,
            created_at=datetime.now(),
        )

    def classify(self, terms: list[str], context: str) -> dict[str, str]:
        if not terms:
            return {}
        messages = [
            Message(
                role="system",
                content="Assign each listed term the dynamic role it plays in the text. Use only these roles:\n"
                + _role_list(self.vocab)
                + "\nReply as JSON: {\"roles\": [{\"term\": ..., \"role\": ...}]}.",
            ),
            Message(role="user", content="Terms:\n" + "\n".join(f"- {t}" for t in terms) + f"\n\nText:\n{context}"),
        ]
        try:
            reply = self.model.complete_json(messages, _Classification)
        except LocalModelError:
            # Without roles, coverage can only go down, so selection fails safe.
            log.warning("local model gave no usable role classification")
            return {}
        wanted = {normalize_term(t): t for t in terms}
        roles: dict[str, str] = {}
        for item in reply.roles:
            original = wanted.get(normalize_term(item.term))
            if original is not None and self.vocab.has(item.role):
                roles.setdefault(original, item.role)
        return roles
