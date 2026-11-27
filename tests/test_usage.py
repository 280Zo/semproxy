import stat
from datetime import timedelta

from semproxy.usage import UsageLog, UsageRecord, current_context, usage_context


def _record(**kw) -> UsageRecord:
    base = {"provider": "local", "model": "m", "role": "local", "attempts": 1, "ok": True, "latency_s": 0.1, "cost": 0.0, "cost_source": "none"}
    return UsageRecord(**{**base, **kw})


def test_record_has_no_text_fields():
    assert not {"text", "content", "prompt", "messages"} & set(UsageRecord.model_fields)


def test_log_is_owner_only(tmp_path):
    path = tmp_path / "usage" / "usage.jsonl"
    UsageLog(path).write(_record())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_context_is_picked_up(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    assert current_context() == (None, None, None)
    with usage_context("s", 2, "turn"):
        assert current_context() == ("s", 2, "turn")
        log.write(_record())
    assert current_context() == (None, None, None)
    [rec] = log.records()
    assert rec.session_id == "s"
    assert rec.turn_index == 2
    assert rec.phase == "turn"


def test_explicit_fields_win_over_context(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    with usage_context("s", 2, "turn"):
        log.write(_record(session_id="other", turn_index=7, phase="encode"))
    [rec] = log.records()
    assert (rec.session_id, rec.turn_index, rec.phase) == ("other", 7, "encode")


def test_total_filters_by_turn(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    log.write(_record(session_id="s", turn_index=1, role="frontier", cost=0.5, cost_source="opencode"))
    log.write(_record(session_id="s", turn_index=2, role="frontier", cost=0.25, cost_source="opencode"))
    log.write(_record(session_id="s", turn_index=2, role="local", cost=0.0))
    log.write(_record(session_id="s", turn_index=2, role="frontier", cost=None, cost_source="unknown"))
    log.write(_record(session_id="t", turn_index=2, role="frontier", cost=1.0, cost_source="opencode"))
    assert log.total() == 1.75
    assert log.total(session_id="s") == 0.75
    assert log.total(session_id="s", turn_index=2) == 0.25
    assert log.total(session_id="s", turn_index=2, role="local") == 0.0
    assert log.total(turn_index=2, role="frontier") == 1.25


def test_record_time_is_utc():
    assert _record().at.utcoffset() == timedelta(0)


def test_total_filters_by_cost_unit(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    log.write(_record(cost=0.5, cost_unit="USD", cost_source="opencode"))
    log.write(_record(cost=2.0, cost_unit="credits", cost_source="opencode"))
    assert log.total(cost_unit="USD") == 0.5
    assert log.total(cost_unit="credits") == 2.0


def test_records_on_missing_file_is_empty(tmp_path):
    log = UsageLog(tmp_path / "nope.jsonl")
    assert log.records() == []
    assert log.total() == 0.0
