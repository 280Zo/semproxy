import json
from datetime import date, datetime

import pytest

from semproxy.curator import Curator, CuratorDraft, apply_draft
from semproxy.frame import Frame
from semproxy.llm import HostedModelError, ScriptedHosted
from semproxy.store import MapStore, Proposal
from semproxy.validation import MapIssue


def _payload(maps, libraries=()):
    return {"domain_key_suggestion": "data-capture", "source_domain": "data capture",
            "maps": [m.model_dump(mode="json") for m in maps],
            "libraries": [lib.model_dump(mode="json") for lib in libraries], "notes": ""}


def test_bootstrap_forces_provisional_and_validates(vocab, libs, sample_map):
    payload = _payload([sample_map])
    c = Curator(ScriptedHosted(["```json\n" + json.dumps(payload) + "\n```"]), vocab, libs)
    d = c.bootstrap("Our capture rig writes events to disks that fill up.")
    assert all(e.status == "provisional" for e in d.maps[0].elements)
    assert all(e.provenance.proposed_by == "curator" and e.provenance.confirmed_by is None for e in d.maps[0].elements)
    assert d.issues == {"hydraulics": []}


def test_bootstrap_retries_once_then_raises(vocab, libs):
    with pytest.raises(HostedModelError):
        Curator(ScriptedHosted(["nope", "still nope"]), vocab, libs).bootstrap("x")


def test_bootstrap_accepts_bare_json_after_a_bad_first_reply(vocab, libs, sample_map):
    hosted = ScriptedHosted(["no json here", "Sure: " + json.dumps(_payload([sample_map])) + " done"])
    d = Curator(hosted, vocab, libs).bootstrap("x")
    assert d.maps[0].target_domain == "hydraulics"
    assert [m.role for m in hosted.calls[1]][-2:] == ["assistant", "user"]


def test_bootstrap_prompt_carries_description_and_libraries(vocab, libs, sample_map):
    hosted = ScriptedHosted([json.dumps(_payload([sample_map]))])
    Curator(hosted, vocab, libs).bootstrap("A queue that backs up.", n_targets=3)
    prompt = "\n".join(m.content for m in hosted.calls[0])
    assert "A queue that backs up." in prompt and "hydraulics" in prompt and "3 isomorphism map" in prompt


def test_bootstrap_checks_injectivity_and_missing_library(vocab, libs, sample_map):
    clash = sample_map.model_copy(deep=True)
    clash.elements[1].target = "tank"
    orphan = sample_map.model_copy(deep=True, update={"target_domain": "acoustics", "map_id": "x"})
    d = Curator(ScriptedHosted([json.dumps(_payload([clash, orphan]))]), vocab, libs).bootstrap("x")
    assert "non_injective_target" in {i.code for i in d.issues["hydraulics"]}
    assert any("no target library" in i.message for i in d.issues["acoustics"])


def test_bootstrap_uses_a_new_draft_library(vocab, libs, sample_map):
    new_lib = libs["hydraulics"].model_copy(update={"domain": "pneumatics"})
    m = sample_map.model_copy(update={"target_domain": "pneumatics"})
    d = Curator(ScriptedHosted([json.dumps(_payload([m], [new_lib]))]), vocab, libs).bootstrap("x")
    assert d.issues == {"pneumatics": []}
    assert [lib.domain for lib in d.libraries] == ["pneumatics"]


def test_apply_draft_refuses_maps_with_issues(tmp_path, vocab, libs, sample_map):
    bad = sample_map.model_copy(deep=True)
    bad.elements[0].role = "pressure"
    d = CuratorDraft(domain_key_suggestion="data-capture", source_domain="d", maps=[bad], libraries=[],
                     issues={"hydraulics": [MapIssue(code="unknown_role", entry_id="e1", message="")]}, notes="")
    with pytest.raises(ValueError):
        apply_draft(d, "data-capture", ["hydraulics"], MapStore(tmp_path))


def test_apply_draft_confirms_and_saves(tmp_path, vocab, libs, sample_map):
    new_lib = libs["hydraulics"].model_copy(update={"domain": "pneumatics"})
    pneu = sample_map.model_copy(update={"target_domain": "pneumatics", "map_id": "p"})
    d = Curator(ScriptedHosted([json.dumps(_payload([sample_map, pneu], [new_lib]))]), vocab, libs).bootstrap("x")
    store = MapStore(tmp_path, seed_libraries=libs)
    saved = apply_draft(d, "my-domain", ["pneumatics"], store)
    assert [m.domain_key for m in saved] == ["my-domain"]
    assert store.targets("my-domain") == ["pneumatics"]
    entry = store.latest("my-domain", "pneumatics").elements[0]
    assert entry.status == "confirmed" and entry.provenance.confirmed_by == "user"
    assert entry.provenance.confirmed_at == date.today()
    assert "pneumatics" in store.libraries()
    with pytest.raises(ValueError):
        apply_draft(d, "my-domain", ["electrical"], store)


