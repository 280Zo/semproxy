import json
import subprocess

import pytest

from semproxy.llm import HostedModelError, Message
from semproxy.llm.opencode_frontier import OpenCodeFrontier, flatten
from semproxy.screen import ReleaseGateError
from semproxy.usage import UsageLog, usage_context

SECRET = "PLACEHOLDER_SECRET_TOPIC"
OK_OUTPUT = {"output": {"text": "the answer", "tokens": {"input": 4, "output": 5, "reasoning": 0, "cache": {"read": 3, "write": 1702}}, "cost": 0.25}}


class FakeRunner:
    def __init__(self, result=None, *, returncode=0, stdout=None, stderr="", raises=None):
        self.calls: list[tuple[list[str], float]] = []
        self.returncode = returncode
        self.stdout = json.dumps(OK_OUTPUT) if stdout is None else stdout
        self.stderr = stderr
        self.raises = raises

    def __call__(self, cmd, timeout):
        self.calls.append((cmd, timeout))
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, self.stderr)


def _frontier(runner, usage_log=None, location="/home/u/my project&x"):
    return OpenCodeFrontier(location=location, model="anthropic/claude-opus-5-5", role="frontier",
                            usage_log=usage_log, opencode_bin="/opt/opencode", timeout=12.5, runner=runner)


MESSAGES = [Message(role="system", content="be brief"), Message(role="user", content="hi")]


def test_command_is_an_argument_list_with_location():
    runner = FakeRunner()
    assert _frontier(runner).chat(MESSAGES) == "the answer"
    [(cmd, timeout)] = runner.calls
    assert timeout == 12.5
    assert cmd[:4] == ["/opt/opencode", "api", "post", "/api/rpc/semproxy/generate?location[directory]=%2Fhome%2Fu%2Fmy%20project%26x"]
    assert cmd[4] == "--data"
    assert len(cmd) == 6
    assert json.loads(cmd[5]) == {"input": {"model": "anthropic/claude-opus-5-5", "session": "", "prompt": flatten(MESSAGES)}}


def test_flatten_renders_system_and_history():
    messages = [
        Message(role="system", content="You are a hydraulics engineer."),
        Message(role="user", content="Why does the valve stick?"),
        Message(role="assistant", content="Check the spool."),
        Message(role="user", content="It is clean."),
    ]
    assert flatten(messages) == (
        "System:\nYou are a hydraulics engineer.\n\n"
        "User:\nWhy does the valve stick?\n\n"
        "Assistant:\nCheck the spool.\n\n"
        "User:\nIt is clean."
    )


def test_request_carries_session_from_context():
    runner = FakeRunner()
    with usage_context("sess-1", 3, "turn"):
        _frontier(runner).chat(MESSAGES)
    assert json.loads(runner.calls[0][0][5])["input"]["session"] == "sess-1"


def test_usage_record_from_rpc_output(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    with usage_context("sess-1", 3, "turn"):
        _frontier(FakeRunner(), usage_log=log).chat(MESSAGES)
    [rec] = log.records()
    assert (rec.provider, rec.model, rec.role) == ("anthropic", "claude-opus-5-5", "frontier")
    assert (rec.session_id, rec.turn_index, rec.phase) == ("sess-1", 3, "turn")
    assert (rec.prompt_tokens, rec.completion_tokens, rec.reasoning_tokens, rec.cached_tokens) == (4, 5, 0, 3)
    assert (rec.cost, rec.cost_unit, rec.cost_source) == (0.25, "USD", "opencode")
    assert rec.ok is True and rec.attempts == 1 and rec.latency_s >= 0


def test_usage_record_tolerates_missing_tokens(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    stdout = json.dumps({"output": {"text": "t", "tokens": {"input": "4", "cache": None}}})
    assert _frontier(FakeRunner(stdout=stdout), usage_log=log).chat(MESSAGES) == "t"
    [rec] = log.records()
    assert (rec.prompt_tokens, rec.completion_tokens, rec.reasoning_tokens, rec.cached_tokens) == (None, None, None, None)
    assert rec.cost is None and rec.ok is True


LEAKY = f"{SECRET} at /home/u/my project&x"


@pytest.mark.parametrize(
    ("runner", "expected"),
    [
        (FakeRunner(returncode=1, stdout=LEAKY, stderr=LEAKY), "exit code 1"),
        (FakeRunner(raises=subprocess.TimeoutExpired(["opencode"], 12.5, output=LEAKY, stderr=LEAKY)), "TimeoutExpired"),
        (FakeRunner(raises=UnicodeDecodeError("utf-8", LEAKY.encode(), 0, 1, "invalid start byte")), "UnicodeDecodeError"),
        (FakeRunner(raises=ValueError(LEAKY)), "ValueError"),
        (FakeRunner(stdout=json.dumps({"output": {"error": "rate_limit"}}), stderr=LEAKY), "rate_limit"),
        (FakeRunner(stdout=json.dumps({"output": {"error": f"{SECRET} oops"}})), "unknown"),
        (FakeRunner(stdout=LEAKY, stderr=LEAKY), "JSONDecodeError"),
        (FakeRunner(stdout=json.dumps({"output": {"text": 5}})), "no text"),
        (FakeRunner(stdout=json.dumps([LEAKY])), "no text"),
    ],
)
def test_rpc_failure_raises_hosted_model_error(tmp_path, runner, expected):
    log = UsageLog(tmp_path / "usage.jsonl")
    messages = [Message(role="user", content=SECRET)]
    with pytest.raises(HostedModelError) as info:
        _frontier(runner, usage_log=log).chat(messages)
    text = str(info.value)
    assert expected in text
    assert SECRET not in text and "my project" not in text
    # No chained exception that a traceback would print (a JSONDecodeError carries the whole stdout).
    assert info.value.__cause__ is None and info.value.__suppress_context__ is True
    [rec] = log.records()
    assert rec.ok is False and rec.attempts == 1 and rec.cost_source == "opencode"


def test_failed_log_write_only_warns(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("")
    log = UsageLog(blocker / "usage.jsonl")
    assert _frontier(FakeRunner(), usage_log=log).chat(MESSAGES) == "the answer"
    assert "could not write the usage log" in caplog.text


def test_default_runner_captures_text_without_a_shell(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        return subprocess.CompletedProcess(cmd, 0, json.dumps(OK_OUTPUT), "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    frontier = OpenCodeFrontier(location="/w", model="anthropic/claude-opus-5-5", role="frontier", usage_log=None, timeout=7.0)
    assert frontier.chat(MESSAGES) == "the answer"
    assert seen["cmd"][0] == "opencode"
    assert {k: v for k, v in seen.items() if k != "cmd"} == {"capture_output": True, "text": True, "timeout": 7.0}


def test_is_not_a_test_double_so_gate_applies(proxy_env_factory):
    frontier = _frontier(FakeRunner())
    assert frontier.is_test_double is False
    with pytest.raises(ReleaseGateError):
        proxy_env_factory(hosted_factory=lambda: frontier, screen=None)
