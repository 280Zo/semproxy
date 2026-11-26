from pydantic import BaseModel

from semproxy.llm.base import Message, T


class ScriptedLocal:
    """Test double: returns scripted responses in order and records every call."""

    def __init__(self, responses: list[BaseModel | str]):
        self._responses = list(responses)
        self.calls: list[list[Message]] = []

    @property
    def remaining(self) -> int:
        """Scripted responses not used yet; tests assert 0 to catch a skipped or reordered call."""
        return len(self._responses)

    def _next(self, messages: list[Message]) -> BaseModel | str:
        self.calls.append(list(messages))
        if not self._responses:
            raise AssertionError("script exhausted")
        return self._responses.pop(0)

    def complete_json(self, messages: list[Message], schema: type[T]) -> T:
        response = self._next(messages)
        if isinstance(response, str):
            return schema.model_validate_json(response)
        if not isinstance(response, schema):
            raise AssertionError(f"scripted {type(response).__name__} where {schema.__name__} was expected")
        return response

    def complete_text(self, messages: list[Message]) -> str:
        response = self._next(messages)
        if not isinstance(response, str):
            raise AssertionError(f"scripted {type(response).__name__} where text was expected")
        return response


class ScriptedHosted:
    is_test_double = True

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self.calls: list[list[Message]] = []

    def chat(self, messages: list[Message]) -> str:
        self.calls.append(list(messages))
        if not self._responses:
            raise AssertionError("script exhausted")
        return self._responses.pop(0)
