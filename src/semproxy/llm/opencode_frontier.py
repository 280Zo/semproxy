import json
import logging
import re
import subprocess
import time
import urllib.parse
from collections.abc import Callable

from semproxy.llm.base import HostedModelError, Message
from semproxy.usage import UsageLog, UsageRecord, current_context

log = logging.getLogger(__name__)

_ROLE_MARKERS = {"system": "System:", "user": "User:", "assistant": "Assistant:"}
_ERROR_CODE = re.compile(r"^[a-z_]{1,32}$")

Runner = Callable[[list[str], float], subprocess.CompletedProcess]


def flatten(messages: list[Message]) -> str:
    """One prompt string for `session.generate`, a role marker above each message."""
    return "\n\n".join(f"{_ROLE_MARKERS[m.role]}\n{m.content}" for m in messages)


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _tokens(tokens: object) -> dict[str, int | None]:
    if not isinstance(tokens, dict):
        return {}
    cache = tokens.get("cache")
    return {
        "prompt_tokens": _int(tokens.get("input")),
        "completion_tokens": _int(tokens.get("output")),
        "reasoning_tokens": _int(tokens.get("reasoning")),
        "cached_tokens": _int(cache.get("read")) if isinstance(cache, dict) else None,
    }


class _Failure(Exception):
    """A failure whose message is safe to show: an exit code, an error code or an exception type."""


class OpenCodeFrontier:
    """HostedModel over the semproxy plugin's `generate` RPC, reached through the `opencode` CLI."""

    is_test_double = False

    def __init__(
        self,
        location: str,
        model: str,
        role: str,
        usage_log: UsageLog | None,
        opencode_bin: str = "opencode",
        timeout: float = 300.0,
        runner: Runner | None = None,
    ):
        self.location = location
        self.model = model
        self.role = role
        self.usage_log = usage_log
        self.opencode_bin = opencode_bin
        self.timeout = timeout
        self.runner = runner or _run

    def _command(self, prompt: str, session_id: str | None) -> list[str]:
        path = f"/api/rpc/semproxy/generate?location[directory]={urllib.parse.quote(self.location, safe='')}"
        body = {"input": {"model": self.model, "session": session_id or "", "prompt": prompt}}
        return [self.opencode_bin, "api", "post", path, "--data", json.dumps(body)]

    def _call(self, cmd: list[str]) -> dict:
        try:
            done = self.runner(cmd, self.timeout)
        except Exception as exc:
            # Any runner failure, e.g. UnicodeDecodeError on undecodable stdout, which carries that stdout.
            raise _Failure(type(exc).__name__) from None
        if done.returncode != 0:
            raise _Failure(f"exit code {done.returncode}")
        try:
            payload = json.loads(done.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            raise _Failure(type(exc).__name__) from None
        output = payload.get("output") if isinstance(payload, dict) else None
        if not isinstance(output, dict):
            raise _Failure("no text in the output")
        if "error" in output:
            code = output["error"]
            raise _Failure(f"error {code if isinstance(code, str) and _ERROR_CODE.match(code) else 'unknown'}")
        if not isinstance(output.get("text"), str):
            raise _Failure("no text in the output")
        return output

    def chat(self, messages: list[Message]) -> str:
        session_id, turn_index, _ = current_context()
        cmd = self._command(flatten(messages), session_id)
        start = time.monotonic()
        output: dict | None = None
        try:
            output = self._call(cmd)
        except _Failure as exc:
            raise HostedModelError(f"frontier request failed: {exc}") from None
        finally:
            self._record(output, session_id, turn_index, time.monotonic() - start)
        return output["text"]

    def _record(self, output: dict | None, session_id: str | None, turn_index: int | None, latency_s: float) -> None:
        if self.usage_log is None:
            return
        provider, _, model = self.model.partition("/")
        cost = output.get("cost") if output is not None else None
        record = UsageRecord(
            provider=provider,
            model=model,
            role=self.role,
            session_id=session_id,
            turn_index=turn_index,
            attempts=1,
            ok=output is not None,
            latency_s=latency_s,
            cost=float(cost) if isinstance(cost, int | float) and not isinstance(cost, bool) else None,
            cost_unit="USD",
            cost_source="opencode",
            **_tokens(output.get("tokens") if output is not None else None),
        )
        try:
            self.usage_log.write(record)
        except OSError:
            # A call must not fail because its usage could not be recorded.
            log.warning("could not write the usage log")