def test_hostile_replies_become_hosted_model_error(vocab, libs):
    deep = "[" * 100_000 + "]" * 100_000
    nested = "{" + '"a":' * 1 + deep + "}"
    for reply in [nested, "{" + " " * 600_000 + "}"]:
        hosted = ScriptedHosted([reply, reply])
        with pytest.raises(HostedModelError):
            Curator(hosted, vocab, libs).bootstrap("x")
        assert len(hosted.calls) == 2


def test_blank_line_reply_after_a_fence_is_fast(vocab, libs):
    import time

    reply = "```json\n" + "\n" * 400_000
    hosted = ScriptedHosted([reply, reply])
    started = time.monotonic()
    with pytest.raises(HostedModelError):
        Curator(hosted, vocab, libs).bootstrap("x")
    assert time.monotonic() - started < 2


def test_fenced_block_with_trailing_spaces_and_plain_fence(vocab, libs, sample_map):
    body = json.dumps(_payload([sample_map]))
    for reply in [f"Here:\n```json   \n{body}\n   ```\nthanks", f"```\n{body}\n```"]:
        d = Curator(ScriptedHosted([reply]), vocab, libs).bootstrap("x")
        assert d.maps[0].target_domain == "hydraulics"


def test_prompt_includes_library_schema(vocab, libs, sample_map):
    hosted = ScriptedHosted([json.dumps(_payload([sample_map]))])
    Curator(hosted, vocab, libs).bootstrap("x")
    assert "TargetLibrary JSON Schema" in hosted.calls[0][-1].content
    assert '"supported_roles"' in hosted.calls[0][-1].content


def test_bad_target_name_and_duplicate_targets_are_issues(vocab, libs, sample_map):
    bad = sample_map.model_copy(update={"target_domain": "!!!", "map_id": "b"})
    d = Curator(ScriptedHosted([json.dumps(_payload([sample_map, sample_map, bad]))]), vocab, libs).bootstrap("x")
    assert any(i.code == "duplicate_id" and i.entry_id is None for i in d.issues["hydraulics"])
    assert "invalid_name" in {i.code for i in d.issues["!!!"]}


def test_apply_draft_requires_a_checked_target_and_writes_nothing_on_failure(tmp_path, libs, sample_map):
    store = MapStore(tmp_path, seed_libraries=libs)
    unchecked = CuratorDraft(domain_key_suggestion="d", source_domain="d", maps=[sample_map], libraries=[], issues={}, notes="")
    with pytest.raises(ValueError):
        apply_draft(unchecked, "data-capture", ["hydraulics"], store)
    bad_key = CuratorDraft(domain_key_suggestion="d", source_domain="d", maps=[sample_map], libraries=[],
                           issues={"hydraulics": []}, notes="")
    with pytest.raises(ValueError):
        apply_draft(bad_key, "../escape", ["hydraulics"], store)
    assert not (tmp_path / "maps").exists() and not (tmp_path / "libraries").exists()


def test_library_slug_collision_never_overwrites(tmp_path, vocab, libs, sample_map):
    store = MapStore(tmp_path)
    original = libs["hydraulics"].model_copy(update={"domain": "pneumatics"})
    store.save_library(original)
    clash = libs["structural"].model_copy(update={"domain": "Pneumatics"})
    m = sample_map.model_copy(update={"target_domain": "Pneumatics"})
    d = CuratorDraft(domain_key_suggestion="d", source_domain="d", maps=[m], libraries=[clash],
                     issues={"Pneumatics": []}, notes="")
    apply_draft(d, "data-capture", ["Pneumatics"], store)
    assert store.libraries()["pneumatics"].laws == original.laws
    with pytest.raises(FileExistsError):
        store.save_library(clash)


def test_second_apply_appends_a_new_version(tmp_path, vocab, libs, sample_map):
    d = Curator(ScriptedHosted([json.dumps(_payload([sample_map]))]), vocab, libs).bootstrap("x")
    store = MapStore(tmp_path, seed_libraries=libs)
    apply_draft(d, "data-capture", ["hydraulics"], store)
    assert apply_draft(d, "data-capture", ["hydraulics"], store)[0].version == 2


def test_comment_returns_hosted_text(sample_map, vocab, libs):
    hosted = ScriptedHosted(["Same role. confirm"])
    entry = sample_map.elements[1].model_copy(update={"id": "prov-1", "source": "throttle", "target": "valve", "status": "provisional"})
    p = Proposal(id="p1", domain_key="data-capture", target_domain="hydraulics", entry=entry,
                 rationale="limits flow", session_id=None, created_at=datetime(2026, 11, 23))
    assert Curator(hosted, vocab, libs).comment(p, Frame(sample_map)) == "Same role. confirm"
    prompt = hosted.calls[0][-1].content
    assert "throttle -> valve" in prompt and "limits flow" in prompt
