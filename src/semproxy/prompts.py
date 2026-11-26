"""Prompt builders. Every prompt here is domain-general: domain content only arrives as arguments."""

import json

from semproxy.frame import Frame
from semproxy.laws import TargetLibrary
from semproxy.llm.base import Message
from semproxy.roles import RoleVocabulary
from semproxy.schema import IsomorphismMap
from semproxy.store import Proposal

_CURATOR_SYSTEM = """You are the curator of an isomorphism map. You translate a problem domain (the source) into unrelated target domains whose underlying dynamics are the same, so a reasoner can work on the target without knowing the source.

Rules:
- Map structure, not words: give every element a dynamic role from the role vocabulary, map every process (verb) and every system state.
- Prefer target domains from the available libraries. You may propose a new target library only if none fits; include its laws and mechanisms.
- Each source term and each target term may appear in exactly one entry (aliases included).
- Write conditions, validity ranges and triggers as expressions when possible, using only names like e1.fill, numbers, comparisons, and/or/not, + - * /, and the functions ratio, min, max, abs. Otherwise write them as text.
- Bind measurable quantities to elements as ratios (numerator / denominator measurement names).
- List the normal operating state first in "states"; later states reached by transitions are treated as failure states.
- List as breakpoints any target mechanism that has no counterpart in the source.
- Reply with one JSON object and nothing else."""


def curator_bootstrap_messages(
    source_description: str,
    n_targets: int,
    vocab: RoleVocabulary,
    libraries: dict[str, TargetLibrary],
    map_schema: dict,
    library_schema: dict,
) -> list[Message]:
    roles = "\n".join(f"- {r.id} ({r.framework}): {r.description}" for r in vocab.roles)
    available = "\n".join(
        f"- {lib.domain} ({lib.framework}): roles {', '.join(lib.supported_roles)}; mechanisms "
        + ", ".join(m.name for m in lib.mechanisms)
        for lib in libraries.values()
    ) or "- (none)"
    request = f"""Source problem domain, described by the user:
<source>
{source_description}
</source>

Produce {n_targets} isomorphism map(s), each to a different target domain.

Role vocabulary (version {vocab.version}):
{roles}

Available target libraries:
{available}

Reply with JSON of this shape:
{{"domain_key_suggestion": "lowercase-key", "source_domain": "short name", "maps": [<IsomorphismMap>, ...], "libraries": [<new TargetLibrary>, ...], "notes": "anything the user should check"}}

IsomorphismMap JSON Schema:
{json.dumps(map_schema)}

TargetLibrary JSON Schema (only for new libraries):
{json.dumps(library_schema)}"""
    return [Message(role="system", content=_CURATOR_SYSTEM), Message(role="user", content=request)]


def curator_comment_messages(proposal: Proposal, frame: Frame) -> list[Message]:
    entries = "\n".join(
        f"- {e.source} -> {e.target} ({getattr(e, 'role', e.kind)})"
        for e in [*frame.map.elements, *frame.map.processes, *frame.map.states]
        if e.status == "confirmed"
    )
    entry = proposal.entry
    request = f"""A new mapping was proposed for the map {frame.map.source_domain!r} -> {frame.map.target_domain!r}.

Current confirmed entries:
{entries}

Proposed entry: {entry.source} -> {entry.target} ({getattr(entry, 'role', entry.kind)})
Proposer's rationale: {proposal.rationale}

In a few sentences, say whether the two sides play the same dynamic role, where the correspondence stops holding, and whether it conflicts with an existing entry. End with one word: confirm, edit or reject."""
    return [Message(role="system", content=_CURATOR_SYSTEM.replace("Reply with one JSON object and nothing else.", "Reply in plain text.")),
            Message(role="user", content=request)]


def build_reasoning_messages(encoded, library: TargetLibrary, history: list[Message]) -> list[Message]:
    """Messages for the hosted reasoning session. Only target-domain text ever goes in here."""
    if history:
        return [*history, Message(role="user", content=encoded.target_text)]
    system = f"""You are solving a self-contained {library.domain} problem.
Reason only from the laws stated in the problem and standard {library.domain} knowledge.
Name every mechanism your reasoning relies on.
Give each recommended action explicitly, as one of: raise a limit, lower a limit, increase, decrease, add, or remove something."""
    return [Message(role="system", content=system), Message(role="user", content=encoded.target_text)]


def restatement_messages(turns_text: str) -> list[Message]:
    """For the LOCAL model only: the problem so far, restated in source terms before a switch."""
    return [
        Message(role="system", content="Restate the problem discussed below as one self-contained problem statement, "
                "including what is already known. Use the original terms."),
        Message(role="user", content=turns_text or "(no turns yet)"),
    ]


def draft_map_schema() -> dict:
    return IsomorphismMap.model_json_schema()


def library_schema() -> dict:
    return TargetLibrary.model_json_schema()
