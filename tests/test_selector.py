import json

import pytest

from semproxy.llm import ScriptedLocal
from semproxy.relations import Extraction
from semproxy.selector import FrameSelector, NoAdequateAnalogyError, UnknownDomainError, coverage
from semproxy.store import MapStore
from semproxy.teacher import Teacher

TERMS = ["storage array", "event stream", "writer", "capacity limit", "checksum"]
ROLES = json.dumps({"roles": [{"term": "storage array", "role": "stock"}, {"term": "event stream", "role": "inflow"},
                              {"term": "writer", "role": "outflow"}, {"term": "checksum", "role": "feedback_reinforcing"}]})


def _store(tmp_path, sample_map):
    store = MapStore(tmp_path)
    store.save_map(sample_map)
    electrical = sample_map.model_copy(deep=True, update={"target_domain": "electrical", "map_id": "x"})
    electrical.elements = electrical.elements[3:]
    store.save_map(electrical)
    return store


def _selector(store, libs, vocab, min_coverage=0.8):
    local = ScriptedLocal([Extraction(relations=[], terms=TERMS, numeric_claims=[], mechanisms=[])])
    teacher = Teacher(ScriptedLocal([ROLES]), vocab, libs)
    return FrameSelector(store, libs, local, teacher, min_coverage=min_coverage), teacher


def test_selector_requires_curated_domain(tmp_path, libs, vocab):
    sel = FrameSelector(MapStore(tmp_path), libs, ScriptedLocal([]), Teacher(ScriptedLocal([]), vocab, libs))
    with pytest.raises(UnknownDomainError):
        sel.select("text", "never-seen")


def test_selector_picks_best_and_raises_below_threshold(tmp_path, libs, vocab, sample_map):
    store = _store(tmp_path, sample_map)
    sel, _ = _selector(store, libs, vocab)
    frame = sel.select("problem text", "data-capture")
    assert frame.map.target_domain == "hydraulics"

    strict, _ = _selector(store, libs, vocab, min_coverage=0.9)
    with pytest.raises(NoAdequateAnalogyError) as ei:
        strict.select("problem text", "data-capture")
    assert ei.value.best == pytest.approx(0.8) and ei.value.uncovered == ["checksum"]


def test_exclude_forces_the_other_target(tmp_path, libs, vocab, sample_map):
    store = _store(tmp_path, sample_map)
    sel, _ = _selector(store, libs, vocab, min_coverage=0.4)
    assert sel.select("problem text", "data-capture", exclude={"hydraulics"}).map.target_domain == "electrical"
    sel2, _ = _selector(store, libs, vocab)
    with pytest.raises(NoAdequateAnalogyError):
        sel2.select("t", "data-capture", exclude={"hydraulics", "electrical"})


def test_tie_goes_to_the_alphabetically_first_target(tmp_path, libs, vocab, sample_map):
    store = MapStore(tmp_path)
    store.save_map(sample_map)
    store.save_map(sample_map.model_copy(update={"target_domain": "electrical", "map_id": "x"}))
    terms = ["storage array", "event stream"]
    local = ScriptedLocal([Extraction(relations=[], terms=terms, numeric_claims=[], mechanisms=[])])
    sel = FrameSelector(store, libs, local, Teacher(ScriptedLocal([]), vocab, libs))
    assert sel.select("t", "data-capture").map.target_domain == "electrical"


def test_classification_failure_lowers_coverage_instead_of_aborting(tmp_path, libs, vocab, sample_map):
    from semproxy.llm import LocalModelError

    class Failing:
        def complete_json(self, messages, schema):
            raise LocalModelError("down")

    store = _store(tmp_path, sample_map)
    local = ScriptedLocal([Extraction(relations=[], terms=TERMS, numeric_claims=[], mechanisms=[])])
    sel = FrameSelector(store, libs, local, Teacher(Failing(), vocab, libs), min_coverage=0.8)
    assert sel.select("t", "data-capture").map.target_domain == "hydraulics"


def test_extraction_failure_propagates(tmp_path, libs, vocab, sample_map):
    from semproxy.llm import LocalModelError

    class Failing:
        def complete_json(self, messages, schema):
            raise LocalModelError("down")

    sel = FrameSelector(_store(tmp_path, sample_map), libs, Failing(), Teacher(ScriptedLocal([]), vocab, libs))
    with pytest.raises(LocalModelError):
        sel.select("t", "data-capture")


def test_duplicate_terms_count_once(tmp_path, libs, vocab, sample_map):
    store = _store(tmp_path, sample_map)
    # Deduplicated: 2 of 3 terms covered (0.67). Counting "Checksum" twice would give 2 of 4 (0.5).
    terms = ["checksum", "Checksum", "storage array", "writer"]
    local = ScriptedLocal([Extraction(relations=[], terms=terms, numeric_claims=[], mechanisms=[])])
    sel = FrameSelector(store, libs, local, Teacher(ScriptedLocal([ROLES]), vocab, libs), min_coverage=0.6)
    assert sel.select("t", "data-capture").map.target_domain == "hydraulics"


def test_coverage_scores(sample_frame, libs):
    roles = {"checksum": "feedback_reinforcing", "throttle": "resistance"}
    assert coverage(["storage array", "checksum"], sample_frame, libs["hydraulics"], roles) == 0.5
    assert coverage(["storage array", "throttle"], sample_frame, libs["hydraulics"], roles) == 1.0
    assert coverage([], sample_frame, libs["hydraulics"], roles) == 1.0
