import json
import re
from datetime import date

from pydantic import BaseModel, ConfigDict, ValidationError

from semproxy.frame import Frame
from semproxy.laws import TargetLibrary
from semproxy.llm.base import HostedModel, HostedModelError, Message
from semproxy.prompts import curator_bootstrap_messages, curator_comment_messages, draft_map_schema
from semproxy.roles import RoleVocabulary
from semproxy.schema import IsomorphismMap
from semproxy.store import MapStore, Proposal, validate_domain_key
from semproxy.validation import MapIssue, validate_map

_FENCE = re.compile(r"```(?:json)?\s*\n(.*?)\n\s*```", re.DOTALL)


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
    fenced = _FENCE.search(text)
    if fenced:
        return fenced.group(1)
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


class Curator:
    def __init__(self, hosted: HostedModel, vocab: RoleVocabulary, libraries: dict[str, TargetLibrary]):
        self.hosted = hosted
        self.vocab = vocab
        self.libraries = libraries

    def bootstrap(self, source_description: str, n_targets: int = 2) -> CuratorDraft:
        messages = curator_bootstrap_messages(source_description, n_targets, self.vocab, self.libraries, draft_map_schema())
        payload = self._ask(messages)

        new_libraries = {lib.domain: lib for lib in payload.libraries if lib.domain not in self.libraries}
        known = {**new_libraries, **self.libraries}
        maps: list[IsomorphismMap] = []
        issues: dict[str, list[MapIssue]] = {}
        for m in payload.maps:
            draft = _as_status(m, "provisional")
            for entry in [*draft.elements, *draft.processes, *draft.states]:
                entry.provenance = entry.provenance.model_copy(
                    update={"proposed_by": "curator", "confirmed_by": None, "confirmed_at": None}
                )
            maps.append(draft)
            library = known.get(draft.target_domain)
            # Check the draft as if it were confirmed, so injectivity is enforced before the user accepts it.
            found = validate_map(_as_status(draft, "confirmed"), self.vocab, library)
            if library is None:
                found.append(
                    MapIssue(code="role_unsupported", entry_id=None, message=f"no target library for {draft.target_domain!r}")
                )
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
            except (ValueError, ValidationError) as exc:
                last_error = exc
                attempt = [
                    *messages,
                    Message(role="assistant", content=reply),
                    Message(role="user", content=f"That reply could not be used: {exc}. Reply again with one valid JSON object only."),
                ]
        raise HostedModelError(f"curator gave no usable draft after a retry: {last_error}") from last_error

    def comment(self, proposal: Proposal, frame: Frame) -> str:
        return self.hosted.chat(curator_comment_messages(proposal, frame))


def apply_draft(draft: CuratorDraft, domain_key: str, accepted_targets: list[str], store: MapStore) -> list[IsomorphismMap]:
    validate_domain_key(domain_key)
    by_target = {m.target_domain: m for m in draft.maps}
    for target in accepted_targets:
        if target not in by_target:
            raise ValueError(f"draft has no map for target {target!r}")
        if draft.issues.get(target):
            raise ValueError(f"map for target {target!r} has unresolved issues")

    today = date.today()
    accepted = []
    for target in accepted_targets:
        m = _as_status(by_target[target], "confirmed")
        m.domain_key = domain_key
        m.source_domain = draft.source_domain
        for entry in [*m.elements, *m.processes, *m.states]:
            entry.provenance = entry.provenance.model_copy(update={"confirmed_by": "user", "confirmed_at": today})
        accepted.append(m)

    existing = store.libraries()
    needed = {m.target_domain for m in accepted}
    for lib in draft.libraries:
        if lib.domain in needed and lib.domain not in existing:
            store.save_library(lib)
    return [store.save_map(m) for m in accepted]
