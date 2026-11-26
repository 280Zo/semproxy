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
    for gone in ["capacitor", "supply wire", "electrical"]:
        assert gone not in text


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
