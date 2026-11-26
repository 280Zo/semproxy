import pytest

from semproxy.encoder import EncodedTurn, Encoder, LeakError, find_leaks
from semproxy.llm import ScriptedLocal
from semproxy.prompts import build_reasoning_messages
from semproxy.relations import Extraction, Relation
from semproxy.schema import Constraint
from semproxy.teacher import TermProposal, Teacher

FILLS = Relation(subject="event stream", predicate="fills", object="storage array", kind="process")


def test_find_leaks_word_boundaries(sample_frame):
    assert find_leaks("The tank fills from the feed pipe", sample_frame) == []
    assert find_leaks("The Storage Array overflows", sample_frame) == ["storage array"]
    assert find_leaks("value 46 here", sample_frame, {"46"}) == ["46"]


def test_find_leaks_numbers_do_not_match_inside_ratios(sample_frame):
    assert find_leaks("The tank has a fill ratio of 0.92.", sample_frame, {"92", "0.9"}) == []
    assert find_leaks("used 46.0 of it", sample_frame, {"46.0"}) == ["46.0"]
    assert find_leaks("about the data-capture rig", sample_frame, {"data-capture"}) == ["data capture"]


@pytest.mark.parametrize("text", ["usage is 46.", "46, then more", "(46)", "46.0 used", "about 46,000 events", "46 000 events"])
def test_find_leaks_catches_numbers_in_ordinary_prose(sample_frame, text):
    secret = "46000" if "000" in text else "46"
    assert find_leaks(text, sample_frame, {secret}) == [secret]


@pytest.mark.parametrize("text", ["ratio 0.46", "460 units", "1.46 times", "v46.5x"])
def test_find_leaks_ignores_numbers_that_only_contain_the_secret(sample_frame, text):
    assert find_leaks(text, sample_frame, {"46"}) == []


def test_single_digit_numbers_are_not_secrets(sample_frame):
    assert find_leaks("A tank overflows when its fill ratio reaches 1.", sample_frame, {"1", "1.0"}) == []


def test_encoder_always_protects_domain_key_source_domain_and_measurement_names(sample_frame, libs, vocab):
    ext = Extraction(relations=[FILLS], terms=["event stream", "storage array"], numeric_claims=[], mechanisms=[])
    c = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.5, source_basis="telemetry:disk_used/disk_total")]
    for leaked in ["The data-capture tank fills.", "The data capture tank fills.", "The disk_used tank fills."]:
        m = ScriptedLocal([ext, leaked, leaked, leaked])
        with pytest.raises(LeakError):
            Encoder(m, Teacher(ScriptedLocal([]), vocab, libs)).encode("x", sample_frame, c, libs["hydraulics"], set(), "s1")


def test_relation_carrying_a_secret_never_reaches_the_writer(sample_frame, libs, vocab):
    bad = Relation(subject="event stream", predicate="exceeds 4600", object="storage array", kind="causal")
    ext = Extraction(relations=[FILLS, bad], terms=[], numeric_claims=[], mechanisms=[])
    m = ScriptedLocal([ext, "The feed pipe fills the tank."])
    turn, _ = Encoder(m, Teacher(ScriptedLocal([]), vocab, libs)).encode(
        "x", sample_frame, [], libs["hydraulics"], {"4600"}, "s1")
    assert "4600" not in m.calls[1][-1].content
    assert "4600" in turn.unmapped and len(turn.target_relations) == 1


def test_leak_in_the_laws_fails_without_burning_retries(sample_frame, libs, vocab):
    c = [Constraint(id="e1.fill", ratio="fill", of="e1", value=12.5, source_basis="t")]
    ext = Extraction(relations=[FILLS], terms=[], numeric_claims=[], mechanisms=[])
    m = ScriptedLocal([ext])
    with pytest.raises(LeakError):
        Encoder(m, Teacher(ScriptedLocal([]), vocab, libs)).encode("x", sample_frame, c, libs["hydraulics"], {"12.5"}, "s1")
    assert len(m.calls) == 1


def test_forbidden_words_accumulate_across_retries(sample_frame, libs, vocab):
    ext = Extraction(relations=[FILLS], terms=[], numeric_claims=[], mechanisms=[])
    m = ScriptedLocal([ext, "the storage array", "the writer", "The feed pipe fills the tank."])
    Encoder(m, Teacher(ScriptedLocal([]), vocab, libs)).encode("x", sample_frame, [], libs["hydraulics"], set(), "s1")
    last_correction = m.calls[3][-1].content
    assert "storage array" in last_correction and "writer" in last_correction


def test_nothing_mapped_means_no_writer_call(sample_frame, libs, vocab):
    m = ScriptedLocal([Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[])])
    turn, _ = Encoder(m, Teacher(ScriptedLocal([]), vocab, libs)).encode("x", sample_frame, [], libs["hydraulics"], set(), "s1")
    assert len(m.calls) == 1 and turn.target_text.startswith("Laws of this system")


def test_numbers_typed_in_the_message_are_secrets(sample_frame, libs, vocab):
    ext = Extraction(relations=[FILLS], terms=[], numeric_claims=[], mechanisms=[])
    echo = "The tank holds 46,000 units."
    m = ScriptedLocal([ext, echo, echo, echo])
    with pytest.raises(LeakError) as ei:
        Encoder(m, Teacher(ScriptedLocal([]), vocab, libs)).encode(
            "The storage array holds 46000 GB.", sample_frame, [], libs["hydraulics"], set(), "s1")
    assert ei.value.leaked == ["46000"]


