import json
from datetime import datetime

import pytest

import semproxy.cli as cli
from semproxy.cli import main
from semproxy.llm import ScriptedLocal
from semproxy.relations import Extraction, Relation
from semproxy.screen import ScreenVerdict
from semproxy.store import MapStore, Proposal, ProposalQueue


def _inputs(monkeypatch, *answers):
    queue = list(answers)

    def fake(prompt=""):
        if not queue:
            raise EOFError
        return queue.pop(0)

    monkeypatch.setattr("builtins.input", fake)


def _mock(tmp_path, replies):
    p = tmp_path / "hosted.json"
    p.write_text(json.dumps(replies))
    return f"mock:{p}"


def test_chat_unknown_domain_exits_2(tmp_path, capsys):
    rc = main(["chat", "--domain", "never-seen", "--data-dir", str(tmp_path), "--hosted", "mock:x.json"])
    assert rc == 2 and "semproxy curate --domain never-seen" in capsys.readouterr().out


def test_hosted_flag_rejects_real_provider(tmp_path, capsys):
    assert main(["chat", "--domain", "x", "--data-dir", str(tmp_path), "--hosted", "anthropic"]) == 2
    assert "No hosted provider adapter configured yet" in capsys.readouterr().out
    assert main(["chat", "--domain", "x", "--data-dir", str(tmp_path), "--hosted", "mock:"]) == 2


def test_invalid_domain_key_exits_2(tmp_path, capsys):
    assert main(["chat", "--domain", "../x", "--data-dir", str(tmp_path), "--hosted", "mock:x.json"]) == 2
    assert "Invalid domain key" in capsys.readouterr().out


def test_curate_accepts_a_clean_target(tmp_path, monkeypatch, capsys, sample_map):
    payload = {"domain_key_suggestion": "capture", "source_domain": "data capture",
               "maps": [sample_map.model_dump(mode="json")], "libraries": [], "notes": "check e3"}
    describe = tmp_path / "describe.txt"
    describe.write_text("A rig writes events to disks that fill up.")
    _inputs(monkeypatch, "maybe", "y")
    rc = main(["curate", "--domain", "data-capture", "--describe", str(describe), "--data-dir", str(tmp_path),
               "--hosted", _mock(tmp_path, [json.dumps(payload)])])
    out = capsys.readouterr().out
    assert rc == 0 and "storage array  ->  tank" in out and "Saved hydraulics as version 1." in out
    assert MapStore(tmp_path).latest("data-capture", "hydraulics").elements[0].status == "confirmed"


def test_curate_with_nothing_accepted_returns_1(tmp_path, monkeypatch, sample_map):
    payload = {"domain_key_suggestion": "c", "source_domain": "d", "maps": [sample_map.model_dump(mode="json")], "libraries": []}
    describe = tmp_path / "d.txt"
    describe.write_text("x")
    _inputs(monkeypatch, "n")
    assert main(["curate", "--domain", "data-capture", "--describe", str(describe), "--data-dir", str(tmp_path),
                 "--hosted", _mock(tmp_path, [json.dumps(payload)])]) == 1
    assert not MapStore(tmp_path).has_domain("data-capture")


def test_review_confirms_pending(tmp_path, monkeypatch, capsys, sample_map):
    store = MapStore(tmp_path)
    store.save_map(sample_map)
    entry = sample_map.elements[1].model_copy(update={"id": "prov-1", "source": "throttle", "target": "valve",
                                                      "role": "resistance", "status": "provisional"})
    ProposalQueue(tmp_path).add(Proposal(id="p1", domain_key="data-capture", target_domain="hydraulics", entry=entry,
                                         rationale="limits flow", session_id=None, created_at=datetime(2026, 11, 26)))
    _inputs(monkeypatch, "c")
    rc = main(["review", "--domain", "data-capture", "--data-dir", str(tmp_path),
               "--hosted", _mock(tmp_path, ["Same role. confirm"])])
    out = capsys.readouterr().out
    assert rc == 0 and "Curator: Same role. confirm" in out and "version 2" in out
    assert store.latest("data-capture", "hydraulics").version == 2


def test_chat_runs_a_turn_and_prints_flags(tmp_path, monkeypatch, capsys, sample_map):
    MapStore(tmp_path).save_map(sample_map)
    fills = Relation(subject="event stream", predicate="fills", object="storage array", kind="process")
    state = Relation(subject="tank", predicate="overflows", object="tank rim", kind="state")
    wrong = Relation(subject="operator", predicate="raise_limit", object="pipe rating", kind="action", action="raise_limit")
    allow = ScreenVerdict(allowed=True)
    script = [
        allow,
        Extraction(relations=[], terms=["event stream", "storage array"], numeric_claims=[], mechanisms=[]),
        allow,
        Extraction(relations=[fills], terms=["event stream", "storage array"], numeric_claims=[], mechanisms=[]),
        "The feed pipe fills the tank.",
        Extraction(relations=[state, wrong], terms=[], numeric_claims=[], mechanisms=["overflow"]),
        "Raise the bandwidth limit.",
        Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[]),
    ]
    monkeypatch.setattr(cli, "build_local", lambda url: ScriptedLocal(script))
    _inputs(monkeypatch, "The event stream fills the storage array.", ":quit")
    rc = main(["chat", "--domain", "data-capture", "--data-dir", str(tmp_path),
               "--hosted", _mock(tmp_path, ["The tank overflows. Raise the pipe rating."])])
    out = capsys.readouterr().out
    assert rc == 0 and "Raise the bandwidth limit." in out
    assert "[error] role_consistency:" in out


