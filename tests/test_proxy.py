import pytest
from conftest import electrical_variant

from semproxy.constraints import Measurement, Telemetry
from semproxy.relations import Extraction, Relation
from semproxy.selector import UnknownDomainError
from semproxy.verifier import check_dual_agreement


def _x(relations=(), terms=(), mechanisms=()):
    return Extraction(relations=list(relations), terms=list(terms), numeric_claims=[], mechanisms=list(mechanisms))


def _act(obj):
    return Relation(subject="operator", predicate="raise_limit", object=obj, kind="action", action="raise_limit")


def _state(subject, obj):
    return Relation(subject=subject, predicate="overflows", object=obj, kind="state")


START = _x(terms=["event stream", "storage array", "writer"])
ENC = _x(relations=[Relation(subject="event stream", predicate="fills", object="storage array", kind="process"),
                    Relation(subject="storage array", predicate="writes out", object="writer", kind="process")],
         terms=["event stream", "storage array", "writer"])
REALIZE = "The feed pipe fills the tank, and the tank drains into the drain."
ANSWER = "The tank overflows the tank rim. Raise the tank rim."
DEC = _x(relations=[_state("tank", "tank rim"), _act("tank rim")], terms=["tank", "tank rim"], mechanisms=["overflow"])
PROSE = "The storage array overflows its capacity limit. Raise the capacity limit."
REREAD = _x(relations=[_state("storage array", "capacity limit"), _act("capacity limit")])
TURN = [ENC, REALIZE, DEC, PROSE, REREAD]
TELEMETRY = Telemetry(measurements=[Measurement(name="disk_used", value=46, unit="TB"),
                                    Measurement(name="disk_total", value=50, unit="TB")])


def _sent(hosted):
    return "\n".join(m.content for call in hosted.calls for m in call)


def test_turn_end_to_end_and_hosted_never_sees_source(proxy_env_factory):
    p, local, made = proxy_env_factory([START, *TURN], [[ANSWER]])
    st = p.start("data-capture", "The event stream fills the storage array")
    r = p.turn(st.session_id, "The event stream fills the storage array faster than the writer drains it", telemetry=TELEMETRY)
    sent = _sent(made[0]).lower()
    for banned in ["storage array", "event stream", "writer", "data-capture", "data capture", "46", "50", "disk_used", "tb"]:
        assert f" {banned} " not in f" {sent} ".replace(".", " ").replace(",", " ")
    assert "0.92" in sent
    assert r.source_answer == PROSE
    assert r.report.ok and r.report.result("quantitative").status == "passed"
    assert r.report.result("role_consistency").status == "passed"
    assert r.switch_proposed is False and local.calls and len(made) == 1


def test_second_turn_reuses_frame_and_history(proxy_env_factory):
    p, _, made = proxy_env_factory([START, *TURN, *TURN], [[ANSWER, ANSWER]])
    st = p.start("data-capture", "x")
    p.turn(st.session_id, "first")
    p.turn(st.session_id, "second")
    second_call = made[0].calls[1]
    assert [m.role for m in second_call] == ["system", "user", "assistant", "user"]
    assert second_call[2].content == ANSWER
    state = p.sessions.load(st.session_id)
    assert len(state.frame_history) == 1 and len(state.turns) == 2


def test_turn_resumes_in_a_new_process_by_resending_history(proxy_env_factory):
    p, _, made = proxy_env_factory([START, *TURN], [[ANSWER]])
    st = p.start("data-capture", "x")
    p.turn(st.session_id, "first")
    p2, _, made2 = proxy_env_factory([*TURN], [[ANSWER]])
    p2.turn(st.session_id, "second")
    assert [m.role for m in made2[0].calls[0]] == ["system", "user", "assistant", "user"]


def test_unknown_domain_requires_curator(proxy_env_factory):
    p, local, _ = proxy_env_factory()
    with pytest.raises(UnknownDomainError):
        p.start("never-seen", "x")
    assert local.calls == []


def test_new_terms_are_queued_without_blocking(proxy_env_factory):
    from semproxy.teacher import TermProposal

    throttle = Relation(subject="throttle", predicate="limits", object="event stream", kind="causal")
    enc = _x(relations=[*ENC.relations, throttle], terms=[*ENC.terms, "throttle"])
    proposal = TermProposal(role="resistance", target_term="valve", source_term="throttle", rationale="limits flow")
    p, _, made = proxy_env_factory([START, enc, proposal, REALIZE, DEC, PROSE, REREAD], [[ANSWER]])
    st = p.start("data-capture", "x")
    r = p.turn(st.session_id, "a throttle limits the stream")
    assert [x.entry.target for x in r.proposals] == ["valve"]
    assert [x.id for x in p.queue.pending("data-capture")] == [r.proposals[0].id]
    assert p.sessions.load(st.session_id).turns[0].proposal_count == 1
    assert "throttle" not in _sent(made[0]).lower()


