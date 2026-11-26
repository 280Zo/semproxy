import logging
from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from semproxy.constraints import ConstraintInjector, Telemetry
from semproxy.decoder import Decoder, DecodedTurn
from semproxy.encoder import EncodedTurn, Encoder, LeakError, find_leaks, numbers_in, secrets_for
from semproxy.frame import Frame
from semproxy.laws import TargetLibrary
from semproxy.llm.base import HostedModel, HostedModelError, LocalModel, LocalModelError, Message
from semproxy.prompts import build_reasoning_messages, restatement_messages
from semproxy.roles import RoleVocabulary
from semproxy.schema import Constraint, Element, Process
from semproxy.screen import HarmScreen, RefusedError, ReleaseGateError
from semproxy.selector import FrameSelector, NoAdequateAnalogyError
from semproxy.session import SessionState, SessionStore, SwitchPolicy, TurnRecord, apply_switch
from semproxy.store import MapStore, Proposal, ProposalQueue
from semproxy.teacher import Teacher
from semproxy.verifier import CheckResult, Verifier, VerificationReport, check_dual_agreement

log = logging.getLogger(__name__)


class TurnResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_answer: str
    report: VerificationReport
    switch_proposed: bool
    proposals: list[Proposal]
    session_id: str


def _measurement_secrets(telemetry: Telemetry) -> set[str]:
    found: set[str] = set()
    for m in telemetry.measurements:
        found |= {m.name, str(m.value), f"{m.value:g}"}
    return found


def _merge_trailing_users(messages: list[Message]) -> list[Message]:
    """After a switch the history ends with the restated problem; fold the next turn into it."""
    if len(messages) >= 2 and messages[-1].role == "user" and messages[-2].role == "user":
        merged = Message(role="user", content=f"{messages[-2].content}\n\n{messages[-1].content}")
        return [*messages[:-2], merged]
    return messages


def _guard(messages: list[Message], frame: Frame, secrets: set[str]) -> None:
    """Last check on everything about to reach the hosted model, history included."""
    leaked = find_leaks("\n".join(m.content for m in messages), frame, secrets)
    if leaked:
        raise LeakError(leaked)