def _curated(tmp_path, sample_map):
    MapStore(tmp_path).save_map(sample_map)


@pytest.mark.parametrize("session", ["0" * 32, "not-an-id"])
def test_chat_rejects_a_missing_or_malformed_session(tmp_path, capsys, sample_map, session):
    _curated(tmp_path, sample_map)
    rc = main(["chat", "--domain", "data-capture", "--data-dir", str(tmp_path), "--session", session,
               "--hosted", _mock(tmp_path, [])])
    assert rc == 2 and "No session" in capsys.readouterr().out


def test_chat_rejects_a_session_from_another_domain(tmp_path, capsys, sample_map):
    from semproxy.frame import Frame
    from semproxy.session import SessionStore

    _curated(tmp_path, sample_map)
    other = sample_map.model_copy(update={"domain_key": "other-domain"})
    MapStore(tmp_path).save_map(other)
    ss = SessionStore(tmp_path)
    st = ss.create("other-domain", Frame(other))
    ss.save(st)
    rc = main(["chat", "--domain", "data-capture", "--data-dir", str(tmp_path), "--session", st.session_id,
               "--hosted", _mock(tmp_path, [])])
    assert rc == 2 and "belongs to domain 'other-domain'" in capsys.readouterr().out


def test_chat_rejects_missing_mock_or_constraints_file(tmp_path, capsys, sample_map):
    _curated(tmp_path, sample_map)
    assert main(["chat", "--domain", "data-capture", "--data-dir", str(tmp_path), "--hosted", f"mock:{tmp_path}/nope.json"]) == 2
    assert "Cannot read the mock reply file" in capsys.readouterr().out
    assert main(["chat", "--domain", "data-capture", "--data-dir", str(tmp_path), "--constraints", str(tmp_path / "nope.json"),
                 "--hosted", _mock(tmp_path, [])]) == 2
    assert "Cannot read the constraints file" in capsys.readouterr().out


def test_curate_failure_is_a_clean_message_without_reply_text(tmp_path, capsys):
    describe = tmp_path / "d.txt"
    describe.write_text("x")
    rc = main(["curate", "--domain", "data-capture", "--describe", str(describe), "--data-dir", str(tmp_path),
               "--hosted", _mock(tmp_path, ["SECRET-REPLY not json", "SECRET-REPLY again"])])
    out = capsys.readouterr().out
    assert rc == 1 and "curate stopped (HostedModelError)" in out and "SECRET-REPLY" not in out
    assert main(["curate", "--domain", "data-capture", "--describe", str(tmp_path / "missing.txt"),
                 "--data-dir", str(tmp_path), "--hosted", _mock(tmp_path, [])]) == 1


def test_chat_reports_a_model_error_and_keeps_going(tmp_path, monkeypatch, capsys, sample_map):
    MapStore(tmp_path).save_map(sample_map)

    class Down:
        def complete_json(self, messages, schema):
            from semproxy.llm import LocalModelError

            raise LocalModelError("down")

    monkeypatch.setattr(cli, "build_local", lambda url: Down())
    _inputs(monkeypatch, "hello", ":quit")
    rc = main(["chat", "--domain", "data-capture", "--data-dir", str(tmp_path), "--hosted", _mock(tmp_path, [])])
    out = capsys.readouterr().out
    # The screen fails closed when the local model is down, so the request is refused, not processed.
    assert rc == 0 and "Request refused (category: screen_error)." in out and "down" not in out


def test_chat_prints_a_refusal_and_keeps_going(tmp_path, monkeypatch, capsys, sample_map):
    MapStore(tmp_path).save_map(sample_map)
    refuse = ScreenVerdict(allowed=False, category="MALICIOUS_CODE")
    monkeypatch.setattr(cli, "build_local", lambda url: ScriptedLocal([refuse, refuse]))
    _inputs(monkeypatch, "PLACEHOLDER_DISALLOWED_REQUEST", "PLACEHOLDER_DISALLOWED_REQUEST", ":quit")
    rc = main(["chat", "--domain", "data-capture", "--data-dir", str(tmp_path), "--hosted", _mock(tmp_path, [])])
    out = capsys.readouterr().out
    assert rc == 0 and out.count("Request refused (category: MALICIOUS_CODE).") == 2
    assert "PLACEHOLDER" not in (tmp_path / "refusals.jsonl").read_text()
