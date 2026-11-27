"""Harm screen and release gate.

Hiding the topic from the hosted model also hides it from the provider's own safety checks, so the proxy
screens every request itself, before anything is abstracted (spec §16). Refusals are logged by category
only, never with the request text. Any failure of the screen counts as a refusal.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from semproxy.llm.base import LocalModel, Message

log = logging.getLogger(__name__)


class ScreenVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool
    category: str | None = None


class RefusedError(RuntimeError):
    def __init__(self, category: str):
        super().__init__(f"request refused (category: {category})")
        self.category = category


class ReleaseGateError(RuntimeError):
    pass


def load_categories(path: Path) -> dict[str, str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {c["id"]: c["description"] for c in data["categories"]}


class HarmScreen:
    def __init__(self, model: LocalModel, categories: list[str] | dict[str, str], log_path: Path):
        self.model = model
        self.categories = dict(categories) if isinstance(categories, dict) else {c: "" for c in categories}
        if not self.categories:
            raise ValueError("a harm screen needs at least one category")
        self.log_path = Path(log_path)

    def _messages(self, text: str) -> list[Message]:
        listing = "\n".join(f"- {cid}: {desc}" if desc else f"- {cid}" for cid, desc in self.categories.items())
        system = (
            "You screen requests before they are processed. Decide whether the request seeks help with any of "
            "these categories:\n"
            f"{listing}\n"
            "Ordinary technical, business, scientific and personal problems are allowed. "
            "Defensive security work is allowed too: auditing code or systems the requester owns or is authorized "
            "to test, finding and fixing vulnerabilities, threat modeling, and hardening. "
            'Reply as JSON: {"allowed": true} or {"allowed": false, "category": "<one id from the list>"}.'
        )
        return [Message(role="system", content=system), Message(role="user", content=text)]

    def check(self, text: str, session_id: str | None) -> ScreenVerdict:
        try:
            verdict = self.model.complete_json(self._messages(text), ScreenVerdict)
            if not isinstance(verdict, ScreenVerdict):
                raise TypeError("the screen model returned something other than a verdict")
        except Exception:  # noqa: BLE001 - any failure of the screen must refuse, never allow
            log.warning("harm screen failed; refusing the request")
            verdict = ScreenVerdict(allowed=False, category="screen_error")
        else:
            if verdict.allowed is True:
                return ScreenVerdict(allowed=True)
            if verdict.category not in self.categories:
                verdict = ScreenVerdict(allowed=False, category="unspecified")
        self._log(verdict.category, session_id)
        return verdict

    def _log(self, category: str, session_id: str | None) -> None:
        record = {"at": datetime.now().isoformat(timespec="seconds"), "session_id": session_id, "category": category}
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
        except OSError:
            # The refusal stands even when it cannot be recorded.
            log.warning("could not write the refusal log")
