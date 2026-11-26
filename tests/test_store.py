from datetime import date, datetime

import pytest

from semproxy.store import (
    InvalidKeyError,
    MapStore,
    Proposal,
    ProposalQueue,
    _atomic_create,
    target_slug,
    validate_domain_key,
)


def test_versions_are_append_only(tmp_path, sample_map):
    s = MapStore(tmp_path)
    v1 = s.save_map(sample_map)
    v2 = s.save_map(sample_map)
    assert (v1.version, v2.version) == (1, 2)
    assert s.get("data-capture", "hydraulics", 1) == v1
    assert len(list((tmp_path / "maps/data-capture/hydraulics").glob("v*.json"))) == 2


@pytest.mark.parametrize("bad", ["../x", "A", "", "a/b", "x" * 65, ".hidden"])
def test_rejects_bad_domain_keys(bad):
    with pytest.raises(InvalidKeyError):
        validate_domain_key(bad)


def test_target_slug_is_a_safe_key():
    assert target_slug("Structural Engineering") == "structural-engineering"
    with pytest.raises(InvalidKeyError):
        target_slug("../..")


def test_lookup_helpers(tmp_path, sample_map):
    s = MapStore(tmp_path)
    assert s.latest("data-capture", "hydraulics") is None
    assert not s.has_domain("data-capture")
    s.save_map(sample_map)
    s.save_map(sample_map.model_copy(update={"target_domain": "electrical"}))
    assert s.has_domain("data-capture")
    assert s.targets("data-capture") == ["electrical", "hydraulics"]
    assert s.latest("data-capture", "hydraulics").version == 1
    with pytest.raises(FileNotFoundError):
        s.get("data-capture", "hydraulics", 7)


def test_save_map_rejects_unsafe_domain_key(tmp_path, sample_map):
    with pytest.raises(InvalidKeyError):
        MapStore(tmp_path).save_map(sample_map.model_copy(update={"domain_key": "../escape"}))


def test_libraries_merge_and_reject_collisions(tmp_path, libs):
    s = MapStore(tmp_path, seed_libraries={"hydraulics": libs["hydraulics"]})
    s.save_library(libs["structural"])
    assert set(s.libraries()) == {"hydraulics", "structural"}
    s.save_library(libs["hydraulics"])
    with pytest.raises(ValueError):
        s.libraries()


def _proposal(entry, pid="p1"):
    return Proposal(id=pid, domain_key="data-capture", target_domain="hydraulics", entry=entry,
                    rationale="r", session_id=None, created_at=datetime(2026, 11, 23))


def test_confirm_proposal_creates_new_version_and_deprecates(tmp_path, sample_map):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    q = ProposalQueue(tmp_path)
    replacement = sample_map.elements[0].model_copy(update={"target": "reservoir", "status": "provisional"})
    q.add(_proposal(replacement))
    m2 = q.resolve("p1", "confirm", s)
    by_id = {e.id: e for e in m2.elements}
    assert m2.version == 2 and q.pending("data-capture") == []
    assert by_id["e1"].status == "deprecated" and by_id["e1"].target == "tank"
    assert by_id["e1@v2"].status == "confirmed" and by_id["e1@v2"].target == "reservoir"
    assert by_id["e1@v2"].provenance.confirmed_by == "user"
    assert by_id["e1@v2"].provenance.confirmed_at == date.today()
    assert s.get("data-capture", "hydraulics", 1).elements[0].status == "confirmed"


def test_confirm_new_entry_and_edited_override(tmp_path, sample_map):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    q = ProposalQueue(tmp_path)
    new = sample_map.elements[1].model_copy(update={"id": "prov-1", "source": "throttle", "target": "valve",
                                                    "role": "resistance", "status": "provisional"})
    q.add(_proposal(new))
    edited = new.model_copy(update={"target": "gate valve"})
    m2 = q.resolve("p1", "confirm", s, edited=edited)
    added = next(e for e in m2.elements if e.id == "prov-1")
    assert added.target == "gate valve" and added.status == "confirmed"


def test_reject_proposal_keeps_map(tmp_path, sample_map):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    q = ProposalQueue(tmp_path)
    q.add(_proposal(sample_map.elements[0]))
    assert q.resolve("p1", "reject", s) is None
    assert q.pending("data-capture") == []
    assert s.latest("data-capture", "hydraulics").version == 1


def test_queue_persists_and_rejects_unknown_or_resolved(tmp_path, sample_map):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    ProposalQueue(tmp_path).add(_proposal(sample_map.elements[0]))
    q = ProposalQueue(tmp_path)
    assert [p.id for p in q.pending("data-capture")] == ["p1"]
    with pytest.raises(KeyError):
        q.resolve("missing", "confirm", s)
    q.resolve("p1", "reject", s)
    with pytest.raises(ValueError):
        q.resolve("p1", "confirm", s)


