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