def test_free_text_predicate_with_a_number_never_reaches_the_writer(sample_frame, libs, vocab):
    at = Relation(subject="storage array", predicate="is at 46000 GB of", object="capacity limit", kind="state")
    ext = Extraction(relations=[FILLS, at], terms=[], numeric_claims=[], mechanisms=[])
    m = ScriptedLocal([ext, "The feed pipe fills the tank."])
    turn, _ = Encoder(m, Teacher(ScriptedLocal([]), vocab, libs)).encode(
        "The storage array is at 46000 GB of its capacity limit.", sample_frame, [], libs["hydraulics"], set(), "s1")
    assert "46000" not in m.calls[1][-1].content and len(turn.target_relations) == 1


def test_numbers_in_finds_plain_and_grouped_numbers():
    from semproxy.encoder import numbers_in

    assert numbers_in("at 46000 GB, then 46,000 and 1,234.5 or v2") == {"46000", "1234.5"}


def test_provisional_target_cannot_excuse_a_source_word(sample_frame):
    echo = sample_frame.map.elements[1].model_copy(update={"id": "prov-x", "source": "gizmo", "target": "writer",
                                                           "status": "provisional"})
    assert find_leaks("the writer drains it", sample_frame.with_provisional(echo)) == ["writer"]


def test_encode_retries_then_raises_on_leak(sample_frame, libs, vocab):
    ext = Extraction(relations=[FILLS], terms=["event stream", "storage array"], numeric_claims=[], mechanisms=[])
    m = ScriptedLocal([ext, "storage array is full", "the storage array!", "still storage array"])
    enc = Encoder(m, Teacher(ScriptedLocal([]), vocab, libs))
    with pytest.raises(LeakError) as ei:
        enc.encode("Events fill the storage array", sample_frame, [], libs["hydraulics"], set(), "s1")
    assert len(m.calls) == 4
    assert ei.value.leaked == ["storage array"]
    assert "storage array" in m.calls[2][-1].content and m.calls[2][-2].role == "assistant"


def test_encode_recovers_after_one_retry(sample_frame, libs, vocab):
    ext = Extraction(relations=[FILLS], terms=["event stream", "storage array"], numeric_claims=[], mechanisms=[])
    m = ScriptedLocal([ext, "the storage array fills", "The feed pipe fills the tank."])
    turn, _ = Encoder(m, Teacher(ScriptedLocal([]), vocab, libs)).encode(
        "Events fill the storage array", sample_frame, [], libs["hydraulics"], set(), "s1")
    assert turn.leak_retries == 1 and turn.target_text.startswith("The feed pipe fills the tank.")


def test_encode_happy_path_adds_provisional(sample_frame, libs, vocab):
    throttle = Relation(subject="throttle", predicate="limits", object="event stream", kind="causal")
    ext = Extraction(relations=[FILLS, throttle], terms=["event stream", "storage array", "throttle"],
                     numeric_claims=[], mechanisms=[])
    local = ScriptedLocal([ext, "The feed pipe fills the tank. The valve limits the feed pipe."])
    teacher = Teacher(ScriptedLocal([TermProposal(role="resistance", target_term="valve", source_term="throttle",
                                                  rationale="limits flow")]), vocab, libs)
    constraints = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.92, source_basis="telemetry:disk_used/disk_total")]
    turn, frame = Encoder(local, teacher).encode(
        "The event stream fills the storage array; a throttle limits the stream.", sample_frame, constraints,
        libs["hydraulics"], {"data-capture", "data capture", "disk_used", "disk_total", "46", "50"}, "s1")
    assert frame.lookup("valve", "target").id.startswith("prov-") and frame.is_provisional(frame.lookup("valve", "target").id)
    assert [p.entry.target for p in turn.proposals] == ["valve"]
    assert turn.unmapped == []
    assert {r.subject for r in turn.target_relations} == {"feed pipe", "valve"}
    assert "0.92" in turn.target_text and "Laws of this system" in turn.target_text
    assert find_leaks(turn.target_text, frame, {"data-capture", "disk_used", "46", "50"}) == []
    realize_prompt = "\n".join(x.content for x in local.calls[1])
    assert "storage array" not in realize_prompt and "throttle" not in realize_prompt


def test_unmapped_term_without_proposal_is_left_out(sample_frame, libs, vocab):
    rel = Relation(subject="checksum", predicate="protects", object="storage array", kind="causal")
    ext = Extraction(relations=[FILLS, rel], terms=["checksum"], numeric_claims=[], mechanisms=[])
    teacher = Teacher(ScriptedLocal([TermProposal(role="pressure", target_term="x", source_term="checksum", rationale="")]), vocab, libs)
    turn, _ = Encoder(ScriptedLocal([ext, "The feed pipe fills the tank."]), teacher).encode(
        "text", sample_frame, [], libs["hydraulics"], set(), "s1")
    assert turn.unmapped == ["checksum"] and turn.proposals == []
    assert len(turn.target_relations) == 1


def _encoded(text):
    return EncodedTurn(source_text="s", source_extraction=Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[]),
                       target_relations=[], target_text=text, constraints=[], proposals=[], unmapped=[], leak_retries=0)


def test_reasoning_prompt_hides_source(sample_frame, libs):
    msgs = build_reasoning_messages(_encoded("The tank fills."), libs["hydraulics"], [])
    assert msgs[0].role == "system" and "hydraulics" in msgs[0].content
    assert msgs[-1].content == "The tank fills."
    assert all("data" not in m.content.lower() and "analogy" not in m.content.lower() for m in msgs)
    assert find_leaks("\n".join(m.content for m in msgs), sample_frame) == []


def test_reasoning_prompt_continues_history_without_new_system(libs):
    from semproxy.llm import Message

    history = [Message(role="system", content="sys"), Message(role="user", content="a"), Message(role="assistant", content="b")]
    msgs = build_reasoning_messages(_encoded("next"), libs["hydraulics"], history)
    assert msgs == [*history, Message(role="user", content="next")]
