import logging
import math
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from semproxy.frame import Frame
from semproxy.laws import TargetLibrary
from semproxy.llm.base import LocalModel, Message
from semproxy.relations import _foreign_terms
from semproxy.schema import Constraint, Element

log = logging.getLogger(__name__)

# A ratio this large would nearly reveal the raw numerator, and no failure analysis needs it.
MAX_RATIO = 1000.0
_RATIO_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class Measurement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    value: float = Field(allow_inf_nan=False)
    unit: str


class Telemetry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measurements: list[Measurement] = []


class UnitMismatchError(ValueError):
    pass


def load_telemetry(path: Path) -> Telemetry:
    return Telemetry.model_validate_json(Path(path).read_text(encoding="utf-8"))


_EXTRACT_TELEMETRY = """Extract every measured quantity stated in the text as (name, value, unit).
Use short snake_case names. Copy values and units exactly as written. Do not compute or estimate anything."""


def extract_telemetry(text: str, model: LocalModel) -> Telemetry:
    messages = [Message(role="system", content=_EXTRACT_TELEMETRY), Message(role="user", content=text)]
    return model.complete_json(messages, Telemetry)


def _live_elements(frame: Frame) -> list[Element]:
    from_map = [e for e in frame.map.elements if e.status in ("confirmed", "provisional")]
    provisional = [e for e in frame.provisional if isinstance(e, Element) and e.status in ("confirmed", "provisional")]
    unique: dict[str, Element] = {}
    for element in [*from_map, *provisional]:
        unique.setdefault(element.id, element)
    return list(unique.values())


def _safe_ratio_name(name: str, frame: Frame) -> bool:
    return bool(_RATIO_NAME.fullmatch(name)) and not _foreign_terms(name, frame, "source", "target")


class ConstraintInjector:
    def inject(self, telemetry: Telemetry, frame: Frame) -> list[Constraint]:
        measured: dict[str, Measurement] = {}
        for m in telemetry.measurements:
            if m.name in measured:
                raise ValueError(f"measurement {m.name!r} is given more than once")
            measured[m.name] = m

        constraints: list[Constraint] = []
        for element in _live_elements(frame):
            for binding in element.quantities:
                num, den = measured.get(binding.numerator), measured.get(binding.denominator)
                if num is None or den is None:
                    continue
                if num.unit.casefold() != den.unit.casefold():
                    raise UnitMismatchError(
                        f"{binding.numerator} is in {num.unit!r} but {binding.denominator} is in {den.unit!r}"
                    )
                if den.value == 0:
                    log.warning("skipping %s.%s: denominator %s is zero", element.id, binding.ratio, binding.denominator)
                    continue
                if not _safe_ratio_name(binding.ratio, frame):
                    log.warning("skipping %s: ratio name is not a plain target-side name", element.id)
                    continue
                value = num.value / den.value
                if not math.isfinite(value) or value < 0 or value > MAX_RATIO:
                    log.warning("skipping %s.%s: ratio is outside 0..%g", element.id, binding.ratio, MAX_RATIO)
                    continue
                constraints.append(
                    Constraint(
                        id=f"{element.id}.{binding.ratio}",
                        ratio=binding.ratio,
                        of=element.id,
                        value=value,
                        source_basis=f"telemetry:{binding.numerator}/{binding.denominator}",
                    )
                )
        return constraints


def constraint_env(constraints: list[Constraint]) -> dict[str, float]:
    return {f"{c.of}.{c.ratio}": c.value for c in constraints}


def render_laws(constraints: list[Constraint], frame: Frame, library: TargetLibrary) -> str:
    """The target world's laws plus its current conditions, in target names and ratios only."""
    targets = {e.id: e.target for e in _live_elements(frame)}
    lines = ["Laws of this system:"]
    lines += [f"- {law.text}" for law in library.laws]
    current = [c for c in constraints if c.of in targets]
    if current:
        lines.append("Current conditions:")
        lines += [f"- The {targets[c.of]} has a {c.ratio} ratio of {c.value:.2f}." for c in current]
    return "\n".join(lines)
