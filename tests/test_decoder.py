from semproxy.decoder import Decoder
from semproxy.llm import ScriptedLocal
from semproxy.relations import Extraction, Relation
from semproxy.teacher import TermProposal, Teacher


def test_decode_empty_answer_makes_no_calls(sample_frame, vocab, libs):
    m = ScriptedLocal([])
    d, _ = Decoder(m, Teacher(m, vocab, libs)).decode("", sample_frame, "s1")
    assert d.source_relations == [] and m.calls == [] and d.source_text == ""


def test_decode_maps_back_and_writes_source_prose(sample_frame, vocab, libs):
    ext = Extraction(relations=[Relation(subject="operator", predicate="raise_limit", object="tank rim", kind="action", action="raise_limit")],
                     terms=["tank rim"], numeric_claims=[], mechanisms=["overflow"])
    m = ScriptedLocal([ext, "Raise the capacity limit."])
    d, _ = Decoder(m, Teacher(ScriptedLocal([]), vocab, libs)).decode("Raise the tank rim to stop overflow.", sample_frame, "s1")
    assert d.source_relations == [Relation(subject="operator", predicate="raise_limit", object="capacity limit",
                                           kind="action", action="raise_limit")]
    assert d.source_text == "Raise the capacity limit." and d.target_extraction.mechanisms == ["overflow"]
    assert "capacity limit" in m.calls[1][-1].content


def test_decode_proposes_for_unknown_target_terms(sample_frame, vocab, libs):
    ext = Extraction(relations=[Relation(subject="weir", predicate="limits", object="feed pipe", kind="causal")],
                     terms=["weir"], numeric_claims=[], mechanisms=[])
    teacher = Teacher(ScriptedLocal([TermProposal(role="resistance", target_term="ignored", source_term="rate limiter",
                                                  rationale="")]), vocab, libs)
    d, frame = Decoder(ScriptedLocal([ext, "The rate limiter limits the event stream."]), teacher).decode(
        "A weir limits the feed pipe.", sample_frame, "s1")
    assert [p.entry.source for p in d.proposals] == ["rate limiter"]
    assert d.source_relations[0].subject == "rate limiter" and d.unmapped == []
    assert frame.lookup("weir", "target") is not None


def test_decode_with_nothing_mappable_skips_prose(sample_frame, vocab, libs):
    ext = Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[])
    m = ScriptedLocal([ext])
    d, _ = Decoder(m, Teacher(ScriptedLocal([]), vocab, libs)).decode("Hmm.", sample_frame, "s1")
    assert d.source_text == "" and len(m.calls) == 1
