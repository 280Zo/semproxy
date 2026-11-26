import json
from datetime import datetime, timedelta

import pytest

from semproxy.frame import Frame, FrameRef
from semproxy.llm import Message
from semproxy.session import SessionState, SessionStore, SwitchPolicy, TurnRecord, apply_switch
from semproxy.store import InvalidKeyError, MapStore, Proposal
from semproxy.verifier import CheckResult, Flag, VerificationReport

REF = FrameRef(map_id="data-capture-hydraulics", version=1, target_domain="hydraulics")


def _report(checked, flagged):
    flags = [Flag(check="mechanism", severity="warn", claim="m", reason="r") for _ in range(flagged)]
    return VerificationReport(results=[CheckResult(name="mechanism", status="flagged" if flags else "passed",
                                                   flags=flags, checked=checked)])


def _turn(i, checked=5, flagged=0, proposals=0, at=None):
    return TurnRecord(index=i, user_text="u", target_text="t", hosted_text="h", source_answer="a",
                      report=_report(checked, flagged), frame_ref=REF, proposal_count=proposals,
                      at=at or datetime(2026, 11, 26) + timedelta(minutes=i))


def test_frame_persists_across_turns(tmp_path, sample_map):
    ms = MapStore(tmp_path)
    m = ms.save_map(sample_map)
    ss = SessionStore(tmp_path)
    st = ss.create("data-capture", Frame(m))
    ss.save(st)
    again = ss.load(st.session_id)
    assert ss.frame_for(again, ms).ref == FrameRef(map_id=m.map_id, version=1, target_domain="hydraulics")
    assert again == st


def test_frame_ref_stays_pinned_after_new_map_version(tmp_path, sample_map):
    ms = MapStore(tmp_path)
    ms.save_map(sample_map)
    ss = SessionStore(tmp_path)
    st = ss.create("data-capture", Frame(ms.latest("data-capture", "hydraulics")))
    ms.save_map(sample_map)
    assert ss.frame_for(st, ms).ref.version == 1


def test_frame_for_includes_pending_provisional_entries_for_the_current_target(tmp_path, sample_map):
    ms = MapStore(tmp_path)
    ms.save_map(sample_map)
    ss = SessionStore(tmp_path)
    st = ss.create("data-capture", Frame(ms.latest("data-capture", "hydraulics")))
    valve = sample_map.elements[1].model_copy(update={"id": "prov-1", "source": "throttle", "target": "valve", "status": "provisional"})
    other = valve.model_copy(update={"id": "prov-2", "source": "x", "target": "resistor"})
    st.provisional = [
        Proposal(id="p1", domain_key="data-capture", target_domain="hydraulics", entry=valve, rationale="", session_id=st.session_id, created_at=datetime.now()),
        Proposal(id="p2", domain_key="data-capture", target_domain="electrical", entry=other, rationale="", session_id=st.session_id, created_at=datetime.now()),
        Proposal(id="p3", domain_key="data-capture", target_domain="hydraulics", entry=valve.model_copy(update={"id": "prov-3", "source": "y", "target": "weir"}),
                 rationale="", session_id=st.session_id, created_at=datetime.now(), status="rejected"),
    ]
    frame = ss.frame_for(st, ms)
    assert frame.lookup("valve", "target") is not None
    assert frame.lookup("resistor", "target") is None and frame.lookup("weir", "target") is None


def test_confirmed_additions_stay_in_a_pinned_session(tmp_path, sample_map):
    ms = MapStore(tmp_path)
    ms.save_map(sample_map)
    ss = SessionStore(tmp_path)
    st = ss.create("data-capture", Frame(ms.latest("data-capture", "hydraulics")))
    valve = sample_map.elements[1].model_copy(update={"id": "prov-1", "source": "throttle", "target": "valve", "status": "provisional"})
    st.provisional = [Proposal(id="p1", domain_key="data-capture", target_domain="hydraulics", entry=valve, rationale="",
                               session_id=st.session_id, created_at=datetime.now(), status="confirmed")]
    assert ss.frame_for(st, ms).lookup("valve", "target") is not None


def test_convergence_rejects_empty_window(tmp_path):
    with pytest.raises(ValueError):
        SessionStore(tmp_path).convergence("data-capture", last_n=0)


def test_switch_policy_and_apply_switch(tmp_path, sample_map):
    state = SessionState(session_id="a" * 32, domain_key="data-capture", frame_history=[REF],
                         hosted_history=[Message(role="system", content="old"), Message(role="user", content="x")],
                         turns=[_turn(0, flagged=2), _turn(1, flagged=1), _turn(2, flagged=1)], created_at=datetime.now())
    assert SwitchPolicy().should_switch(state) is True
    calm = state.model_copy(update={"turns": [_turn(0, flagged=1), _turn(1), _turn(2, flagged=1)]})
    assert SwitchPolicy().should_switch(calm) is False
    nothing = state.model_copy(update={"turns": [_turn(0, checked=0)]})
    assert SwitchPolicy().should_switch(nothing) is False
    old_window = state.model_copy(update={"turns": [_turn(0, flagged=5), _turn(1), _turn(2), _turn(3)]})
    assert SwitchPolicy().should_switch(old_window) is False

    new = Frame(sample_map.model_copy(update={"target_domain": "electrical", "map_id": "e"}))
    system = Message(role="system", content="new system")
    switched = apply_switch(state, new, "restated", system)
    assert len(switched.frame_history) == 2 and switched.current_frame_ref.target_domain == "electrical"
    assert switched.hosted_history == [system, Message(role="user", content="restated")]
    assert len(state.frame_history) == 1 and state.hosted_history[0].content == "old"


def test_load_rejects_path_tricks(tmp_path):
    for bad in ["../../etc/passwd", "A" * 32, "abc", "g" * 32]:
        with pytest.raises(InvalidKeyError):
            SessionStore(tmp_path).load(bad)


def test_create_rejects_bad_domain_key(tmp_path, sample_map):
    with pytest.raises(InvalidKeyError):
        SessionStore(tmp_path).create("../x", Frame(sample_map))


def test_convergence_share(tmp_path, sample_map):
    ss = SessionStore(tmp_path)
    assert ss.convergence("data-capture") is None
    a = ss.create("data-capture", Frame(sample_map))
    a.turns = [_turn(0, proposals=1), _turn(1, proposals=0)]
    b = ss.create("data-capture", Frame(sample_map))
    b.turns = [_turn(2, proposals=0), _turn(3, proposals=2)]
    other = ss.create("other-domain", Frame(sample_map))
    other.turns = [_turn(4, proposals=9)]
    for s in (a, b, other):
        ss.save(s)
    assert ss.convergence("data-capture") == 0.5
    assert ss.convergence("data-capture", last_n=1) == 1.0


def test_saved_session_is_plain_json(tmp_path, sample_map):
    ss = SessionStore(tmp_path)
    st = ss.create("data-capture", Frame(sample_map))
    ss.save(st)
    data = json.loads((tmp_path / "sessions" / f"{st.session_id}.json").read_text())
    assert data["domain_key"] == "data-capture" and data["frame_history"][0]["version"] == 1
