from verifier_helpers import decoded_with

from semproxy.llm import LocalModelError, ScriptedLocal
from semproxy.relations import Extraction, NumericClaim, Relation
from semproxy.schema import Condition, Constraint
from semproxy.verifier import (
    JudgeVerdict,
    check_mechanisms,
    check_quantitative,
    check_role_consistency,
    check_round_trip,
    check_unmapped,
    run_judge,
)

OVERFLOWS = Relation(subject="tank", predicate="overflows", object="tank rim", kind="state")
FULL = [Constraint(id="e1.fill", ratio="fill", of="e1", value=1.05, source_basis="t")]


def _act(action, obj):
    return Relation(subject="operator", predicate=action, object=obj, kind="action", action=action)


# Role consistency: the "stronger pipe vs bigger tank" check

def test_rupture_fix_for_overflow_is_role_error(sample_frame):
    d = decoded_with(sample_frame, relations=[OVERFLOWS, _act("raise_limit", "pipe rating")])
    r = check_role_consistency(d, sample_frame, [])
    assert r.status == "flagged" and r.flags[0].severity == "error"


def test_bigger_tank_for_overflow_passes(sample_frame):
    d = decoded_with(sample_frame, relations=[OVERFLOWS, _act("raise_limit", "tank rim")])
    assert check_role_consistency(d, sample_frame, []).status == "passed"


def test_failure_detected_from_measured_state_without_being_named(sample_frame):
    d = decoded_with(sample_frame, relations=[_act("raise_limit", "pipe rating")])
    assert check_role_consistency(d, sample_frame, FULL).flags[0].severity == "error"
    healthy = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.4, source_basis="t")]
    r = check_role_consistency(d, sample_frame, healthy)
    assert [f.severity for f in r.flags] == ["info"] and r.checked == 0


def test_naming_both_limits_in_a_causal_sentence_does_not_excuse_the_wrong_fix(sample_frame):
    d = decoded_with(sample_frame, relations=[
        Relation(subject="pipe rating", predicate="limits", object="feed pipe", kind="causal"),
        OVERFLOWS, _act("raise_limit", "pipe rating")])
    assert [f.severity for f in check_role_consistency(d, sample_frame, []).flags] == ["error"]


def test_a_limit_mentioned_in_a_state_without_its_governed_part_is_not_active(sample_frame):
    d = decoded_with(sample_frame, relations=[
        Relation(subject="tank", predicate="overflows", object="pipe rating", kind="state"),
        _act("raise_limit", "pipe rating")])
    assert check_role_consistency(d, sample_frame, []).flags[0].severity == "info"


def test_naming_a_failure_state_activates_its_limit(sample_frame):
    d = decoded_with(sample_frame, relations=[Relation(subject="tank", predicate="is", object="tank full", kind="state"),
                                              _act("raise_limit", "pipe rating")])
    assert check_role_consistency(d, sample_frame, []).flags[0].severity == "error"


def test_recovery_transition_does_not_make_the_normal_state_a_failure(sample_frame):
    from semproxy.frame import Frame
    from semproxy.schema import Transition

    m = sample_frame.map.model_copy(deep=True)
    m.transitions.append(Transition(from_id="s1", to_id="s0", trigger=Condition(expr="e1.fill < 1")))
    frame = Frame(m)
    healthy = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.4, source_basis="t")]
    d = decoded_with(frame, relations=[_act("raise_limit", "pipe rating")])
    assert check_role_consistency(d, frame, healthy).flags[0].severity == "info"


def test_unresolvable_and_unchecked_actions_are_flagged(sample_frame):
    d = decoded_with(sample_frame, relations=[OVERFLOWS, _act("raise_limit", "spillway"), _act("add", "tank rim")])
    r = check_role_consistency(d, sample_frame, [])
    assert sorted(f.severity for f in r.flags) == ["info", "warn"] and r.checked == 0
    assert check_role_consistency(decoded_with(sample_frame, relations=[OVERFLOWS]), sample_frame, []).status == "skipped"


def test_increase_on_a_limit_counts_as_connected_through_governs(sample_frame):
    d = decoded_with(sample_frame, relations=[OVERFLOWS, _act("increase", "tank rim")])
    assert check_role_consistency(d, sample_frame, []).status == "passed"


def test_unresolvable_numeric_claim_warns(sample_frame):
    c = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.92, source_basis="t")]
    d = decoded_with(sample_frame, numeric_claims=[NumericClaim(element="spillway", ratio="fill", value=0.5)])
    assert check_quantitative(d, sample_frame, c).flags[0].severity == "warn"


def test_increase_on_connected_part_passes_and_unconnected_warns(sample_frame):
    near = decoded_with(sample_frame, relations=[OVERFLOWS, _act("increase", "drain")])
    assert check_role_consistency(near, sample_frame, []).status == "passed"
    m = sample_frame.map.model_copy(deep=True)
    m.processes = [p for p in m.processes if p.id != "p2"]
    from semproxy.frame import Frame

    far_frame = Frame(m)
    far = decoded_with(far_frame, relations=[OVERFLOWS, _act("increase", "drain")])
    assert [f.severity for f in check_role_consistency(far, far_frame, []).flags] == ["warn"]


# Mechanisms

