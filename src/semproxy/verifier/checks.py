"""The verifier's checks. All read the hosted answer on the target side (ruling R5)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from semproxy.constraints import constraint_env
from semproxy.decoder import DecodedTurn
from semproxy.expr import ExprError, UnknownQuantity, evaluate, names, parse
from semproxy.frame import Frame
from semproxy.laws import Mechanism, TargetLibrary
from semproxy.llm.base import LocalModel, LocalModelError, Message
from semproxy.relations import Relation, extract, map_relations
from semproxy.schema import Constraint, Element
from semproxy.validation import normalize_term
from semproxy.verifier.report import CheckResult, Flag, finish

_LIVE = ("confirmed", "provisional")


class JudgeVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["makes_sense", "does_not", "unsure"]
    reason: str


def _elements(frame: Frame) -> list[Element]:
    found = [e for e in frame.map.elements if e.status in _LIVE]
    found += [e for e in frame.provisional if isinstance(e, Element) and e.status in _LIVE]
    return found


def _element(frame: Frame, term: str) -> Element | None:
    entry = frame.lookup(term, "target")
    return entry if isinstance(entry, Element) else None


def _describe(r: Relation) -> str:
    return f"{r.subject} {r.predicate} {r.object}"


def _eval(expr: str, env: dict[str, float]) -> bool | None:
    """True/False, or None when a quantity is unknown or the expression cannot be evaluated."""
    try:
        return bool(evaluate(expr, env))
    except (UnknownQuantity, ExprError):
        return None


# 1. Unmapped terms and provisional entries ----------------------------------------------------

def check_unmapped(decoded: DecodedTurn, frame: Frame) -> CheckResult:
    flags = [Flag(check="unmapped", severity="warn", claim=t, reason="term has no confirmed counterpart") for t in decoded.unmapped]
    for r in decoded.source_relations:
        for term in (r.subject, r.object):
            entry = frame.lookup(term, "source")
            if entry is not None and frame.is_provisional(entry.id):
                flags.append(Flag(check="unmapped", severity="info", claim=_describe(r),
                                  reason=f"relies on the provisional mapping for {term!r}"))
                break
    return finish("unmapped", flags, checked=len(decoded.unmapped) + len(decoded.source_relations))


# 2. Mechanisms --------------------------------------------------------------------------------

def _match_mechanism(name: str, library: TargetLibrary) -> Mechanism | None:
    key = normalize_term(name)
    for m in library.mechanisms:
        if key in {normalize_term(n) for n in [m.name, *m.aliases]}:
            return m
    return None


def check_mechanisms(decoded: DecodedTurn, frame: Frame, library: TargetLibrary, constraints: list[Constraint]) -> CheckResult:
    env = constraint_env(constraints)
    breakpoints = {normalize_term(b.target_mechanism): b for b in frame.map.breakpoints}
    live_roles = {e.role for e in _elements(frame)} | {p.role for p in frame.map.processes if p.status in _LIVE}
    flags: list[Flag] = []
    skipped: list[str] = []
    mechanisms = decoded.target_extraction.mechanisms
    for name in mechanisms:
        mechanism = _match_mechanism(name, library)
        keys = {normalize_term(name)} | ({normalize_term(n) for n in [mechanism.name, *mechanism.aliases]} if mechanism else set())
        hit = next((breakpoints[k] for k in keys if k in breakpoints), None)
        if hit is not None:
            flags.append(Flag(check="mechanism", severity="error", claim=name,
                              reason=f"no counterpart in the original domain: {hit.reason}"))
            continue
        if mechanism is None:
            flags.append(Flag(check="mechanism", severity="warn", claim=name, reason="not a known mechanism of this target domain"))
            continue
        missing = [role for role in mechanism.required_roles if role not in live_roles]
        if missing:
            flags.append(Flag(check="mechanism", severity="error", claim=name,
                              reason=f"needs roles the map does not have: {', '.join(missing)}"))
            continue
        for element in (e for e in _elements(frame) if e.role in mechanism.required_roles):
            for condition in element.validity:
                if condition.expr is None:
                    continue
                result = _eval(condition.expr, env)
                if result is None:
                    skipped.append(f"{element.id}: {condition.expr}")
                elif result is False:
                    flags.append(Flag(check="mechanism", severity="warn", claim=name,
                                      reason=f"{element.target} is outside its valid range ({condition.expr})"))
    note = f"validity not evaluated (unknown quantity or bad expression): {'; '.join(skipped)}" if skipped else ""
    return finish("mechanism", flags, checked=len(mechanisms), note=note)


# 3. Role consistency --------------------------------------------------------------------------

def _failure_states(frame: Frame):
    """States a transition leads into, except the first listed state, which is the normal regime."""
    live = [s for s in frame.map.states if s.status in _LIVE]
    destinations = {t.to_id for t in frame.map.transitions}
    normal = live[0].id if live else None
    return [s for s in live if s.id in destinations and s.id != normal]


def _governed_by_state(state) -> set[str]:
    if state.condition.expr is None:
        return set()
    return {n.split(".")[0] for n in names(parse(state.condition.expr))}


def _active_thresholds(decoded: DecodedTurn, frame: Frame, env: dict[str, float]) -> list[Element]:
    """Limits the answer or the measurements show as breached. Merely mentioning a limit does not count."""
    thresholds = {e.id: e for e in _elements(frame) if e.role == "threshold" and e.governs}
    failure_states = {s.id: s for s in _failure_states(frame)}
    active: dict[str, Element] = {}
    for r in decoded.target_extraction.relations:
        if r.kind != "state":
            continue
        ends = [frame.lookup(t, "target") for t in (r.subject, r.object)]
        ids = {e.id for e in ends if e is not None}
        governed = {e for s in ends if s is not None and s.id in failure_states for e in _governed_by_state(s)}
        for t in thresholds.values():
            # "tank overflows tank rim": the limit and the thing it governs are both named in one state relation.
            if (t.id in ids and t.governs in ids) or t.governs in governed:
                active[t.id] = t
    for state in failure_states.values():
        if state.condition.expr is not None and _eval(state.condition.expr, env) is True:
            for t in thresholds.values():
                if t.governs in _governed_by_state(state):
                    active[t.id] = t
    return list(active.values())


def _neighbours(frame: Frame, element_id: str) -> set[str]:
    linked = {element_id}
    for p in frame.map.processes:
        if p.status in _LIVE and element_id in (p.from_id, p.to_id):
            linked |= {p.from_id, p.to_id}
    for e in _elements(frame):
        if e.id == element_id and e.governs:
            linked.add(e.governs)
    return linked


def check_role_consistency(decoded: DecodedTurn, frame: Frame, constraints: list[Constraint]) -> CheckResult:
    actions = [r for r in decoded.target_extraction.relations if r.kind == "action"]
    active = _active_thresholds(decoded, frame, constraint_env(constraints))
    if not actions:
        return CheckResult(name="role_consistency", status="skipped", note="the answer recommends no action")
    flags: list[Flag] = []
    if not active:
        for r in actions:
            flags.append(Flag(check="role_consistency", severity="info", claim=_describe(r),
                              reason="no breached limit was identified, so this action was not checked"))
        return finish("role_consistency", flags, checked=0)

    governed = {t.governs for t in active}
    checked = 0
    for r in actions:
        target = _element(frame, r.object)
        if target is None:
            flags.append(Flag(check="role_consistency", severity="warn", claim=_describe(r),
                              reason="acts on something with no mapping, so it cannot be checked"))
            continue
        if r.action in ("raise_limit", "lower_limit"):
            checked += 1
            if target.id not in {t.id for t in active} and target.governs not in governed:
                flags.append(Flag(check="role_consistency", severity="error", claim=_describe(r),
                                  reason=f"changes a limit that does not govern the failing part ({', '.join(t.target for t in active)})"))
        elif r.action in ("increase", "decrease"):
            checked += 1
            if not any(g in _neighbours(frame, target.id) for g in governed):
                flags.append(Flag(check="role_consistency", severity="warn", claim=_describe(r),
                                  reason="acts on something not directly connected to the failing part"))
        else:
            flags.append(Flag(check="role_consistency", severity="info", claim=_describe(r),
                              reason=f"'{r.action}' actions are not checked against limits"))
    return finish("role_consistency", flags, checked=checked)


# 4. Quantitative ------------------------------------------------------------------------------

def check_quantitative(decoded: DecodedTurn, frame: Frame, constraints: list[Constraint], tolerance: float = 0.05) -> CheckResult:
    if not constraints:
        return CheckResult(name="quantitative", status="skipped", note="no measured constraints for this turn")
    env = constraint_env(constraints)
    claimed = dict(env)
    flags: list[Flag] = []
    for claim in decoded.target_extraction.numeric_claims:
        element = _element(frame, claim.element)
        if element is None:
            flags.append(Flag(check="quantitative", severity="warn", claim=f"{claim.element} {claim.ratio} = {claim.value:g}",
                              reason="refers to something with no mapping, so it cannot be checked"))
            continue
        key = f"{element.id}.{claim.ratio}"
        claimed[key] = claim.value
        if key in env and abs(claim.value - env[key]) > tolerance:
            flags.append(Flag(check="quantitative", severity="warn", claim=f"{claim.element} {claim.ratio} = {claim.value:g}",
                              reason=f"measured value is {env[key]:.2f}"))
    for element in _elements(frame):
        for condition in element.validity:
            if condition.expr and _eval(condition.expr, env) is not False and _eval(condition.expr, claimed) is False:
                flags.append(Flag(check="quantitative", severity="warn", claim=condition.expr,
                                  reason=f"the answer's numbers put {element.target} outside its valid range"))
    return finish("quantitative", flags, checked=len(decoded.target_extraction.numeric_claims))


# 5. Round trip --------------------------------------------------------------------------------

def _key(r: Relation) -> tuple:
    return (normalize_term(r.subject), normalize_term(r.predicate), normalize_term(r.object), r.kind)


def check_round_trip(decoded: DecodedTurn, frame: Frame, model: LocalModel, threshold: float = 0.8) -> CheckResult:
    reference = {_key(r) for r in map_relations(decoded.source_relations, frame, to="target").mapped}
    if not decoded.source_text.strip() or not reference:
        return CheckResult(name="round_trip", status="skipped", note="nothing was translated back")
    try:
        again = extract(decoded.source_text, "source", frame, model)
    except LocalModelError:
        return CheckResult(name="round_trip", status="skipped", note="local model could not re-read the answer")
    rebuilt = {_key(r) for r in map_relations(again.relations, frame, to="target").mapped}
    score = len(reference & rebuilt) / len(reference | rebuilt)
    flags = []
    if score < threshold:
        flags.append(Flag(check="round_trip", severity="warn", claim=decoded.source_text[:200],
                          reason=f"the translated answer keeps only {score:.0%} of the original relations"))
    return finish("round_trip", flags, checked=len(reference))


# 6. Two-analogy agreement (opt-in) ------------------------------------------------------------

def check_dual_agreement(primary: list[Relation], secondary: list[Relation], threshold: float = 0.7) -> CheckResult:
    a = {_key(r) for r in primary if r.kind == "action"}
    b = {_key(r) for r in secondary if r.kind == "action"}
    if not a and not b:
        return CheckResult(name="dual_analogy", status="skipped", note="neither analogy recommended an action")
    score = len(a & b) / len(a | b)
    flags = []
    if score < threshold:
        flags.append(Flag(check="dual_analogy", severity="warn", claim="recommended actions",
                          reason=f"the two analogies agree on only {score:.0%} of the recommended actions"))
    return finish("dual_analogy", flags, checked=len(a | b))


# 7. Local judge -------------------------------------------------------------------------------

def run_judge(items: list[str], context: str, model: LocalModel) -> CheckResult:
    if not items:
        return CheckResult(name="judge", status="skipped", note="nothing left for judgment")
    flags: list[Flag] = []
    for item in items:
        messages = [
            Message(role="system", content="Decide whether the claim makes sense for the system described. "
                    "Reply as JSON with verdict (makes_sense, does_not or unsure) and a one-sentence reason."),
            Message(role="user", content=f"System:\n{context}\n\nClaim:\n{item}"),
        ]
        try:
            verdict = model.complete_json(messages, JudgeVerdict)
        except LocalModelError:
            flags.append(Flag(check="judge", severity="info", claim=item, reason="the judge could not answer"))
            continue
        if verdict.verdict == "does_not":
            flags.append(Flag(check="judge", severity="warn", claim=item, reason=verdict.reason))
        elif verdict.verdict == "unsure":
            flags.append(Flag(check="judge", severity="info", claim=item, reason=verdict.reason))
    return finish("judge", flags, checked=len(items))
