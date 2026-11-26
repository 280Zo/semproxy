from pathlib import Path

from semproxy.laws import load_libraries
from semproxy.roles import load_role_vocabulary
from semproxy.schema import Condition, IsomorphismMap
from semproxy.validation import normalize_term, validate_map

ROOT = Path(__file__).resolve().parent.parent


def test_example_maps_are_valid():
    vocab = load_role_vocabulary(ROOT / "config" / "roles.json")
    libs = load_libraries(ROOT / "config" / "libraries")
    for name, lib in [("architecture-structural", "structural"), ("data-capture-hydraulics", "hydraulics")]:
        m = IsomorphismMap.model_validate_json((ROOT / "examples" / "maps" / f"{name}.json").read_text())
        assert validate_map(m, vocab, libs[lib]) == []


def test_detects_non_injective_target(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[1].target = m.elements[0].target.upper() + "  "
    assert "non_injective_target" in {i.code for i in validate_map(m, vocab)}


def test_detects_unknown_role_dangling_and_bad_expr(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[0].role = "pressure"
    m.processes[0].to_id = "nope"
    m.states[0].condition = Condition(expr="__import__('os')")
    assert {"unknown_role", "dangling_ref", "bad_expr"} <= {i.code for i in validate_map(m, vocab)}


def test_injectivity_ignores_non_confirmed_and_catches_aliases(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[1].target_aliases = ["Reservoir-Tank"]
    assert "non_injective_target" in {i.code for i in validate_map(m, vocab)}
    m.elements[1].status = "provisional"
    assert validate_map(m, vocab) == []


def test_duplicate_id_and_unsupported_role(sample_map, vocab, libs):
    m = sample_map.model_copy(deep=True)
    m.states[1].id = "e1"
    m.elements[0].role = "feedback_reinforcing"
    codes = {i.code for i in validate_map(m, vocab, libs["hydraulics"])}
    assert {"duplicate_id", "role_unsupported"} <= codes


def test_normalize_term():
    assert normalize_term("  Storage  Array ") == "storage array"
    assert normalize_term("feed-pipe") == normalize_term("Feed Pipe")
    assert normalize_term("e1_fill!") == "e1 fill"


def test_normalize_term_keeps_meaningful_symbols_and_unifies_unicode():
    assert len({normalize_term("C++"), normalize_term("C#"), normalize_term("C")}) == 3
    assert normalize_term("cafe\u0301") == normalize_term("caf\u00e9")
    assert normalize_term("\uff34\uff41\uff4e\uff4b") == "tank"
    assert normalize_term("!!!") == ""


def _issues(m, vocab):
    return [(i.code, i.entry_id) for i in validate_map(m, vocab)]


def test_non_injective_source_reports_entry(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[2].source = "Event-Stream"
    assert ("non_injective_source", "e3") in _issues(m, vocab)


def test_state_targets_are_injective(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.states[1].target = "Tank Below Rim"
    assert ("non_injective_target", "s1") in _issues(m, vocab)


def test_dangling_governs_and_transition(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[3].governs = "e99"
    m.transitions[0].to_id = "s9"
    found = validate_map(m, vocab)
    assert ("dangling_ref", "e4") in [(i.code, i.entry_id) for i in found]
    assert any(i.code == "dangling_ref" and i.entry_id is None and "s0->s9" in i.message for i in found)


def test_duplicate_id_between_element_and_process(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.processes[0].id = "e2"
    assert ("duplicate_id", "e2") in _issues(m, vocab)


def test_empty_term_is_flagged(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[0].target_aliases = ["???"]
    assert ("empty_term", "e1") in _issues(m, vocab)


def test_cross_side_collision_between_entries(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[2].target = "event stream"
    assert ("cross_side_collision", "e3") in _issues(m, vocab)
    assert all(code != "cross_side_collision" for code, _ in _issues(sample_map, vocab))


def test_architecture_map_elastic_boundary_is_one():
    from semproxy.expr import evaluate

    m = IsomorphismMap.model_validate_json((ROOT / "examples" / "maps" / "architecture-structural.json").read_text())
    elastic = next(s for s in m.states if s.target == "elastic")
    assert evaluate(elastic.condition.expr, {"e1.utilization": 0.99}) is True
    assert evaluate(elastic.condition.expr, {"e1.utilization": 1.0}) is False
