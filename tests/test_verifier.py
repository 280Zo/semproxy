from verifier_helpers import decoded_with, encoded_stub

from semproxy.decoder import Decoder
from semproxy.llm import ScriptedLocal
from semproxy.relations import Extraction, Relation
from semproxy.teacher import Teacher
from semproxy.verifier import JudgeVerdict, Verifier

ORDER = ["unmapped", "mechanism", "role_consistency", "quantitative", "round_trip", "judge"]


def test_verify_empty_answer_flags_not_crash(sample_frame, libs, vocab):
    m = ScriptedLocal([])
    decoded, _ = Decoder(m, Teacher(m, vocab, libs)).decode("", sample_frame, "s1")
    report = Verifier(ScriptedLocal([])).verify(encoded_stub(), decoded, sample_frame, libs["hydraulics"], [])
    assert [r.name for r in report.results] == ORDER
    assert report.ok is False
    assert any(f.claim == "(whole answer)" and "empty" in f.reason for f in report.flags)


def test_unreadable_answer_is_not_ok(sample_frame, libs):
    d = decoded_with(sample_frame)
    report = Verifier(ScriptedLocal([])).verify(encoded_stub(), d, sample_frame, libs["hydraulics"], [])
    assert report.ok is False
    assert any("could be read" in f.reason for f in report.flags)


def test_verify_runs_in_order_and_sends_warnings_to_the_judge(sample_frame, libs):
    d = decoded_with(sample_frame, relations=[
        Relation(subject="tank", predicate="overflows", object="tank rim", kind="state"),
        Relation(subject="operator", predicate="raise_limit", object="pipe rating", kind="action", action="raise_limit")],
        mechanisms=["cavitation"])
    reread = Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[])
    local = ScriptedLocal([reread, JudgeVerdict(verdict="does_not", reason="no")])
    report = Verifier(local).verify(encoded_stub(), d, sample_frame, libs["hydraulics"], [])
    assert [r.name for r in report.results] == ORDER
    assert report.ok is False
    assert report.result("role_consistency").flags[0].severity == "error"
    judge = report.result("judge")
    assert judge.checked == 1 and "cavitation" in local.calls[-1][-1].content


def test_judge_only_validity_text_of_touched_elements_is_judged(sample_frame, libs):
    from semproxy.frame import Frame
    from semproxy.schema import Condition

    m = sample_frame.map.model_copy(deep=True)
    m.elements[0].validity = [Condition(text="no partial writes")]
    m.elements[2].validity = [Condition(text="untouched note")]
    frame = Frame(m)
    d = decoded_with(frame, relations=[Relation(subject="tank", predicate="holds", object="feed pipe", kind="causal")])
    local = ScriptedLocal([Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[]),
                           JudgeVerdict(verdict="makes_sense", reason="ok")])
    report = Verifier(local).verify(encoded_stub(), d, frame, libs["hydraulics"], [])
    assert report.result("judge").checked == 1
    assert "no partial writes" in local.calls[-1][-1].content