def test_second_replacement_leaves_one_confirmed(tmp_path, sample_map):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    q = ProposalQueue(tmp_path)
    q.add(_proposal(sample_map.elements[0].model_copy(update={"target": "reservoir"}), "p1"))
    q.resolve("p1", "confirm", s)
    q.add(_proposal(sample_map.elements[0].model_copy(update={"target": "cistern"}), "p2"))
    m3 = q.resolve("p2", "confirm", s)
    lineage = {e.id: e.status for e in m3.elements if e.id.split("@")[0] == "e1"}
    assert lineage == {"e1": "deprecated", "e1@v2": "deprecated", "e1@v3": "confirmed"}


def test_version_files_are_published_complete_and_never_overwritten(tmp_path, sample_map):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    directory = tmp_path / "maps/data-capture/hydraulics"
    assert [p.name for p in directory.iterdir()] == ["v1.json"]
    before = (directory / "v1.json").read_text()
    with pytest.raises(FileExistsError):
        _atomic_create(directory / "v1.json", "{}")
    assert (directory / "v1.json").read_text() == before
    assert [p.name for p in directory.iterdir()] == ["v1.json"]


def test_zero_padded_version_file_is_ignored(tmp_path, sample_map):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    (tmp_path / "maps/data-capture/hydraulics/v01.json").write_text("{}")
    assert s.latest("data-capture", "hydraulics").version == 1


@pytest.mark.parametrize("target", ["../../etc", "/abs", "..", "a/../../b"])
def test_traversal_through_target_domain_is_contained(tmp_path, sample_map, target):
    s = MapStore(tmp_path)
    try:
        saved = s.save_map(sample_map.model_copy(update={"target_domain": target}))
    except InvalidKeyError:
        return
    written = next(tmp_path.rglob(f"v{saved.version}.json")).resolve()
    assert written.is_relative_to(tmp_path.resolve())


def test_proposal_with_unsafe_domain_key_rejected(tmp_path, sample_map):
    bad = _proposal(sample_map.elements[0]).model_copy(update={"domain_key": "../x"})
    with pytest.raises(InvalidKeyError):
        ProposalQueue(tmp_path).add(bad)


def test_unknown_decision_rejected_before_lookup(tmp_path, sample_map):
    with pytest.raises(ValueError, match="decision"):
        ProposalQueue(tmp_path).resolve("missing", "maybe", MapStore(tmp_path))


def test_confirmation_that_breaks_the_map_is_refused_and_stays_pending(tmp_path, sample_map, vocab):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    q = ProposalQueue(tmp_path)
    base = sample_map.elements[1]
    first = base.model_copy(update={"id": "prov-aaa", "source": "throttle", "target": "valve", "role": "resistance"})
    second = base.model_copy(update={"id": "prov-bbb", "source": "throttle", "target": "weir", "role": "resistance"})
    q.add(_proposal(first, "p1"))
    q.add(_proposal(second, "p2"))
    q.resolve("p1", "confirm", s, vocab=vocab)
    with pytest.raises(ValueError, match="non_injective_source"):
        q.resolve("p2", "confirm", s, vocab=vocab)
    assert [p.id for p in q.pending("data-capture")] == ["p2"]
    assert s.latest("data-capture", "hydraulics").version == 2


def test_unrelated_proposals_never_deprecate_each_other(tmp_path, sample_map, vocab):
    s = MapStore(tmp_path)
    s.save_map(sample_map)
    q = ProposalQueue(tmp_path)
    base = sample_map.elements[1]
    q.add(_proposal(base.model_copy(update={"id": "prov-aaa", "source": "throttle", "target": "valve", "role": "resistance"}), "p1"))
    q.add(_proposal(base.model_copy(update={"id": "prov-bbb", "source": "cache", "target": "weir", "role": "resistance"}), "p2"))
    q.resolve("p1", "confirm", s, vocab=vocab)
    m = q.resolve("p2", "confirm", s, vocab=vocab)
    assert {e.id: e.status for e in m.elements if e.id.startswith("prov-")} == {"prov-aaa": "confirmed", "prov-bbb": "confirmed"}


def test_duplicate_proposal_id_rejected(tmp_path, sample_map):
    q = ProposalQueue(tmp_path)
    q.add(_proposal(sample_map.elements[0]))
    with pytest.raises(ValueError):
        q.add(_proposal(sample_map.elements[1]))