REALIZE_E = "The supply wire charges the capacitor, and the capacitor discharges into the load."
DEC_E = _x(relations=[_state("capacitor", "breakdown voltage"), _act("breakdown voltage")])
TURN_E = [ENC, REALIZE_E, DEC_E, PROSE, REREAD]


def test_switch_uses_fresh_hosted_session(proxy_env_factory, sample_map):
    restated = "The event stream fills the storage array faster than the writer empties it."
    p, _, made = proxy_env_factory(
        [START, *TURN_E, restated, ENC, REALIZE, *TURN],
        [["Raise the breakdown voltage."], [ANSWER]], extra_maps=[electrical_variant(sample_map)])
    st = p.start("data-capture", "x")
    # Both maps cover every term, so the tie goes to the alphabetically first target.
    assert p.sessions.load(st.session_id).current_frame_ref.target_domain == "electrical"
    p.turn(st.session_id, "first")
    switched = p.switch(st.session_id, "hydraulics")
    assert switched.current_frame_ref.target_domain == "hydraulics" and len(switched.frame_history) == 2
    p.turn(st.session_id, "next")
    call = made[1].calls[0]
    assert call[0].role == "system" and "hydraulics" in call[0].content
    assert [m.role for m in call] == ["system", "user"]
    text = "\n".join(m.content for m in call).lower()
    for gone in ["capacitor", "supply wire", "electrical", "event stream", "storage array", "writer", "data-capture", "data capture"]:
        assert gone not in text


def test_switch_without_a_target_selects_another_analogy(proxy_env_factory, sample_map):
    p, _, _ = proxy_env_factory([START, "restated", START, ENC, REALIZE], [], extra_maps=[electrical_variant(sample_map)])
    st = p.start("data-capture", "x")
    assert p.switch(st.session_id).current_frame_ref.target_domain == "hydraulics"


def test_switch_protects_measurements_from_earlier_turns(proxy_env_factory, sample_map):
    # The restated problem carries a raw value from an earlier turn; the relation holding it is dropped.
    leaky = _x(relations=[Relation(subject="event stream", predicate="peaks at 4600", object="storage array", kind="causal")])
    restated = "The event stream peaks at 4600 into the storage array."
    tel = Telemetry(measurements=[Measurement(name="peak_rate", value=4600, unit="ev")])
    p, _, _ = proxy_env_factory([START, *TURN_E, restated, leaky], [["Raise the breakdown voltage."]],
                                extra_maps=[electrical_variant(sample_map)])
    st = p.start("data-capture", "x")
    p.turn(st.session_id, "first", telemetry=tel)
    assert "4600" in p.sessions.load(st.session_id).secret_terms
    before = p.sessions.load(st.session_id)
    turn = p.switch(st.session_id, "hydraulics")
    hosted_text = "\n".join(m.content for m in turn.hosted_history)
    assert "4600" not in hosted_text
    assert len(before.frame_history) == 1


def test_proxy_guard_blocks_a_leak_in_history_and_saves_nothing(proxy_env_factory):
    from semproxy.encoder import LeakError
    from semproxy.llm import Message

    p, _, made = proxy_env_factory([START, ENC, REALIZE], [[ANSWER]])
    st = p.start("data-capture", "x")
    state = p.sessions.load(st.session_id)
    state.hosted_history = [Message(role="system", content="s"), Message(role="user", content="about the storage array"),
                            Message(role="assistant", content="ok")]
    p.sessions.save(state)
    with pytest.raises(LeakError):
        p.turn(st.session_id, "q")
    assert made == [] or made[0].calls == []
    assert p.sessions.load(st.session_id).turns == []


def test_hosted_failure_leaves_session_and_queue_untouched(proxy_env_factory):
    from semproxy.llm import HostedModelError
    from semproxy.teacher import TermProposal

    class Down:
        is_test_double = True

        def chat(self, messages):
            raise HostedModelError("down")

    throttle = Relation(subject="throttle", predicate="limits", object="event stream", kind="causal")
    enc = _x(relations=[*ENC.relations, throttle], terms=[*ENC.terms, "throttle"])
    proposal = TermProposal(role="resistance", target_term="valve", source_term="throttle", rationale="")
    p, _, _ = proxy_env_factory([START, enc, proposal, REALIZE], hosted_factory=lambda: Down())
    st = p.start("data-capture", "x")
    with pytest.raises(HostedModelError):
        p.turn(st.session_id, "q")
    after = p.sessions.load(st.session_id)
    assert after.turns == [] and after.provisional == [] and after.hosted_history == []
    assert p.queue.pending("data-capture") == []


