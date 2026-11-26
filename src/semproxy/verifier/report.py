from typing import Literal

from pydantic import BaseModel, ConfigDict

CheckName = Literal["unmapped", "mechanism", "role_consistency", "quantitative", "round_trip", "dual_analogy", "judge"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Flag(_Model):
    check: CheckName
    severity: Literal["info", "warn", "error"]
    claim: str
    reason: str


class CheckResult(_Model):
    name: CheckName
    status: Literal["passed", "flagged", "skipped"]
    flags: list[Flag] = []
    checked: int = 0
    note: str = ""


class VerificationReport(_Model):
    results: list[CheckResult]

    @property
    def flags(self) -> list[Flag]:
        return [f for r in self.results for f in r.flags]

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.flags)

    def result(self, name: CheckName) -> CheckResult | None:
        return next((r for r in self.results if r.name == name), None)


def finish(name: CheckName, flags: list[Flag], checked: int, note: str = "") -> CheckResult:
    return CheckResult(name=name, status="flagged" if flags else "passed", flags=flags, checked=checked, note=note)