class SemanticProxy:
    def __init__(
        self,
        store: MapStore,
        queue: ProposalQueue,
        sessions: SessionStore,
        libraries: dict[str, TargetLibrary],
        vocab: RoleVocabulary,
        local: LocalModel,
        hosted_factory: Callable[[], HostedModel],
        switch_policy: SwitchPolicy | None = None,
        screen: HarmScreen | None = None,
    ):
        # Release gate: a real hosted model hides the topic from the provider's own safety checks,
        # so it is only allowed when the proxy screens requests itself.
        self.screen = screen
        self.hosted_factory = hosted_factory
        self._probe: HostedModel | None = self._gated(hosted_factory())
        self.store = store
        self.queue = queue
        self.sessions = sessions
        self.libraries = libraries
        self.local = local
        self.switch_policy = switch_policy or SwitchPolicy()
        self.teacher = Teacher(local, vocab, libraries)
        self.selector = FrameSelector(store, libraries, local, self.teacher)
        self.encoder = Encoder(local, self.teacher)
        self.decoder = Decoder(local, self.teacher)
        self.verifier = Verifier(local)
        self._hosted: dict[str, HostedModel] = {}

    # -- sessions -----------------------------------------------------------------------------

    def _screen(self, text: str, session_id: str | None) -> None:
        if self.screen is not None:
            verdict = self.screen.check(text, session_id)
            if not verdict.allowed:
                raise RefusedError(verdict.category or "unspecified")

    def start(self, domain_key: str, first_message: str) -> SessionState:
        self._screen(first_message, None)
        frame = self.selector.select(first_message, domain_key)
        state = self.sessions.create(domain_key, frame)
        self.sessions.save(state)
        return state

    def _gated(self, hosted: HostedModel) -> HostedModel:
        """Every hosted instance passes the release gate, not just the first one."""
        if self.screen is None and getattr(hosted, "is_test_double", False) is not True:
            raise ReleaseGateError("a real hosted model needs a harm screen")
        return hosted

    def _new_hosted(self) -> HostedModel:
        # The instance built for the release-gate probe serves the first session that needs one.
        if self._probe is not None:
            probe, self._probe = self._probe, None
            return probe
        return self._gated(self.hosted_factory())

    def _hosted_for(self, session_id: str) -> HostedModel:
        if session_id not in self._hosted:
            self._hosted[session_id] = self._new_hosted()
        return self._hosted[session_id]

    def _refresh_provisional(self, state: SessionState) -> None:
        latest = {p.id: p.status for p in self.queue.all(state.domain_key)}
        state.provisional = [p.model_copy(update={"status": latest.get(p.id, p.status)}) for p in state.provisional]

    def _queued_source_terms(self, domain_key: str) -> set[str]:
        """Source words from every queued proposal (any target, any status) are protected too."""
        found: set[str] = set()
        for p in self.queue.all(domain_key):
            found |= {p.entry.source, *getattr(p.entry, "source_aliases", [])}
        return found

    def _library(self, frame: Frame) -> TargetLibrary:
        return self.libraries[frame.map.target_domain]

    # -- one pass through the target world ------------------------------------------------------

    def _round_trip(
        self,
        user_text: str,
        frame: Frame,
        constraints: list[Constraint],
        secrets: set[str],
        session_id: str,
        history: list[Message],
        hosted: HostedModel,
    ) -> tuple[EncodedTurn, DecodedTurn, Frame, list[Message], str]:
        library = self._library(frame)
        encoded, frame = self.encoder.encode(user_text, frame, constraints, library, secrets, session_id)
        messages = _merge_trailing_users(build_reasoning_messages(encoded, library, history))
        _guard(messages, frame, secrets | secrets_for(frame, constraints))
        answer = hosted.chat(messages)
        decoded, frame = self.decoder.decode(answer, frame, session_id)
        return encoded, decoded, frame, [*messages, Message(role="assistant", content=answer)], answer

    def turn(self, session_id: str, user_text: str, telemetry: Telemetry | None = None, dual: bool = False) -> TurnResult:
        state = self.sessions.load(session_id)
        self._screen(user_text, session_id)
        self._refresh_provisional(state)
        frame = self.sessions.frame_for(state, self.store)
        telemetry = telemetry or Telemetry()
        constraints = ConstraintInjector().inject(telemetry, frame)
        state.secret_terms = sorted(set(state.secret_terms) | _measurement_secrets(telemetry) | numbers_in(user_text))
        secrets = set(state.secret_terms) | secrets_for(frame, constraints) | self._queued_source_terms(state.domain_key)

        encoded, decoded, frame, history, answer = self._round_trip(
            user_text, frame, constraints, secrets, session_id, state.hosted_history, self._hosted_for(session_id)
        )
        report = self.verifier.verify(encoded, decoded, frame, self._library(frame), constraints)
        proposals = [*encoded.proposals, *decoded.proposals]

        if dual:
            report, extra = self._dual_check(user_text, state, frame, telemetry, secrets, decoded, report)
            proposals += extra

        for proposal in proposals:
            self.queue.add(proposal)
        state.provisional.extend(proposals)
        state.hosted_history = history
        state.turns.append(
            TurnRecord(
                index=len(state.turns),
                user_text=user_text,
                target_text=encoded.target_text,
                hosted_text=answer,
                source_answer=decoded.source_text,
                report=report,
                frame_ref=state.current_frame_ref,
                proposal_count=len(proposals),
                at=datetime.now(),
            )
        )
        self.sessions.save(state)
        return TurnResult(
            source_answer=decoded.source_text,
            report=report,
            switch_proposed=self.switch_policy.should_switch(state),
            proposals=proposals,
            session_id=session_id,
        )

    def _dual_check(
        self,
        user_text: str,
        state: SessionState,
        frame: Frame,
        telemetry: Telemetry,
        secrets: set[str],
        decoded: DecodedTurn,
        report: VerificationReport,
    ) -> tuple[VerificationReport, list[Proposal]]:
        """Opt-in and advisory: a failure here is reported, never allowed to discard the primary answer."""

        def skipped(note: str) -> tuple[VerificationReport, list[Proposal]]:
            result = CheckResult(name="dual_analogy", status="skipped", note=note)
            return report.model_copy(update={"results": [*report.results, result]}), []

        try:
            alt = self.selector.select(user_text, state.domain_key, exclude={frame.map.target_domain})
        except NoAdequateAnalogyError:
            return skipped("no second analogy is available")
        except LocalModelError:
            return skipped("the local model could not select a second analogy")
        try:
            alt_constraints = ConstraintInjector().inject(telemetry, alt)
        except ValueError:
            return skipped("the second analogy cannot use these measurements")
        try:
            alt_encoded, alt_decoded, _, _, _ = self._round_trip(
                user_text, alt, alt_constraints, secrets | secrets_for(alt, alt_constraints), state.session_id, [],
                self._new_hosted(),
            )
        except LeakError:
            return skipped("the second analogy could not be written without leaking")
        except (HostedModelError, LocalModelError) as exc:
            log.warning("dual-analogy check failed: %s", type(exc).__name__)
            return skipped("the second analogy's round trip failed")
        result = check_dual_agreement(decoded.source_relations, alt_decoded.source_relations)
        return report.model_copy(update={"results": [*report.results, result]}), [*alt_encoded.proposals, *alt_decoded.proposals]

    # -- switching analogies ------------------------------------------------------------------

    def switch(self, session_id: str, target_domain: str | None = None) -> SessionState:
        state = self.sessions.load(session_id)
        self._refresh_provisional(state)
        current = state.current_frame_ref.target_domain
        history = "\n\n".join(f"Question: {t.user_text}\nAnswer: {t.source_answer}" for t in state.turns)
        restated = self.local.complete_text(restatement_messages(history)).strip()

        if target_domain is not None:
            m = self.store.latest(state.domain_key, target_domain)
            if m is None or target_domain == current:
                raise ValueError(f"no other confirmed map for target {target_domain!r}")
            new_frame = Frame(m)
        else:
            new_frame = self.selector.select(restated, state.domain_key, exclude={current})
        pending = tuple(p.entry for p in state.provisional
                        if p.target_domain == new_frame.map.target_domain and p.status != "rejected"
                        and isinstance(p.entry, (Element, Process)))
        new_frame = Frame(new_frame.map, pending)

        secrets = set(state.secret_terms) | secrets_for(new_frame)
        library = self._library(new_frame)
        encoded, new_frame = self.encoder.encode(restated, new_frame, [], library, secrets, session_id)
        opening = build_reasoning_messages(encoded, library, [])
        _guard(opening, new_frame, secrets)
        system = opening[0]
        for proposal in encoded.proposals:
            self.queue.add(proposal)
        state = apply_switch(state, new_frame, encoded.target_text, system)
        state.provisional = [*state.provisional, *encoded.proposals]
        self._hosted[session_id] = self._new_hosted()
        self.sessions.save(state)
        return state
