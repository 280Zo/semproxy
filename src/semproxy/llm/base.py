from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T", bound=BaseModel)


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class LocalModelError(RuntimeError):
    pass


class HostedModelError(RuntimeError):
    pass


class LocalModel(Protocol):
    def complete_json(self, messages: list[Message], schema: type[T]) -> T: ...

    def complete_text(self, messages: list[Message]) -> str: ...


class HostedModel(Protocol):
    is_test_double: bool

    def chat(self, messages: list[Message]) -> str: ...
