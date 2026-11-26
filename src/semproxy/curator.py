import json
import re
from datetime import date

from pydantic import BaseModel, ConfigDict, ValidationError

from semproxy.frame import Frame
from semproxy.laws import TargetLibrary
from semproxy.llm.base import HostedModel, HostedModelError, Message
from semproxy.prompts import curator_bootstrap_messages, curator_comment_messages, draft_map_schema, library_schema
from semproxy.roles import RoleVocabulary
from semproxy.schema import IsomorphismMap
from semproxy.store import InvalidKeyError, MapStore, Proposal, target_slug, validate_domain_key
from semproxy.validation import MapIssue, validate_map

MAX_REPLY_CHARS = 500_000
MAX_ERROR_CHARS = 2_000
_FENCE_OPEN = re.compile(r"```(?:json)?[ \t]*\n")


def _fenced_block(text: str) -> str | None:
    """Body of the first ``` or ```json block, found in linear time."""
    opening = _FENCE_OPEN.search(text)
    if opening is None:
        return None
    close = text.find("```", opening.end())
    if close < 0:
        return None
    return text[opening.end():close].strip()


class _DraftPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain_key_suggestion: str
    source_domain: str
    maps: list[IsomorphismMap]
    libraries: list[TargetLibrary] = []
    notes: str = ""


class CuratorDraft(_DraftPayload):
    issues: dict[str, list[MapIssue]]


def _first_json_object(text: str) -> str:
    if len(text) > MAX_REPLY_CHARS:
        raise ValueError(f"reply is longer than {MAX_REPLY_CHARS} characters")
    fenced = _fenced_block(text)
    if fenced is not None:
        return fenced
    start = text.find("{")
    if start < 0:
        raise ValueError("reply contains no JSON object")
    _, end = json.JSONDecoder().raw_decode(text, start)
    return text[start:end]


def _as_status(m: IsomorphismMap, status: str) -> IsomorphismMap:
    m = m.model_copy(deep=True)
    for entry in [*m.elements, *m.processes, *m.states]:
        entry.status = status
    return m


def _slug_or_none(name: str) -> str | None:
    try:
        return target_slug(name)
    except InvalidKeyError:
        return None


class Curator:
    def __init__(self, hosted: HostedModel, vocab: RoleVocabulary, libraries: dict[str, TargetLibrary]):
        self.hosted = hosted
        self.vocab = vocab
        self.libraries = libraries

    def bootstrap(self, source_description: str, n_targets: int = 2) -> CuratorDraft:
        messages = curator_bootstrap_messages(
            source_description, n_targets, self.vocab, self.libraries, draft_map_schema(), library_schema()
        )
        payload = self._ask(messages)

        taken = {_slug_or_none(name) for name in self.libraries}
        new_libraries: dict[str, TargetLibrary] = {}
        for lib in payload.libraries:
            slug = _slug_or_none(lib.domain)
            if slug is not None and slug not in taken:
                taken.add(slug)
                new_libraries[lib.domain] = lib
        known = {**new_libraries, **self.libraries}

        maps: list[IsomorphismMap] = []
        issues: dict[str, list[MapIssue]] = {}
        for m in payload.maps:
            draft = _as_status(m, "provisional")
            for entry in [*draft.elements, *draft.processes, *draft.states]:
                entry.provenance = entry.provenance.model_copy(
                    update={"proposed_by": "curator", "confirmed_by": None, "confirmed_at": None}
                )
            draft.role_vocabulary_version = self.vocab.version
            maps.append(draft)
            library = known.get(draft.target_domain)
            # Check the draft as if it were confirmed, so injectivity is enforced before the user accepts it.
            found = validate_map(_as_status(draft, "confirmed"), self.vocab, library)
            if library is None:
                found.append(
                    MapIssue(code="role_unsupported", entry_id=None, message=f"no target library for {draft.target_domain!r}")
                )
            if _slug_or_none(draft.target_domain) is None:
                found.append(
                    MapIssue(code="invalid_name", entry_id=None, message=f"target domain {draft.target_domain!r} is not a usable name")
                )
            if draft.target_domain in issues:
                found.append(
                    MapIssue(code="duplicate_id", entry_id=None, message=f"more than one map for target {draft.target_domain!r}")
                )
                found = issues[draft.target_domain] + found
            issues[draft.target_domain] = found
        return CuratorDraft(
            domain_key_suggestion=payload.domain_key_suggestion,
            source_domain=payload.source_domain,
            maps=maps,
            libraries=list(new_libraries.values()),
            notes=payload.notes,
            issues=issues,
        )

    def _ask(self, messages: list[Message]) -> _DraftPayload:
        attempt = list(messages)
        last_error: Exception | None = None
        for _ in range(2):
            reply = self.hosted.chat(attempt)
            try:
                return _DraftPayload.model_validate_json(_first_json_object(reply))
            except (ValueError, ValidationError, RecursionError) as exc:
                last_error = exc
                attempt = [
                    *messages,
                    Message(role="assistant", content=reply[:MAX_REPLY_CHARS]),
                    Message(
                        role="user",
                        content=f"That reply could not be used: {str(exc)[:MAX_ERROR_CHARS]}. Reply again with one valid JSON object only.",
                    ),
                ]
        raise HostedModelError(f"curator gave no usable draft after a retry: {str(last_error)[:MAX_ERROR_CHARS]}") from last_error

    def comment(self, proposal: Proposal, frame: Frame) -> str:
        return self.hosted.chat(curator_comment_messages(proposal, frame))


def apply_draft(draft: CuratorDraft, domain_key: str, accepted_targets: list[str], store: MapStore) -> list[IsomorphismMap]:
    validate_domain_key(domain_key)
    by_target = {m.target_domain: m for m in draft.maps}
    for target in accepted_targets:
        if target not in by_target:
            raise ValueError(f"draft has no map for target {target!r}")
        if target not in draft.issues or draft.issues[target]:
            raise ValueError(f"map for target {target!r} is unchecked or has unresolved issues")
        target_slug(target)

    existing = {target_slug(name) for name in store.libraries()}
    needed = {target_slug(t) for t in accepted_targets}
    to_save = []
    for lib in draft.libraries:
        slug = target_slug(lib.domain)
        if slug in needed and slug not in existing:
            existing.add(slug)
            to_save.append(lib)

    today = date.today()
    accepted = []
    for target in accepted_targets:
        m = _as_status(by_target[target], "confirmed")
        m.domain_key = domain_key
        m.source_domain = draft.source_domain
        for entry in [*m.elements, *m.processes, *m.states]:
            entry.provenance = entry.provenance.model_copy(update={"confirmed_by": "user", "confirmed_at": today})
        accepted.append(m)

    for lib in to_save:
        store.save_library(lib)
    return [store.save_map(m) for m in accepted]
