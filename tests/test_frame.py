from semproxy.frame import Frame, FrameRef


def test_lookup_uses_aliases_and_skips_deprecated(sample_frame):
    assert sample_frame.lookup("Storage  Array", "source").target == "tank"
    assert sample_frame.lookup("disk-array", "source").id == "e1"
    assert sample_frame.lookup("Reservoir Tank", "target").id == "e1"
    dep = sample_frame.map.elements[0].model_copy(update={"status": "deprecated"})
    f = Frame(sample_frame.map.model_copy(update={"elements": [dep, *sample_frame.map.elements[1:]]}))
    assert f.lookup("storage array", "source") is None


def test_lookup_finds_processes_and_states(sample_frame):
    assert sample_frame.lookup("drains", "target").id == "p2"
    assert sample_frame.lookup("tank full", "target").id == "s1"
    assert sample_frame.lookup("nothing here", "target") is None


def test_ref_and_terms(sample_frame):
    assert sample_frame.ref == FrameRef(map_id="data-capture-hydraulics", version=1, target_domain="hydraulics")
    assert {"tank", "feed pipe", "reservoir tank", "drains"} <= sample_frame.terms("target")
    assert "storage array" in sample_frame.terms("source")
    assert "tank" not in sample_frame.terms("source")


def test_primary_name_beats_an_earlier_alias(sample_frame):
    m = sample_frame.map.model_copy(deep=True)
    m.elements[0].target_aliases = ["feed pipe"]
    assert Frame(m).lookup("feed pipe", "target").id == "e2"


def test_dead_provisional_entries_are_ignored(sample_frame):
    gone = sample_frame.map.elements[1].model_copy(update={"id": "prov-9", "source": "relic", "target": "relic", "status": "rejected"})
    assert sample_frame.with_provisional(gone).lookup("relic", "source") is None


def test_with_provisional_is_immutable_and_lookupable(sample_frame):
    valve = sample_frame.map.elements[1].model_copy(update={
        "id": "prov-1", "source": "throttle", "target": "valve", "role": "resistance", "status": "provisional"})
    f2 = sample_frame.with_provisional(valve)
    assert sample_frame.lookup("throttle", "source") is None
    assert f2.lookup("valve", "target").id == "prov-1"
    assert f2.is_provisional("prov-1") and not f2.is_provisional("e1")
    assert f2.ref == sample_frame.ref
