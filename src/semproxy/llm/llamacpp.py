import logging

import httpx
from pydantic import ValidationError

from semproxy.llm.base import LocalModelError, Message, T

log = logging.getLogger(__name__)


class LlamaCppClient:
    """LocalModel over llama-server's OpenAI-compatible chat endpoint."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        model: str = "local",
        timeout: float = 120.0,
        temperature: float = 0.2,
        transport: httpx.BaseTransport | None = None,
    ):
        self.model = model
        self.temperature = temperature
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    def _post(self, messages: list[Message], extra: dict) -> str:
        body = {
            "model": self.model,
            "messages": [m.model_dump() for m in messages],
            "temperature": self.temperature,
            "chat_template_kwargs": {"enable_thinking": False},
            **extra,
        }
        try:
            response = self._http.post("/v1/chat/completions", json=body)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise LocalModelError(f"local model request failed: {exc}") from exc
        if not isinstance(content, str):
            raise LocalModelError("local model returned no text content")
        return content

    def complete_text(self, messages: list[Message]) -> str:
        try:
            return self._post(messages, {})
        except LocalModelError as first:
            log.warning("local text call failed, retrying once: %s", first)
            return self._post(messages, {})

    def complete_json(self, messages: list[Message], schema: type[T]) -> T:
        extra = {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema(), "strict": True},
            }
        }
        attempt = list(messages)
        last_error: Exception | None = None
        for _ in range(2):
            try:
                reply = self._post(attempt, extra)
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
