"""Usage records for model calls: who was called, how much, and at what cost. Never message text."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

_context: ContextVar[tuple[str | None, int | None, str | None]] = ContextVar("usage_context", default=(None, None, None))


class UsageRecord(BaseModel):
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    provider: str
    model: str
    role: str
    session_id: str | None = None
    turn_index: int | None = None
    phase: str | None = None
    attempts: int
    ok: bool
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None
    latency_s: float
    cost: float | None = None
    cost_unit: str | None = None
    cost_source: Literal["opencode", "none", "unknown"]


@contextmanager
def usage_context(session_id: str | None, turn_index: int | None, phase: str) -> Iterator[None]:
    token = _context.set((session_id, turn_index, phase))
    try:
        yield
    finally:
        _context.reset(token)


def current_context() -> tuple[str | None, int | None, str | None]:
    return _context.get()


class UsageLog:
    """Append-only JSONL file of usage records, readable by its owner only."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def write(self, record: UsageRecord) -> None:
        session_id, turn_index, phase = current_context()
        filled = {
            key: value
            for key, value in (("session_id", session_id), ("turn_index", turn_index), ("phase", phase))
            if getattr(record, key) is None and value is not None
        }
        if filled:
            record = record.model_copy(update=filled)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(record.model_dump_json() + "\n")

    def records(self) -> list[UsageRecord]:
        if not self.path.exists():
            return []
        with open(self.path, encoding="utf-8") as fh:
            return [UsageRecord.model_validate_json(line) for line in fh if line.strip()]

    def total(
        self,
        session_id: str | None = None,
        turn_index: int | None = None,
        role: str | None = None,
        cost_unit: str | None = None,
    ) -> float:
        """Sum of known costs. Without `cost_unit` it adds every unit together, so pass one when they can differ."""
        return sum(
            (
                r.cost
                for r in self.records()
                if r.cost is not None
                and (session_id is None or r.session_id == session_id)
                and (turn_index is None or r.turn_index == turn_index)
                and (role is None or r.role == role)
                and (cost_unit is None or r.cost_unit == cost_unit)
            ),
            0.0,
        )
