import json

from semproxy.llm import ScriptedLocal
from semproxy.teacher import TermProposal, Teacher


def test_propose_rejects_unknown_role(sample_frame, vocab, libs):
    t = Teacher(ScriptedLocal([TermProposal(role="pressure", target_term="x", source_term="checksum", rationale="")]), vocab, libs)
    assert t.propose("checksum", "source", "ctx", sample_frame, None) is None


def test_propose_rejects_role_the_target_library_lacks(sample_frame, vocab, libs):
    t = Teacher(ScriptedLocal([TermProposal(role="feedback_reinforcing", target_term="x", source_term="c", rationale="")]), vocab, libs)
    assert t.propose("c", "source", "ctx", sample_frame, None) is None


def test_propose_rejects_collision_and_accepts_valid(sample_frame, vocab, libs):
    t = Teacher(ScriptedLocal([
        TermProposal(role="resistance", target_term="tank", source_term="throttle", rationale=""),
        TermProposal(role="resistance", target_term="valve", source_term="throttle", rationale="limits flow")]), vocab, libs)
    assert t.propose("throttle", "source", "ctx", sample_frame, "s1") is None
    p = t.propose("throttle", "source", "ctx", sample_frame, "s1")
    assert p.entry.target == "valve" and p.entry.status == "provisional" and p.session_id == "s1"
    assert p.entry.source == "throttle" and p.entry.framework == "bond_graph"
    assert p.entry.provenance.proposed_by == "local" and p.entry.id.startswith("prov-")
    assert (p.domain_key, p.target_domain) == ("data-capture", "hydraulics")


def test_given_term_is_authoritative_for_its_side(sample_frame, vocab, libs):
    t = Teacher(ScriptedLocal([TermProposal(role="resistance", target_term="Valve!", source_term="throttle", rationale="")]), vocab, libs)
    p = t.propose("sluice gate", "target", "ctx", sample_frame, None)
    assert (p.entry.source, p.entry.target) == ("throttle", "sluice gate")


def test_prompt_lists_existing_counterparts(sample_frame, vocab, libs):
    m = ScriptedLocal([TermProposal(role="resistance", target_term="valve", source_term="throttle", rationale="")])
    Teacher(m, vocab, libs).propose("throttle", "source", "the throttle limits writes", sample_frame, None)
    prompt = "\n".join(x.content for x in m.calls[0])
    assert "tank" in prompt and "the throttle limits writes" in prompt and "resistance" in prompt


def test_ids_stay_unique_across_proposals(sample_frame, vocab, libs):
    m = ScriptedLocal([TermProposal(role="resistance", target_term="valve", source_term="a", rationale=""),
                       TermProposal(role="resistance", target_term="weir", source_term="b", rationale="")])
    t = Teacher(m, vocab, libs)
    p1 = t.propose("a", "source", "", sample_frame, None)
    p2 = t.propose("b", "source", "", sample_frame.with_provisional(p1.entry), None)
    assert p1.entry.id != p2.entry.id


class _Failing:
    def complete_json(self, messages, schema):
        from semproxy.llm import LocalModelError

        raise LocalModelError("down")


def test_model_failure_yields_no_proposal_and_no_roles(sample_frame, vocab, libs):
    t = Teacher(_Failing(), vocab, libs)
    assert t.propose("throttle", "source", "ctx", sample_frame, None) is None
    assert t.classify(["queue"], "ctx") == {}


def test_propose_guards_empty_term_missing_library_and_target_side_collision(sample_frame, vocab, libs):
    assert Teacher(ScriptedLocal([]), vocab, libs).propose("!!!", "source", "", sample_frame, None) is None
    assert Teacher(ScriptedLocal([]), vocab, {}).propose("x", "source", "", sample_frame, None) is None
    clash = TermProposal(role="resistance", target_term="ignored", source_term="writer", rationale="")
    assert Teacher(ScriptedLocal([clash]), vocab, libs).propose("weir", "target", "", sample_frame, None) is None


def test_proposals_that_cross_sides_are_rejected(sample_frame, vocab, libs):
    echo = TermProposal(role="resistance", target_term="Throttle", source_term="throttle", rationale="")
    reuse_source = TermProposal(role="resistance", target_term="writer", source_term="throttle", rationale="")
    reuse_target = TermProposal(role="resistance", target_term="ignored", source_term="tank", rationale="")
    t = Teacher(ScriptedLocal([echo, reuse_source, reuse_target]), vocab, libs)
    assert t.propose("throttle", "source", "", sample_frame, None) is None
    assert t.propose("throttle", "source", "", sample_frame, None) is None
    assert t.propose("weir", "target", "", sample_frame, None) is None


def test_proposal_ids_are_unique_across_teachers(sample_frame, vocab, libs):
    p = TermProposal(role="resistance", target_term="valve", source_term="throttle", rationale="")
    a = Teacher(ScriptedLocal([p]), vocab, libs).propose("throttle", "source", "", sample_frame, None)
    b = Teacher(ScriptedLocal([p]), vocab, libs).propose("throttle", "source", "", sample_frame, None)
    assert a.entry.id != b.entry.id and a.entry.id.startswith("prov-")


def test_classify_drops_unknown_roles_and_terms(vocab, libs):
    reply = json.dumps({"roles": [{"term": "Queue", "role": "stock"}, {"term": "x", "role": "pressure"},
                                  {"term": "other", "role": "flow"}]})
    m = ScriptedLocal([reply])
    assert Teacher(m, vocab, libs).classify(["queue", "x"], "ctx") == {"queue": "stock"}
    assert Teacher(ScriptedLocal([]), vocab, libs).classify([], "ctx") == {}
