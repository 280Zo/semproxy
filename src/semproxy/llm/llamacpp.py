import logging
import time
from collections.abc import Callable

import httpx
from pydantic import ValidationError

from semproxy.llm.base import LocalModelError, Message, T
from semproxy.usage import UsageLog, UsageRecord

log = logging.getLogger(__name__)

_TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cached_tokens")


def _tokens(usage: object) -> dict[str, int]:
    """Token counts from an OpenAI-style `usage` object, skipping whatever is missing."""
    if not isinstance(usage, dict):
        return {}
    found = {
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
    }
    return {k: v for k, v in found.items() if isinstance(v, int) and not isinstance(v, bool)}


class _Call:
    """Attempts and tokens of one logical call, across its retries."""

    def __init__(self) -> None:
        self.attempts = 0
        self.tokens: dict[str, int] = {}

    def add(self, usage: object) -> None:
        for key, value in _tokens(usage).items():
            self.tokens[key] = self.tokens.get(key, 0) + value


class LlamaCppClient:
    """LocalModel over llama-server's OpenAI-compatible chat endpoint."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        model: str = "local",
        timeout: float = 120.0,
        temperature: float = 0.2,
        transport: httpx.BaseTransport | None = None,
        usage_log: UsageLog | None = None,
        role: str = "local",
    ):
        self.model = model
        self.temperature = temperature
        self.usage_log = usage_log
        self.role = role
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    def _post(self, messages: list[Message], extra: dict, call: _Call) -> str:
        body = {
            "model": self.model,
            "messages": [m.model_dump() for m in messages],
            "temperature": self.temperature,
            "chat_template_kwargs": {"enable_thinking": False},
            **extra,
        }
        call.attempts += 1
        try:
            response = self._http.post("/v1/chat/completions", json=body)
            response.raise_for_status()
            payload = response.json()
            call.add(payload.get("usage") if isinstance(payload, dict) else None)
            content = payload["choices"][0]["message"]["content"]
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise LocalModelError(f"local model request failed: {exc}") from exc
        if not isinstance(content, str):
            raise LocalModelError("local model returned no text content")
        return content

    def _recorded[R](self, run: Callable[[_Call], R]) -> R:
        call = _Call()
        start = time.monotonic()
        ok = False
        try:
            result = run(call)
            ok = True
            return result
        finally:
            self._record(call, ok, time.monotonic() - start)

    def _record(self, call: _Call, ok: bool, latency_s: float) -> None:
        if self.usage_log is None:
            return
        record = UsageRecord(
            provider="local",
            model=self.model,
            role=self.role,
            attempts=call.attempts,
            ok=ok,
            latency_s=latency_s,
            cost=0.0,
            cost_source="none",
            **{k: call.tokens[k] for k in _TOKEN_FIELDS if k in call.tokens},
        )
        try:
            self.usage_log.write(record)
        except OSError:
            # A call must not fail because its usage could not be recorded.
            log.warning("could not write the usage log")

    def complete_text(self, messages: list[Message]) -> str:
        def run(call: _Call) -> str:
            try:
                return self._post(messages, {}, call)
            except LocalModelError as first:
                log.warning("local text call failed, retrying once: %s", first)
                return self._post(messages, {}, call)

        return self._recorded(run)

    def complete_json(self, messages: list[Message], schema: type[T]) -> T:
        extra = {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema(), "strict": True},
            }
        }

        def run(call: _Call) -> T:
            attempt = list(messages)
            last_error: Exception | None = None
            for _ in range(2):
                try:
                    reply = self._post(attempt, extra, call)
                    return schema.model_validate_json(reply)
                except ValidationError as exc:
                    last_error = exc
                    attempt = [
                        *messages,
                        Message(role="assistant", content=reply),
                        Message(role="user", content=f"Your last reply did not match the required JSON schema: {exc}. Reply again with valid JSON only."),
                    ]
                except LocalModelError as exc:
                    last_error = exc
            raise LocalModelError(f"local model gave no valid {schema.__name__} after a retry: {last_error}") from last_error

        return self._recorded(run)