def test_breakpoint_mechanism_is_error(sample_frame, libs):
    r = check_mechanisms(decoded_with(sample_frame, mechanisms=["Water Hammer"]), sample_frame, libs["hydraulics"], [])
    assert [f.severity for f in r.flags] == ["error"] and r.checked == 1


def test_breakpoint_matched_through_alias(sample_frame, libs):
    r = check_mechanisms(decoded_with(sample_frame, mechanisms=["hydraulic shock"]), sample_frame, libs["hydraulics"], [])
    assert r.flags[0].severity == "error"


def test_known_mechanism_with_roles_passes_and_unknown_warns(sample_frame, libs):
    assert check_mechanisms(decoded_with(sample_frame, mechanisms=["overflow"]), sample_frame, libs["hydraulics"], []).status == "passed"
    r = check_mechanisms(decoded_with(sample_frame, mechanisms=["cavitation"]), sample_frame, libs["hydraulics"], [])
    assert [f.severity for f in r.flags] == ["warn"]


def test_mechanism_needing_a_missing_role_is_error(sample_frame, libs):
    r = check_mechanisms(decoded_with(sample_frame, mechanisms=["rupture"]), sample_frame, libs["hydraulics"], [])
    assert r.flags[0].severity == "error" and "effort" in r.flags[0].reason


def test_mechanism_validity_out_of_range_warns_and_unknown_quantity_is_noted(sample_frame, libs):
    m = sample_frame.map.model_copy(deep=True)
    m.elements[0].validity = [Condition(expr="e1.fill < 1"), Condition(expr="e9.speed < 2")]
    from semproxy.frame import Frame

    frame = Frame(m)
    r = check_mechanisms(decoded_with(frame, mechanisms=["overflow"]), frame, libs["hydraulics"], FULL)
    assert [f.severity for f in r.flags] == ["warn"] and "e9.speed" in r.note


# Quantitative

def test_quantitative_contradiction(sample_frame):
    c = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.92, source_basis="t")]
    r = check_quantitative(decoded_with(sample_frame, numeric_claims=[NumericClaim(element="tank", ratio="fill", value=0.5)]), sample_frame, c)
    assert r.status == "flagged"
    assert check_quantitative(decoded_with(sample_frame), sample_frame, []).status == "skipped"
    close = decoded_with(sample_frame, numeric_claims=[NumericClaim(element="tank", ratio="fill", value=0.95)])
    assert check_quantitative(close, sample_frame, c).status == "passed"


def test_quantitative_claim_that_breaks_validity_warns(sample_frame):
    m = sample_frame.map.model_copy(deep=True)
    m.elements[0].validity = [Condition(expr="e1.fill < 1")]
    from semproxy.frame import Frame

    frame = Frame(m)
    c = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.5, source_basis="t")]
    d = decoded_with(frame, numeric_claims=[NumericClaim(element="tank", ratio="fill", value=1.2)])
    assert any("valid range" in f.reason for f in check_quantitative(d, frame, c).flags)


# Unmapped

def test_unmapped_terms_warn_and_provisional_relations_are_noted(sample_frame):
    valve = sample_frame.map.elements[1].model_copy(update={"id": "prov-1", "source": "throttle", "target": "valve",
                                                            "role": "resistance", "status": "provisional"})
    frame = sample_frame.with_provisional(valve)
    d = decoded_with(frame, relations=[Relation(subject="valve", predicate="limits", object="feed pipe", kind="causal")],
                     unmapped=["weir"])
    r = check_unmapped(d, frame)
    assert sorted(f.severity for f in r.flags) == ["info", "warn"]
    assert check_unmapped(decoded_with(sample_frame), sample_frame).status == "passed"


# Round trip

def test_round_trip_passes_when_relations_survive_and_warns_when_lost(sample_frame):
    fills = Relation(subject="feed pipe", predicate="fills", object="tank", kind="process")
    d = decoded_with(sample_frame, relations=[fills])
    same = Extraction(relations=[Relation(subject="event stream", predicate="fills", object="storage array", kind="process")],
                      terms=[], numeric_claims=[], mechanisms=[])
    assert check_round_trip(d, sample_frame, ScriptedLocal([same])).status == "passed"
    lost = Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[])
    assert check_round_trip(d, sample_frame, ScriptedLocal([lost])).flags[0].severity == "warn"
    assert check_round_trip(decoded_with(sample_frame), sample_frame, ScriptedLocal([])).status == "skipped"


# Judge

def test_judge_skipped_without_items():
    m = ScriptedLocal([])
    assert run_judge([], "", m).status == "skipped" and m.calls == []


def test_judge_verdicts_map_to_severities():
    m = ScriptedLocal([JudgeVerdict(verdict="does_not", reason="r1"), JudgeVerdict(verdict="unsure", reason="r2"),
                       JudgeVerdict(verdict="makes_sense", reason="r3")])
    r = run_judge(["a", "b", "c"], "ctx", m)
    assert [f.severity for f in r.flags] == ["warn", "info"] and r.checked == 3


def test_judge_failure_is_info_not_crash():
    class Failing:
        def complete_json(self, messages, schema):
            raise LocalModelError("down")

    assert run_judge(["a"], "ctx", Failing()).flags[0].severity == "info"
