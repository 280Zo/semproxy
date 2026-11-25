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


def test_normalize_term_is_shared():
    assert normalize_term is validation_normalize
