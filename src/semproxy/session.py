import re
import uuid
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from semproxy.frame import Frame, FrameRef
from semproxy.llm.base import Message
from semproxy.schema import Element, Process
from semproxy.store import InvalidKeyError, MapStore, Proposal, _atomic_write, validate_domain_key
from semproxy.verifier.report import VerificationReport

_SESSION_ID = re.compile(r"^[0-9a-f]{32}$")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TurnRecord(_Model):
    index: int
    user_text: str
    target_text: str
    hosted_text: str
    source_answer: str
    report: VerificationReport
    frame_ref: FrameRef
    proposal_count: int
    at: datetime


class SessionState(_Model):
    session_id: str
    domain_key: str
    frame_history: list[FrameRef]
    provisional: list[Proposal] = []
    hosted_history: list[Message] = []
    # Measurement names and raw values seen in this session, kept so later switches can protect them too.
    secret_terms: list[str] = []
    turns: list[TurnRecord] = []
    created_at: datetime

    @property
    def current_frame_ref(self) -> FrameRef:
        return self.frame_history[-1]


def _validate_session_id(session_id: str) -> str:
    if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
        raise InvalidKeyError(f"invalid session id: {session_id!r}")
    return session_id


class SessionStore:
    def __init__(self, root: Path):
        self.root = Path(root) / "sessions"

    def _path(self, session_id: str) -> Path:
        return self.root / f"{_validate_session_id(session_id)}.json"

    def create(self, domain_key: str, frame: Frame) -> SessionState:
        validate_domain_key(domain_key)
        return SessionState(
            session_id=uuid.uuid4().hex,
            domain_key=domain_key,
            frame_history=[frame.ref],
            created_at=datetime.now(),
        )

    def load(self, session_id: str) -> SessionState:
        return SessionState.model_validate_json(self._path(session_id).read_text(encoding="utf-8"))

    def save(self, state: SessionState) -> None:
        _atomic_write(self._path(state.session_id), state.model_dump_json(indent=2))

    def frame_for(self, state: SessionState, store: MapStore) -> Frame:
        """The pinned map version plus the session's pending and confirmed additions for that target."""
        ref = state.current_frame_ref
        m = store.get(state.domain_key, ref.target_domain, ref.version)
        if m.map_id != ref.map_id:
            raise ValueError(f"stored map {m.map_id!r} does not match the session's {ref.map_id!r}")
        entries = tuple(
            p.entry
            for p in state.provisional
            # Confirmed entries stay too: the session is pinned to a map version that predates them (spec §9).
            if p.target_domain == ref.target_domain and p.status != "rejected" and isinstance(p.entry, (Element, Process))
        )
        return Frame(m, entries)

    def convergence(self, domain_key: str, last_n: int = 20) -> float | None:
        """Share of the domain's most recent turns that needed a new term proposal (spec §10)."""
        validate_domain_key(domain_key)
        if last_n < 1:
            raise ValueError("last_n must be at least 1")
        if not self.root.is_dir():
            return None
        turns: list[TurnRecord] = []
        for path in self.root.glob("*.json"):
            if not _SESSION_ID.fullmatch(path.stem):
                continue
            state = SessionState.model_validate_json(path.read_text(encoding="utf-8"))
            if state.domain_key == domain_key:
                turns.extend(state.turns)
        if not turns:
            return None
        recent = sorted(turns, key=lambda t: t.at)[-last_n:]
        return sum(1 for t in recent if t.proposal_count > 0) / len(recent)


class SwitchPolicy:
    """Suggest a new analogy when too many of the mechanisms the answers rely on are flagged."""

    def __init__(self, window: int = 3, max_flag_ratio: float = 0.2):
        self.window = window
        self.max_flag_ratio = max_flag_ratio

    def should_switch(self, state: SessionState) -> bool:
        flagged = checked = 0
        for turn in state.turns[-self.window:]:
            result = turn.report.result("mechanism")
            if result is None:
                continue
            checked += result.checked
            flagged += sum(1 for f in result.flags if f.severity in ("warn", "error"))
        return checked > 0 and flagged / checked > self.max_flag_ratio


def apply_switch(state: SessionState, new_frame: Frame, restated_target_text: str, system_message: Message) -> SessionState:
    """Move the session to a new frame with a fresh hosted history (spec §16)."""
    return state.model_copy(
        update={
            "frame_history": [*state.frame_history, new_frame.ref],
            "hosted_history": [system_message, Message(role="user", content=restated_target_text)],
        },
        deep=True,
    )