def test_rejected_proposal_is_refreshed_and_dropped_from_the_frame(proxy_env_factory):
    from semproxy.teacher import TermProposal

    throttle = Relation(subject="throttle", predicate="limits", object="event stream", kind="causal")
    enc = _x(relations=[*ENC.relations, throttle], terms=[*ENC.terms, "throttle"])
    proposal = TermProposal(role="resistance", target_term="valve", source_term="throttle", rationale="")
    p, _, _ = proxy_env_factory([START, enc, proposal, REALIZE, DEC, PROSE, REREAD, *TURN], [[ANSWER, ANSWER]])
    st = p.start("data-capture", "x")
    first = p.turn(st.session_id, "a throttle limits the stream")
    p.queue.resolve(first.proposals[0].id, "reject", p.store)
    p.turn(st.session_id, "again")
    state = p.sessions.load(st.session_id)
    assert state.provisional[0].status == "rejected"
    assert p.sessions.frame_for(state, p.store).lookup("valve", "target") is None


def test_dual_disagreement_is_flagged_through_the_proxy(proxy_env_factory, sample_map):
    other = _x(relations=[_state("tank", "tank rim"), _act("pipe rating")])
    local = [START, *TURN_E, START, ENC, REALIZE, other, "Raise the bandwidth limit."]
    p, _, _ = proxy_env_factory(local, [["Raise the breakdown voltage."], ["Raise the pipe rating."]],
                                extra_maps=[electrical_variant(sample_map)])
    st = p.start("data-capture", "x")
    r = p.turn(st.session_id, "q", dual=True)
    assert r.report.result("dual_analogy").flags[0].severity == "warn"


def test_unit_mismatch_on_the_second_analogy_keeps_the_primary_answer(proxy_env_factory, sample_map):
    from semproxy.schema import QuantityBinding

    hydraulics_v2 = sample_map.model_copy(deep=True)
    hydraulics_v2.elements[0].quantities = [QuantityBinding(ratio="fill", numerator="disk_used", denominator="raw_total")]
    tel = Telemetry(measurements=[Measurement(name="disk_used", value=46, unit="TB"),
                                  Measurement(name="disk_total", value=50, unit="TB"),
                                  Measurement(name="raw_total", value=9000, unit="GB")])
    p, _, _ = proxy_env_factory([START, *TURN_E, START], [["Raise the breakdown voltage."]],
                                extra_maps=[electrical_variant(sample_map), hydraulics_v2])
    st = p.start("data-capture", "x")
    r = p.turn(st.session_id, "q", telemetry=tel, dual=True)
    assert r.source_answer == PROSE
    assert r.report.result("dual_analogy").status == "skipped"
    assert len(p.sessions.load(st.session_id).turns) == 1


def test_numbers_typed_in_a_message_are_remembered_for_later_switches(proxy_env_factory):
    p, _, _ = proxy_env_factory([START, *TURN], [[ANSWER]])
    st = p.start("data-capture", "x")
    p.turn(st.session_id, "The storage array reached 46000 GB.")
    assert "46000" in p.sessions.load(st.session_id).secret_terms


def test_failed_dual_round_trip_keeps_the_primary_answer(proxy_env_factory, sample_map):
    from semproxy.llm import HostedModelError

    class Down:
        is_test_double = True

        def chat(self, messages):
            raise HostedModelError("down")

    hosted = iter([None, Down()])
    from semproxy.llm import ScriptedHosted

    first = ScriptedHosted(["Raise the breakdown voltage."])
    p, _, _ = proxy_env_factory([START, *TURN_E, START, ENC, REALIZE], extra_maps=[electrical_variant(sample_map)],
                                hosted_factory=lambda: first if next(hosted) is None else Down())
    st = p.start("data-capture", "x")
    r = p.turn(st.session_id, "q", dual=True)
    assert r.source_answer == PROSE
    assert r.report.result("dual_analogy").status == "skipped"
    assert len(p.sessions.load(st.session_id).turns) == 1


def test_dual_check_appends_result(proxy_env_factory, sample_map):
    local = [START, *TURN_E, START, ENC, REALIZE, DEC, PROSE]
    p, _, made = proxy_env_factory(local, [["Raise the breakdown voltage."], [ANSWER]],
                                   extra_maps=[electrical_variant(sample_map)])
    st = p.start("data-capture", "x")
    r = p.turn(st.session_id, "q", dual=True)
    dual = r.report.result("dual_analogy")
    assert dual is not None and dual.status == "passed"
    assert len(made) == 2 and made[1].calls[0][0].content != made[0].calls[0][0].content


def test_dual_check_skipped_without_second_analogy(proxy_env_factory):
    p, _, _ = proxy_env_factory([START, *TURN, START], [[ANSWER]])
    st = p.start("data-capture", "x")
    r = p.turn(st.session_id, "q", dual=True)
    assert r.report.result("dual_analogy").status == "skipped"


def test_dual_agreement_scores():
    a = [_act("capacity limit")]
    assert check_dual_agreement(a, a).status == "passed"
    assert check_dual_agreement(a, [_act("bandwidth limit")]).flags[0].severity == "warn"
    assert check_dual_agreement([], []).status == "skipped"
