from semproxy.llm import ScriptedLocal
from semproxy.relations import Extraction, Relation, extract, map_relations, normalize_term
from semproxy.validation import normalize_term as validation_normalize


def test_map_relations_round_trips_and_reports_unmapped(sample_frame):
    rels = [Relation(subject="event stream", predicate="fills", object="storage array", kind="process"),
            Relation(subject="operator", predicate="raise_limit", object="event stream", kind="action", action="raise_limit"),
            Relation(subject="checksum", predicate="protects", object="storage array", kind="causal")]
    fwd = map_relations(rels, sample_frame, to="target")
    assert fwd.unmapped_terms == ["checksum"] and len(fwd.mapped) == 2
    assert fwd.mapped[0] == Relation(subject="feed pipe", predicate="fills", object="tank", kind="process")
    assert fwd.mapped[1].object == "feed pipe" and fwd.mapped[1].subject == "operator"
    back = map_relations(fwd.mapped, sample_frame, to="source")
    assert back.mapped == rels[:2]


def test_process_predicate_is_mapped_and_unknown_predicate_reported(sample_frame):
    out = map_relations([Relation(subject="tank", predicate="drains", object="drain", kind="process"),
                         Relation(subject="tank", predicate="siphons", object="drain", kind="process")],
                        sample_frame, to="source")
    assert out.mapped == [Relation(subject="storage array", predicate="writes out", object="writer", kind="process")]
    assert out.unmapped_terms == ["siphons"]


def test_unmapped_terms_are_deduplicated_in_order(sample_frame):
    rels = [Relation(subject="cache", predicate="causes", object="queue", kind="causal"),
            Relation(subject="queue", predicate="causes", object="cache", kind="causal")]
    assert map_relations(rels, sample_frame, to="target").unmapped_terms == ["cache", "queue"]


def test_extract_uses_schema_and_frame_terms(sample_frame):
    out = Extraction(relations=[], terms=["tank"], numeric_claims=[], mechanisms=["overflow"])
    m = ScriptedLocal([out])
    assert extract("The tank overflows", "target", sample_frame, m) == out
    prompt = "\n".join(msg.content for msg in m.calls[0])
    assert "tank" in prompt and "The tank overflows" in prompt
    assert "storage array" not in prompt


def _no_source_terms(result, frame):
    allowed = frame.terms("target")
    source_only = frame.terms("source") - allowed
    for r in result.mapped:
        for text in (r.subject, r.predicate, r.object):
            padded = f" {normalize_term(text)} "
            assert not any(f" {t} " in padded for t in source_only), (text, r)


def test_free_text_predicates_cannot_carry_source_terms(sample_frame):
    rels = [Relation(subject="event stream", predicate="overwhelms the storage array", object="storage array", kind="causal"),
            Relation(subject="storage array", predicate="storage saturated", object="storage array", kind="state"),
            Relation(subject="event stream", predicate="raises", object="storage array", kind="causal")]
    out = map_relations(rels, sample_frame, to="target")
    assert out.unmapped_terms == ["storage array", "storage saturated"]
    assert [r.predicate for r in out.mapped] == ["raises"]
    _no_source_terms(out, sample_frame)


def test_action_predicate_must_equal_action(sample_frame):
    rels = [Relation(subject="operator", predicate="raise_limit on storage array", object="capacity limit", kind="action", action="raise_limit"),
            Relation(subject="operator", predicate="raise_limit", object="capacity limit", kind="action", action=None),
            Relation(subject="operator", predicate="raise_limit", object="capacity limit", kind="action", action="raise_limit")]
    out = map_relations(rels, sample_frame, to="target")
    assert out.mapped == [Relation(subject="operator", predicate="raise_limit", object="tank rim", kind="action", action="raise_limit")]
    _no_source_terms(out, sample_frame)


def test_operator_yields_to_a_real_map_term(sample_frame):
    op = sample_frame.map.elements[2].model_copy(update={"id": "prov-op", "source": "operator", "target": "pump"})
    frame = sample_frame.with_provisional(op)
    out = map_relations([Relation(subject="operator", predicate="raise_limit", object="writer", kind="action", action="raise_limit"),
                         Relation(subject="Operator", predicate="causes", object="writer", kind="causal")], frame, to="target")
    assert [r.subject for r in out.mapped] == ["pump", "pump"]
    plain = map_relations([Relation(subject="Operator", predicate="causes", object="writer", kind="causal"),
                           Relation(subject="writer", predicate="causes", object="operator", kind="causal")],
                          sample_frame, to="target")
    assert plain.mapped == [] and plain.unmapped_terms == ["Operator"]


def test_process_predicate_must_be_a_process(sample_frame):
    out = map_relations([Relation(subject="event stream", predicate="writer", object="storage array", kind="process")],
                        sample_frame, to="target")
    assert out.mapped == [] and out.unmapped_terms == ["writer"]


def test_unmapped_dedup_is_case_insensitive_and_alias_maps_to_canonical(sample_frame):
    out = map_relations([Relation(subject="Cache", predicate="causes", object="disk array", kind="causal"),
                         Relation(subject="cache", predicate="causes", object="disk array", kind="causal"),
                         Relation(subject="event stream", predicate="causes", object="disk array", kind="causal")],
                        sample_frame, to="target")
    assert out.unmapped_terms == ["Cache"]
    assert out.mapped[0].object == "tank"


def test_provisional_entries_participate_in_mapping(sample_frame):
    valve = sample_frame.map.elements[1].model_copy(update={
        "id": "prov-1", "source": "throttle", "target": "valve", "role": "resistance", "status": "provisional"})
    out = map_relations([Relation(subject="throttle", predicate="limits", object="event stream", kind="causal")],
                        sample_frame.with_provisional(valve), to="target")
    assert out.mapped[0].subject == "valve"


def test_normalize_term_is_shared():
    assert normalize_term is validation_normalize
