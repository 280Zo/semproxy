# Semantic Proxy Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the full working Abstraction environment: a local proxy that restates any problem as an isomorphic problem in an unrelated target domain, gets a hosted model to reason there, maps the answer back, and verifies it.

**Architecture:** Python package `semproxy`. Typed isomorphism maps (pydantic) live in a versioned, append-only file store. A local model (llama.cpp, OpenAI-compatible HTTP, JSON-schema output) extracts typed relations and writes prose. Plain code does all term mapping and most verification. The hosted model sits behind a pluggable interface; only a scripted test double exists until a provider is chosen.

**Tech Stack:** Python ≥ 3.12 (machine has 3.14.10), uv, pydantic v2, httpx, pytest.

**Spec:** `docs/superpowers/specs/2026-11-23-semantic-proxy-layer-design.md`

## Global Constraints

- Domain-general: no code, prompt or fixture may assume a particular source domain. Examples are fixtures only.
- Never `eval`/`exec` anything. Expressions go through `semproxy.expr` only.
- Hosted-bound text never contains a source term, a source alias, the domain key, or a raw telemetry value (spec P3, P4).
- Constraints reach the hosted model only as dimensionless ratios (spec P3).
- Maps are append-only: a confirmed entry is never edited in place. A change is a new map version (spec P6).
- Pending confirmations never block a turn. Provisional claims are flagged (spec §16).
- A frame switch starts a fresh hosted history (spec §16).
- A new `domain_key` must go through the curator before turn 1 (spec §17).
- `domain_key` matches `^[a-z0-9][a-z0-9_-]{0,63}$`. All runtime files live under the data dir (default `.semproxy/`), and paths are built only from validated keys.
- Local schema calls: temperature 0.2, `chat_template_kwargs: {"enable_thinking": false}`, `response_format: json_schema` (spec §11).
- Telemetry files are JSON only (no YAML dependency). *Plan-level call.*
- Dependency installs (`uv add ...`) need the user's approval at execution time (package-management skill / AGENTS.md).
- Commits need the user's approval at execution time (AGENTS.md). Every "Commit" step means: show the command, message, and files, then wait for a yes.
- The harm screen (Task 17) is built **last**. Its tests use only the placeholders `CATEGORY_A` / `PLACEHOLDER_DISALLOWED_REQUEST`.
- Run tests with `uv run python3 -m pytest ...`.

## Review Focus

1. **Source vocabulary leaking into hosted text** (e.g. the local model writes "disk" in a hydraulics prompt). Expected: regenerate, then fail loudly. Never send. → Task 10, `test_encode_retries_then_raises_on_leak`.
2. **Mixed units in a ratio** (numerator MB, denominator GB). Expected: `UnitMismatchError`, not a wrong ratio. → Task 8, `test_unit_mismatch_raises`.
3. **The local model returns invalid JSON or an unknown role.** Expected: one retry, then `LocalModelError`. An unknown role never enters a map. → Task 5 `test_llamacpp_retries_once_then_raises`, Task 9 `test_propose_rejects_unknown_role`.
4. **The hosted answer is empty or uses no known terms.** Expected: a report full of flags, no crash. → Task 11, `test_verify_empty_answer_flags_not_crash`.
5. **Hostile expressions from curator output** (`__import__('os')`, attribute walks, giant inputs). Expected: `ExprError` at map validation. → Task 2, `test_rejects_hostile_expressions`.

---

## File Structure

```
pyproject.toml                         uv project, entry point semproxy = semproxy.cli:main
.gitignore                             .venv/, .semproxy/, .pmb/, __pycache__/
config/roles.json                      role vocabulary (bond graph + stock-and-flow + common)
config/libraries/{hydraulics,structural,electrical}.json   seed target-domain law libraries
examples/maps/architecture-structural.json   requested sample config (spec §7)
examples/maps/data-capture-hydraulics.json   overflow example (spec P2)
schema/isomorphism_map.schema.json     generated JSON Schema (deliverable 1)
src/semproxy/
  roles.py        role vocabulary model + loader
  schema.py       map models (Element, Process, State, …, IsomorphismMap) + schema export
  expr.py         safe expression language
  validation.py   validate_map
  laws.py         TargetLibrary, Law, Mechanism + loader
  store.py        MapStore, ProposalQueue, validate_domain_key
  llm/base.py     Message, LocalModel, HostedModel, LocalModelError
  llm/llamacpp.py LlamaCppClient
  llm/mock.py     ScriptedLocal, ScriptedHosted
  frame.py        Frame, FrameRef
  relations.py    Relation, Extraction, extract, map_relations, normalize_term
  constraints.py  Measurement, Telemetry, ConstraintInjector, render_laws
  curator.py      Curator, CuratorDraft, apply_draft
  teacher.py      Teacher
  selector.py     FrameSelector
  prompts.py      all prompt builders (wording is the builder's call)
  encoder.py      Encoder, EncodedTurn, find_leaks, LeakError
  decoder.py      Decoder, DecodedTurn
  verifier/checks.py   one function per check
  verifier/report.py   Flag, CheckResult, VerificationReport
  verifier/verifier.py Verifier
  session.py      SessionState, SessionStore, SwitchPolicy, TurnRecord
  proxy.py        SemanticProxy, TurnResult
  screen.py       HarmScreen (Task 17)
  cli.py          curate / review / chat
tests/            mirrors src; tests/fidelity/ holds the reference set
```

---

### Task 1: Project scaffold, role vocabulary, map schema

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/semproxy/__init__.py`, `src/semproxy/roles.py`, `src/semproxy/schema.py`, `config/roles.json`, `schema/isomorphism_map.schema.json`
- Test: `tests/test_roles.py`, `tests/test_schema.py`

**Interfaces:**
- Produces:
  - `RoleDef(id: str, framework: Literal["bond_graph","stock_flow","common"], description: str)`
  - `RoleVocabulary(version: str, roles: list[RoleDef])` with `.has(role_id: str) -> bool`
  - `load_role_vocabulary(path: Path) -> RoleVocabulary`
  - `EntryStatus = Literal["confirmed","provisional","rejected","deprecated"]`
  - `Provenance(proposed_by: Literal["curator","local","user"], confirmed_by: Literal["user"] | None, confirmed_at: date | None, rationale: str)`
  - `Condition(expr: str | None = None, text: str | None = None, judge_only: bool = False)`: at least one of expr/text. `judge_only` is True exactly when `expr` is None.
  - `QuantityBinding(ratio: str, numerator: str, denominator: str)`
  - `Element(kind: Literal["element"]="element", id, source, target, source_aliases: list[str]=[], target_aliases: list[str]=[], role: str, framework: str, governs: str | None = None, validity: list[Condition]=[], quantities: list[QuantityBinding]=[], status: EntryStatus, provenance: Provenance)`
  - `Process(kind: Literal["process"]="process", id, source, target, source_aliases=[], target_aliases=[], role: str, from_id: str, to_id: str, status, provenance)`
  - `State(kind: Literal["state"]="state", id, source, target, condition: Condition, status, provenance)`
  - `Transition(from_id: str, to_id: str, trigger: Condition)`
  - `Constraint(id: str, ratio: str, of: str, value: float, source_basis: str)`
  - `Breakpoint(target_mechanism: str, reason: str)`
  - `MapEntry = Annotated[Element | Process | State, Field(discriminator="kind")]`
  - `IsomorphismMap(map_id: str, version: int, domain_key: str, source_domain: str, target_domain: str, role_vocabulary_version: str, elements: list[Element], processes: list[Process], states: list[State], transitions: list[Transition], constraints: list[Constraint]=[], breakpoints: list[Breakpoint]=[])`
  - `export_json_schema(path: Path) -> None`

- [ ] **Step 1:** Create `pyproject.toml` (src layout, package `semproxy`, script `semproxy = "semproxy.cli:main"`, pytest `testpaths=["tests"]`, marker `live`) and `.gitignore` (`.venv/`, `.semproxy/`, `.pmb/`, `__pycache__/`, `*.pyc`). With approval, run `uv add pydantic httpx` and `uv add --dev pytest`.
- [ ] **Step 2:** Write `config/roles.json` (version `"1"`) with exactly these role ids:
  - bond_graph: `effort`, `flow`, `storage`, `inertia`, `resistance`, `source`, `junction`
  - stock_flow: `stock`, `inflow`, `outflow`, `rate`, `delay`, `feedback_reinforcing`, `feedback_balancing`
  - common: `threshold`, `state`, `transition`

  Each role gets a one-line description.
- [ ] **Step 3: Write failing tests**

```python
def test_vocabulary_loads_all_roles():
    v = load_role_vocabulary(Path("config/roles.json"))
    assert v.has("storage") and v.has("feedback_balancing") and v.has("threshold")
    assert not v.has("pressure")
    assert len(v.roles) == 17

def test_condition_requires_expr_or_text():
    with pytest.raises(ValidationError):
        Condition()
    assert Condition(text="no partial writes").judge_only is True
    assert Condition(expr="ratio(a, b) < 1").judge_only is False

def test_map_entry_discriminates_kind():
    e = TypeAdapter(MapEntry).validate_python({"kind": "state", "id": "s1", "source": "saturated",
        "target": "tank full", "condition": {"expr": "e1.fill >= 1"}, "status": "confirmed",
        "provenance": {"proposed_by": "curator", "confirmed_by": "user",
                       "confirmed_at": "2026-11-23", "rationale": "r"}})
    assert isinstance(e, State)

def test_export_json_schema(tmp_path):
    p = tmp_path / "s.json"; export_json_schema(p)
    assert json.loads(p.read_text())["title"] == "IsomorphismMap"
```

- [ ] **Step 4:** Run `uv run python3 -m pytest tests/test_roles.py tests/test_schema.py -v`. Expected: FAIL (import errors).
- [ ] **Step 5:** Implement `roles.py` and `schema.py` with the signatures above. `Condition` uses a pydantic `model_validator` to set and check `judge_only`.
- [ ] **Step 6:** Run the tests. Expected: PASS. Generate `schema/isomorphism_map.schema.json` with `export_json_schema`.
- [ ] **Step 7:** Commit (with approval): `chore: scaffold semproxy with role vocabulary and map schema`.

---

### Task 2: Safe expression language

**Files:**
- Create: `src/semproxy/expr.py`
- Test: `tests/test_expr.py`

**Interfaces:**
- Produces:
  - `ExprError(Exception)`; `UnknownQuantity(ExprError)` with `.name: str`
  - `parse(source: str) -> ParsedExpr` (an opaque, validated tree)
  - `names(expr: ParsedExpr) -> set[str]`: dotted quantity names it references
  - `evaluate(expr: ParsedExpr | str, env: Mapping[str, float]) -> float | bool`

Approach: `ast.parse(source, mode="eval")`, then walk and allow only these nodes: `Expression, BoolOp(And/Or), UnaryOp(Not/USub), BinOp(Add/Sub/Mult/Div), Compare(Lt/LtE/Gt/GtE/Eq/NotEq), Constant(int/float), Name, Attribute` (an Attribute chain must end in a Name and gives a dotted name like `e1.fill`), and `Call` where the function is a bare Name in `{"ratio","min","max","abs"}`. `ratio(a, b)` = a / b. Limits: length ≤ 500 characters, ≤ 100 nodes. Evaluate by walking the tree yourself. Division by zero → `ExprError`.

- [ ] **Step 1: Write failing tests**

```python
def test_evaluates_ratio_and_comparison():
    assert evaluate("ratio(e1.level, e1.capacity) >= 0.9", {"e1.level": 9, "e1.capacity": 10}) is True
    assert evaluate("min(a, b) + 1", {"a": 2, "b": 5}) == 3

def test_names_collects_dotted_quantities():
    assert names(parse("ratio(e1.level, e1.capacity) < 1 and not x")) == {"e1.level", "e1.capacity", "x"}

def test_unknown_quantity():
    with pytest.raises(UnknownQuantity) as ei:
        evaluate("a > 1", {})
    assert ei.value.name == "a"

@pytest.mark.parametrize("src", [
    "__import__('os').system('x')", "a.__class__", "(lambda: 1)()", "[1,2]",
    "open('f')", "a if b else c", "x ** 2", "1" + " + 1" * 300,
])
def test_rejects_hostile_expressions(src):
    with pytest.raises(ExprError):
        parse(src)

def test_division_by_zero_is_expr_error():
    with pytest.raises(ExprError):
        evaluate("ratio(a, b)", {"a": 1, "b": 0})
```

Note that `a.__class__` must be rejected: reject any name segment that starts with `_`.

- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_expr.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `expr.py` as described.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: safe expression language for map conditions`.

---

### Task 3: Target libraries, map validation, sample configs

**Files:**
- Create: `src/semproxy/laws.py`, `src/semproxy/validation.py`, `config/libraries/hydraulics.json`, `config/libraries/structural.json`, `config/libraries/electrical.json`, `examples/maps/architecture-structural.json`, `examples/maps/data-capture-hydraulics.json`
- Test: `tests/test_laws.py`, `tests/test_validation.py`

**Interfaces:**
- Consumes: Task 1 models, Task 2 `parse`.
- Produces:
  - `Law(id: str, text: str, expr: str | None, roles: list[str])`
  - `Mechanism(name: str, aliases: list[str], required_roles: list[str])`
  - `TargetLibrary(domain: str, framework: Literal["bond_graph","stock_flow"], supported_roles: list[str], laws: list[Law], mechanisms: list[Mechanism])`
  - `load_libraries(directory: Path) -> dict[str, TargetLibrary]`, keyed by `domain`
  - `MapIssue(code: Literal["unknown_role","duplicate_id","non_injective_source","non_injective_target","dangling_ref","bad_expr","role_unsupported"], entry_id: str | None, message: str)`
  - `validate_map(m: IsomorphismMap, vocab: RoleVocabulary, library: TargetLibrary | None = None) -> list[MapIssue]`

Validation rules:
- Every role is in the vocabulary, and in `library.supported_roles` when a library is given.
- Ids are unique across elements, processes and states.
- Among **confirmed** elements and processes, normalized source terms are unique and normalized target terms are unique, aliases included. Normalize with casefold, collapsed whitespace and stripped punctuation; Task 6's `normalize_term` must use the same function, so define `normalize_term` here in `validation.py` and re-export it from `relations.py`.
- `from_id`/`to_id`/`governs`/transition ids exist.
- Every `Condition.expr` parses.

- [ ] **Step 1:** Write the libraries. Hydraulics must include the mechanisms `overflow` (required `storage`, `threshold`), `rupture` (`effort`, `threshold`) and `water hammer` (`inertia`, `flow`). Structural must include `progressive collapse` (`threshold`, `junction`) and `yield` (`effort`, `threshold`). Write both example maps: the architecture map uses exactly the rows in spec §7. The data-capture map has e1 storage "storage array"↔"tank", e2 "event stream"↔"feed pipe" (flow), e3 "writer"↔"drain" (outflow role `flow`), e4 threshold "capacity limit"↔"tank rim" governing e1, plus a pipe pressure-rating threshold e5 governing e2, and the breakpoint `water hammer`/"data has no momentum".
- [ ] **Step 2: Write failing tests**

```python
def test_example_maps_are_valid():
    vocab = load_role_vocabulary(Path("config/roles.json")); libs = load_libraries(Path("config/libraries"))
    for name, lib in [("architecture-structural", "structural"), ("data-capture-hydraulics", "hydraulics")]:
        m = IsomorphismMap.model_validate_json(Path(f"examples/maps/{name}.json").read_text())
        assert validate_map(m, vocab, libs[lib]) == []

def test_detects_non_injective_target(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[1].target = m.elements[0].target.upper() + "  "
    assert "non_injective_target" in {i.code for i in validate_map(m, vocab)}

def test_detects_unknown_role_dangling_and_bad_expr(sample_map, vocab):
    m = sample_map.model_copy(deep=True)
    m.elements[0].role = "pressure"; m.processes[0].to_id = "nope"
    m.states[0].condition = Condition(expr="__import__('os')")
    assert {"unknown_role", "dangling_ref", "bad_expr"} <= {i.code for i in validate_map(m, vocab)}
```

  Put the `sample_map` (data-capture example) and `vocab` fixtures in `tests/conftest.py`.
- [ ] **Step 3:** Run `uv run python3 -m pytest tests/test_laws.py tests/test_validation.py -v`. Expected: FAIL.
- [ ] **Step 4:** Implement `laws.py` and `validation.py`.
- [ ] **Step 5:** Run the tests. Expected: PASS.
- [ ] **Step 6:** Commit (with approval): `feat: target law libraries, map validation, sample maps`.

---

### Task 4: Versioned map store and proposal queue

**Files:**
- Create: `src/semproxy/store.py`
- Test: `tests/test_store.py`

**Interfaces:**
- Consumes: Task 1 models, Task 3 `TargetLibrary`.
- Produces:
  - `InvalidKeyError(ValueError)`; `validate_domain_key(key: str) -> str`
  - `MapStore(root: Path)`:
    - `save_map(m: IsomorphismMap) -> IsomorphismMap`: assigns `version = latest + 1` (1 if none) and writes `root/maps/<domain_key>/<target_slug>/v<n>.json` with exclusive create
    - `latest(domain_key, target_domain) -> IsomorphismMap | None`
    - `get(domain_key, target_domain, version) -> IsomorphismMap`
    - `targets(domain_key) -> list[str]`
    - `has_domain(domain_key) -> bool`
    - `save_library(lib: TargetLibrary) -> None`
    - `libraries() -> dict[str, TargetLibrary]`: stored ones override nothing; seed + stored merged, and a name collision raises
  - `Proposal(id: str, domain_key: str, target_domain: str, entry: MapEntry, rationale: str, session_id: str | None, created_at: datetime, status: Literal["pending","confirmed","rejected"] = "pending", curator_comment: str | None = None)`
  - `ProposalQueue(root: Path)`:
    - `add(p: Proposal) -> None`
    - `pending(domain_key) -> list[Proposal]`
    - `resolve(proposal_id, decision: Literal["confirm","reject"], store: MapStore, edited: MapEntry | None = None) -> IsomorphismMap | None`

    Confirm builds a new map version from latest plus the entry (or `edited`), with `status="confirmed"` and `provenance.confirmed_by="user"` and `confirmed_at=today`. A proposal whose id collides with an existing confirmed entry's id deprecates the old entry in the new version instead of editing it. The queue is stored as `root/proposals/<domain_key>.jsonl` and rewritten atomically (tmp + `os.replace`).
  - `target_slug(target_domain: str) -> str` (slugified with the same regex as the domain key)

- [ ] **Step 1: Write failing tests**

```python
def test_versions_are_append_only(tmp_path, sample_map):
    s = MapStore(tmp_path)
    v1 = s.save_map(sample_map); v2 = s.save_map(sample_map)
    assert (v1.version, v2.version) == (1, 2)
    assert s.get("data-capture", "hydraulics", 1) == v1
    assert len(list((tmp_path / "maps/data-capture/hydraulics").glob("v*.json"))) == 2

@pytest.mark.parametrize("bad", ["../x", "A", "", "a/b", "x" * 65, ".hidden"])
def test_rejects_bad_domain_keys(bad):
    with pytest.raises(InvalidKeyError):
        validate_domain_key(bad)

def test_confirm_proposal_creates_new_version_and_deprecates(tmp_path, sample_map):
    s = MapStore(tmp_path); s.save_map(sample_map); q = ProposalQueue(tmp_path)
    replacement = sample_map.elements[0].model_copy(update={"target": "reservoir", "status": "provisional"})
    q.add(Proposal(id="p1", domain_key="data-capture", target_domain="hydraulics", entry=replacement,
                   rationale="r", session_id=None, created_at=datetime(2026, 11, 23)))
    m2 = q.resolve("p1", "confirm", s)
    by_id = {e.id: e for e in m2.elements}
    assert m2.version == 2 and q.pending("data-capture") == []
    assert by_id["e1"].status == "deprecated" and by_id["e1"].target == "tank"
    assert by_id["e1@v2"].status == "confirmed" and by_id["e1@v2"].target == "reservoir"
    assert s.get("data-capture", "hydraulics", 1).elements[0].status == "confirmed"
```

  The example map's `domain_key` is `data-capture`. A replacement gets the id `<old id>@v<new version>`. Deprecated entries keep their id but are excluded from lookups and from injectivity checks.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_store.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `store.py`.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: append-only map store and proposal queue`.

---

### Task 5: Model interfaces, llama.cpp client, scripted doubles

**Files:**
- Create: `src/semproxy/llm/__init__.py`, `llm/base.py`, `llm/llamacpp.py`, `llm/mock.py`
- Test: `tests/test_llm.py`

**Interfaces:**
- Produces:
  - `Message(role: Literal["system","user","assistant"], content: str)`
  - `class LocalModel(Protocol)`: `complete_json(messages: list[Message], schema: type[T]) -> T`; `complete_text(messages: list[Message]) -> str`
  - `class HostedModel(Protocol)`: `is_test_double: bool`; `chat(messages: list[Message]) -> str`
  - `LocalModelError(RuntimeError)`, `HostedModelError(RuntimeError)`
  - `LlamaCppClient(base_url: str = "http://127.0.0.1:8080", model: str = "local", timeout: float = 120.0, temperature: float = 0.2, transport: httpx.BaseTransport | None = None)` implements `LocalModel`. It POSTs `/v1/chat/completions`. JSON calls send `response_format={"type":"json_schema","json_schema":{"name":schema.__name__,"schema":schema.model_json_schema(),"strict":True}}` and `chat_template_kwargs={"enable_thinking": False}`. On HTTP error or pydantic validation failure it retries once, appending the validation error as a user message, then raises `LocalModelError`.
  - `ScriptedLocal(responses: list[BaseModel | str])`: pops in order, `.calls: list[list[Message]]`, raises `AssertionError("script exhausted")` when empty. `complete_json` validates a str response against the schema, or returns the BaseModel after `isinstance`-checking it.
  - `ScriptedHosted(responses: list[str])`: `is_test_double = True`, `.calls`.

- [ ] **Step 1: Write failing tests**, using `httpx.MockTransport`:

```python
class Out(BaseModel):
    x: int

def test_llamacpp_sends_schema_and_thinking_off():
    seen = {}
    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"x": 3}'}}]})
    c = LlamaCppClient(transport=httpx.MockTransport(handler))
    assert c.complete_json([Message(role="user", content="hi")], Out) == Out(x=3)
    assert seen["response_format"]["type"] == "json_schema"
    assert seen["chat_template_kwargs"] == {"enable_thinking": False}
    assert seen["temperature"] == 0.2

def test_llamacpp_retries_once_then_raises():
    n = {"calls": 0}
    def handler(req):
        n["calls"] += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})
    with pytest.raises(LocalModelError):
        LlamaCppClient(transport=httpx.MockTransport(handler)).complete_json([Message(role="user", content="q")], Out)
    assert n["calls"] == 2

def test_scripted_doubles():
    loc = ScriptedLocal([Out(x=1), '{"x": 2}'])
    assert loc.complete_json([], Out).x == 1 and loc.complete_json([], Out).x == 2
    with pytest.raises(AssertionError):
        loc.complete_text([])
    assert ScriptedHosted(["a"]).is_test_double is True
```

- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_llm.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: local/hosted model interfaces with llama.cpp client and test doubles`.

---

### Task 6: Frames, relation extraction, deterministic mapping

**Files:**
- Create: `src/semproxy/frame.py`, `src/semproxy/relations.py`
- Test: `tests/test_frame.py`, `tests/test_relations.py`

**Interfaces:**
- Consumes: Tasks 1, 3 (`normalize_term`), 5.
- Produces:
  - `Side = Literal["source","target"]`
  - `FrameRef(map_id: str, version: int, target_domain: str)`
  - `Frame(map: IsomorphismMap, provisional: tuple[Element | Process, ...] = ())` (frozen):
    - `.ref -> FrameRef`
    - `.lookup(term: str, side: Side) -> Element | Process | State | None` (confirmed + provisional, never deprecated/rejected, aliases included)
    - `.terms(side) -> set[str]` (normalized)
    - `.with_provisional(entry) -> Frame`
    - `.is_provisional(entry_id) -> bool`
  - `ActionKind = Literal["raise_limit","lower_limit","increase","decrease","add","remove"]`
  - `Relation(subject: str, predicate: str, object: str, kind: Literal["process","action","causal","state"], action: ActionKind | None = None)`. For `kind="action"`, `predicate == action`, `subject` is the actor (may be `"operator"`), and `object` is the element acted on.
  - `NumericClaim(element: str, ratio: str, value: float)`
  - `Extraction(relations: list[Relation], terms: list[str], numeric_claims: list[NumericClaim], mechanisms: list[str])`
  - `MappingResult(mapped: list[Relation], unmapped_terms: list[str])`
  - `normalize_term` (re-exported from `validation`)
  - `extract(text: str, side: Side, frame: Frame, model: LocalModel) -> Extraction`: one `complete_json` call. The prompt lists the frame's terms for that side so the model reuses them.
  - `map_relations(relations: list[Relation], frame: Frame, to: Side) -> MappingResult`: maps subject/object/process predicate through `lookup` on the opposite side. Action and causal predicates pass through unchanged. `"operator"` passes through. A relation with any unmapped term is dropped from `mapped`, and its terms go into `unmapped_terms` (deduplicated, in order).

- [ ] **Step 1: Write failing tests**

```python
def test_lookup_uses_aliases_and_skips_deprecated(sample_frame):
    assert sample_frame.lookup("Storage  Array", "source").target == "tank"
    dep = sample_frame.map.elements[0].model_copy(update={"status": "deprecated"})
    f = Frame(sample_frame.map.model_copy(update={"elements": [dep, *sample_frame.map.elements[1:]]}))
    assert f.lookup("storage array", "source") is None

def test_map_relations_round_trips_and_reports_unmapped(sample_frame):
    rels = [Relation(subject="event stream", predicate="fills", object="storage array", kind="process"),
            Relation(subject="operator", predicate="raise_limit", object="feed pipe", kind="action", action="raise_limit"),
            Relation(subject="checksum", predicate="protects", object="storage array", kind="causal")]
    fwd = map_relations(rels, sample_frame, to="target")
    assert fwd.unmapped_terms == ["checksum"] and len(fwd.mapped) == 2
    back = map_relations(fwd.mapped, sample_frame, to="source")
    assert back.mapped == rels[:2]

def test_extract_uses_schema_and_frame_terms(sample_frame):
    out = Extraction(relations=[], terms=["tank"], numeric_claims=[], mechanisms=["overflow"])
    m = ScriptedLocal([out])
    assert extract("The tank overflows", "target", sample_frame, m) == out
    assert "tank" in m.calls[0][-1].content or "tank" in m.calls[0][0].content
```

  The data-capture example's process p1 must have source predicate `"fills"` ↔ target `"fills"`, or adjust the test to the example's actual verb. Keep them consistent.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_frame.py tests/test_relations.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: frames, relation extraction, deterministic mapping`.

---

### Task 7: Curator (base-set generation and review comments)

**Files:**
- Create: `src/semproxy/curator.py`, `src/semproxy/prompts.py` (curator prompts only, for now)
- Test: `tests/test_curator.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 4, 5.
- Produces:
  - `CuratorDraft(domain_key_suggestion: str, source_domain: str, maps: list[IsomorphismMap], libraries: list[TargetLibrary], issues: dict[str, list[MapIssue]], notes: str)`; `issues` is keyed by target domain
  - `Curator(hosted: HostedModel, vocab: RoleVocabulary, libraries: dict[str, TargetLibrary])`:
    - `bootstrap(source_description: str, n_targets: int = 2) -> CuratorDraft`: asks the hosted model for JSON matching `CuratorDraft` minus `issues`. Parse the first fenced or bare JSON object. On a parse or validation error, retry once with the error appended, then raise `HostedModelError`. Then run `validate_map` on each map against its library (draft libraries take precedence for new domains) and fill `issues`. Every entry from the curator is forced to `status="provisional"`, `provenance.proposed_by="curator"`.
    - `comment(proposal: Proposal, frame: Frame) -> str`
  - `apply_draft(draft: CuratorDraft, domain_key: str, accepted_targets: list[str], store: MapStore) -> list[IsomorphismMap]`: rejects targets with non-empty issues (`ValueError`). Sets every entry to confirmed, `confirmed_by="user"`, `confirmed_at=today`. Saves the draft libraries, then the maps.

- [ ] **Step 1: Write failing tests**

```python
def test_bootstrap_forces_provisional_and_validates(vocab, libs, sample_map):
    payload = {"domain_key_suggestion": "data-capture", "source_domain": "data capture",
               "maps": [sample_map.model_dump(mode="json")], "libraries": [], "notes": ""}
    c = Curator(ScriptedHosted(["```json\n" + json.dumps(payload) + "\n```"]), vocab, libs)
    d = c.bootstrap("Our capture rig writes events to disks that fill up.")
    assert all(e.status == "provisional" for e in d.maps[0].elements)
    assert d.issues == {"hydraulics": []}

def test_bootstrap_retries_once_then_raises(vocab, libs):
    with pytest.raises(HostedModelError):
        Curator(ScriptedHosted(["nope", "still nope"]), vocab, libs).bootstrap("x")

def test_apply_draft_refuses_maps_with_issues(tmp_path, vocab, libs, sample_map):
    bad = sample_map.model_copy(deep=True); bad.elements[0].role = "pressure"
    d = CuratorDraft(domain_key_suggestion="data-capture", source_domain="d", maps=[bad], libraries=[],
                     issues={"hydraulics": [MapIssue(code="unknown_role", entry_id="e1", message="")]}, notes="")
    with pytest.raises(ValueError):
        apply_draft(d, "data-capture", ["hydraulics"], MapStore(tmp_path))
```

- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_curator.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: curator bootstrap and draft application`.

---

### Task 8: Constraint injector

**Files:**
- Create: `src/semproxy/constraints.py`
- Test: `tests/test_constraints.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 5, 6.
- Produces:
  - `Measurement(name: str, value: float, unit: str)`; `Telemetry(measurements: list[Measurement] = [])`
  - `load_telemetry(path: Path) -> Telemetry` (JSON)
  - `extract_telemetry(text: str, model: LocalModel) -> Telemetry`
  - `UnitMismatchError(ValueError)`
  - `ConstraintInjector.inject(telemetry: Telemetry, frame: Frame) -> list[Constraint]`: for every element `QuantityBinding` whose numerator and denominator are both measured, emit `Constraint(id=f"{element.id}.{ratio}", ratio=ratio, of=element.id, value=num/den, source_basis=f"telemetry:{numerator}/{denominator}")`. Units must match exactly after casefolding, otherwise `UnitMismatchError`. A zero denominator is skipped and logged.
  - `constraint_env(constraints: list[Constraint]) -> dict[str, float]`, keyed `f"{of}.{ratio}"`
  - `render_laws(constraints: list[Constraint], frame: Frame, library: TargetLibrary) -> str`: target-domain text with the library's law texts plus one line per constraint, using **only** target names and ratios rounded to 2 decimals. Raw measurement values never appear.

- [ ] **Step 1: Write failing tests**

```python
def test_inject_ratio_and_render_hides_raw(sample_frame, libs):
    t = Telemetry(measurements=[Measurement(name="disk_used", value=46.0, unit="TB"),
                                Measurement(name="disk_total", value=50.0, unit="tb")])
    cs = ConstraintInjector().inject(t, sample_frame)
    assert cs == [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.92, source_basis="telemetry:disk_used/disk_total")]
    text = render_laws(cs, sample_frame, libs["hydraulics"])
    assert "0.92" in text and "tank" in text
    assert "46" not in text and "50" not in text and "disk" not in text and "TB" not in text

def test_unit_mismatch_raises(sample_frame):
    t = Telemetry(measurements=[Measurement(name="disk_used", value=46.0, unit="GB"),
                                Measurement(name="disk_total", value=50.0, unit="TB")])
    with pytest.raises(UnitMismatchError):
        ConstraintInjector().inject(t, sample_frame)

def test_no_telemetry_no_constraints(sample_frame):
    assert ConstraintInjector().inject(Telemetry(), sample_frame) == []
```

  The data-capture example's e1 needs `quantities=[{"ratio":"fill","numerator":"disk_used","denominator":"disk_total"}]`.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_constraints.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. Compare floats with `pytest.approx` in the test if rounding differs.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: constraint injector with dimensionless ratios`.

---

### Task 9: Teacher and frame selector

**Files:**
- Create: `src/semproxy/teacher.py`, `src/semproxy/selector.py`
- Test: `tests/test_teacher.py`, `tests/test_selector.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 4, 5, 6.
- Produces:
  - `TermProposal(role: str, target_term: str, source_term: str, rationale: str)` (the local model's JSON)
  - `Teacher(model: LocalModel, vocab: RoleVocabulary, libraries: dict[str, TargetLibrary])`:
    - `propose(term: str, side: Side, context: str, frame: Frame, session_id: str | None) -> Proposal | None`: asks for a `TermProposal`. Returns `None` if the role isn't in the vocabulary, isn't in the frame's target library `supported_roles`, or the proposed counterpart already exists in the frame (which would break injectivity). Otherwise returns a `Proposal` whose entry is an `Element` with id `f"prov-{n}"`, `status="provisional"` and `proposed_by="local"`.
    - `classify(terms: list[str], context: str) -> dict[str, str]`: role per term, dropping unknown roles
  - `UnknownDomainError(LookupError)`, `NoAdequateAnalogyError(RuntimeError)` with `.uncovered: list[str]`, `.best: float`
  - `FrameSelector(store: MapStore, libraries: dict[str, TargetLibrary], model: LocalModel, teacher: Teacher, min_coverage: float = 0.8)`:
    - `select(source_text: str, domain_key: str, exclude: set[str] = frozenset()) -> Frame`: raises `UnknownDomainError` if `not store.has_domain(domain_key)`. Extracts source terms once. For each target in `store.targets(domain_key) - exclude`, computes `coverage` and picks the highest (ties → alphabetical target). Raises `NoAdequateAnalogyError` if the best coverage < `min_coverage`.
  - `coverage(terms: list[str], frame: Frame, library: TargetLibrary, roles: dict[str, str]) -> float` = (terms found in frame + unknown terms whose classified role ∈ `library.supported_roles`) / len(terms). It returns 1.0 for an empty list.

- [ ] **Step 1: Write failing tests**

```python
def test_propose_rejects_unknown_role(sample_frame, vocab, libs):
    t = Teacher(ScriptedLocal([TermProposal(role="pressure", target_term="x", source_term="checksum", rationale="")]), vocab, libs)
    assert t.propose("checksum", "source", "ctx", sample_frame, None) is None

def test_propose_rejects_collision_and_accepts_valid(sample_frame, vocab, libs):
    t = Teacher(ScriptedLocal([
        TermProposal(role="resistance", target_term="tank", source_term="throttle", rationale=""),
        TermProposal(role="resistance", target_term="valve", source_term="throttle", rationale="limits flow")]), vocab, libs)
    assert t.propose("throttle", "source", "ctx", sample_frame, "s1") is None
    p = t.propose("throttle", "source", "ctx", sample_frame, "s1")
    assert p.entry.target == "valve" and p.entry.status == "provisional" and p.session_id == "s1"

def test_selector_requires_curated_domain(tmp_path, libs, vocab):
    sel = FrameSelector(MapStore(tmp_path), libs, ScriptedLocal([]), Teacher(ScriptedLocal([]), vocab, libs))
    with pytest.raises(UnknownDomainError):
        sel.select("text", "never-seen")

def test_selector_picks_best_and_raises_below_threshold(...):
    # store holds two maps for one domain; scripted extraction yields terms covered 4/5 by one and 2/5 by the other
    # → picks the first; with min_coverage=0.9 → NoAdequateAnalogyError(best=0.8)
```

  Write the last test fully: two saved maps built from the data-capture example (one copy with a different `target_domain="electrical"` and three elements removed), and a `ScriptedLocal` returning one `Extraction` plus one classify result.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_teacher.py tests/test_selector.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: teacher proposals and coverage-based frame selection`.

---

### Task 10: Encoder, reasoning prompt, decoder

**Files:**
- Create: `src/semproxy/encoder.py`, `src/semproxy/decoder.py`; Modify: `src/semproxy/prompts.py`
- Test: `tests/test_encoder.py`, `tests/test_decoder.py`

**Interfaces:**
- Consumes: Tasks 5, 6, 8, 9.
- Produces:
  - `LeakError(RuntimeError)` with `.leaked: list[str]`
  - `find_leaks(text: str, frame: Frame, extra: set[str] = frozenset()) -> list[str]`: whole-word, case-insensitive matches of any source term/alias plus `extra` (domain key, `source_domain`, measurement names, raw measurement values formatted as `str(v)` and `f"{v:g}"`). Skip any term that is also a target term of the same frame.
  - `EncodedTurn(source_text: str, source_extraction: Extraction, target_relations: list[Relation], target_text: str, constraints: list[Constraint], proposals: list[Proposal], unmapped: list[str], leak_retries: int)`
  - `Encoder(model: LocalModel, teacher: Teacher, max_leak_retries: int = 2)`:
    - `encode(user_text: str, frame: Frame, constraints: list[Constraint], library: TargetLibrary, extra_secret_terms: set[str], session_id: str) -> tuple[EncodedTurn, Frame]`. Flow: extract (source) → for each unmapped term call `teacher.propose` and add accepted entries via `frame.with_provisional` → `map_relations(to="target")` → `complete_text` realization with mapped relations + `render_laws` → `find_leaks`. On a leak, regenerate with the leaked terms named as forbidden. After `max_leak_retries` failed regenerations raise `LeakError`. Terms still unmapped are listed in `unmapped` and left out of the target text.
  - `build_reasoning_messages(encoded: EncodedTurn, library: TargetLibrary, history: list[Message]) -> list[Message]` in `prompts.py`. The system message (first turn only) states that this is a self-contained `{library.domain}` problem: reason only from the stated laws and standard `{library.domain}` knowledge, name every mechanism relied on, and give recommended actions explicitly (spec P4). It never mentions analogy sources.
  - `DecodedTurn(hosted_text: str, target_extraction: Extraction, source_relations: list[Relation], unmapped: list[str], source_text: str, proposals: list[Proposal])`
  - `Decoder(model: LocalModel, teacher: Teacher)`:
    - `decode(hosted_text: str, frame: Frame, session_id: str) -> tuple[DecodedTurn, Frame]`: extract (target) → teacher proposals for unmapped target terms → `map_relations(to="source")` → `complete_text` writes source prose from the mapped relations only. An empty `hosted_text` produces an empty extraction without calling the model.

- [ ] **Step 1: Write failing tests**

```python
def test_find_leaks_word_boundaries(sample_frame):
    assert find_leaks("The tank fills from the feed pipe", sample_frame) == []
    assert find_leaks("The Storage Array overflows", sample_frame) == ["storage array"]
    assert find_leaks("value 46 here", sample_frame, {"46"}) == ["46"]

def test_encode_retries_then_raises_on_leak(sample_frame, libs, vocab):
    ext = Extraction(relations=[Relation(subject="event stream", predicate="fills", object="storage array", kind="process")],
                     terms=["event stream", "storage array"], numeric_claims=[], mechanisms=[])
    m = ScriptedLocal([ext, "storage array is full", "the storage array!", "still storage array"])
    enc = Encoder(m, Teacher(ScriptedLocal([]), vocab, libs))
    with pytest.raises(LeakError):
        enc.encode("Events fill the storage array", sample_frame, [], libs["hydraulics"], set(), "s1")
    assert len(m.calls) == 4

def test_encode_happy_path_adds_provisional(sample_frame, libs, vocab): ...
    # unmapped "throttle" → teacher proposes valve → frame returned has it provisional → target_text contains no source terms

def test_reasoning_prompt_hides_source(sample_frame, libs):
    msgs = build_reasoning_messages(EncodedTurn(...target_text="The tank fills."...), libs["hydraulics"], [])
    assert msgs[0].role == "system" and "hydraulics" in msgs[0].content
    assert all("data" not in m.content.lower() and "analogy" not in m.content.lower() for m in msgs)

def test_decode_empty_answer_makes_no_calls(sample_frame, vocab, libs):
    m = ScriptedLocal([]); d, _ = Decoder(m, Teacher(m, vocab, libs)).decode("", sample_frame, "s1")
    assert d.source_relations == [] and m.calls == []
```

  Write out the two elided tests fully. Their values follow the data-capture example, and the "throttle" proposal comes from the Task 9 test.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_encoder.py tests/test_decoder.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: encoder with leak guard, reasoning prompt, decoder`.

---

### Task 11: Verifier checks 1–5 and 7, report

**Files:**
- Create: `src/semproxy/verifier/__init__.py`, `verifier/report.py`, `verifier/checks.py`, `verifier/verifier.py`
- Test: `tests/test_checks.py`, `tests/test_verifier.py`

**Interfaces:**
- Consumes: Tasks 2, 3, 6, 8, 10.
- Produces:
  - `CheckName = Literal["unmapped","mechanism","role_consistency","quantitative","round_trip","dual_analogy","judge"]`
  - `Flag(check: CheckName, severity: Literal["info","warn","error"], claim: str, reason: str)`
  - `CheckResult(name: CheckName, status: Literal["passed","flagged","skipped"], flags: list[Flag] = [], checked: int = 0, note: str = "")`
  - `VerificationReport(results: list[CheckResult])` with `.flags -> list[Flag]`, `.ok -> bool` (no flag with severity `error`), `.result(name) -> CheckResult | None`
  - `JudgeVerdict(verdict: Literal["makes_sense","does_not","unsure"], reason: str)`
  - Check functions (pure except where a model is passed in):
    - `check_unmapped(decoded: DecodedTurn, frame: Frame) -> CheckResult`: one `warn` flag per term still unmapped. One `info` flag per relation that touches a provisional entry. With nothing to report the status is `passed`; otherwise `flagged`.
    - `check_mechanisms(decoded, frame, library, constraints) -> CheckResult`: for each mechanism named in `decoded.target_extraction.mechanisms`, matched to a `library.mechanisms` name or alias by `normalize_term`:
      - `error` if the mechanism is in `frame.map.breakpoints`;
      - `error` if any `required_roles` has no confirmed or provisional frame element;
      - `warn` if a validity `Condition.expr` of a participating element evaluates False under `constraint_env`;
      - `UnknownQuantity` → no flag; the note says it was skipped.

      An unknown mechanism (not in the library) gets a `warn`. `checked` = the number of mechanisms.
    - `check_role_consistency(decoded, frame, constraints) -> CheckResult`. Active failures are the threshold elements that the answer's `state`/`causal` relations name, plus those whose governed element's state condition evaluates True. Each `action` relation is then checked:
      - `raise_limit`/`lower_limit` on element X: `error` unless X is an active threshold, or X `governs` the element that an active threshold governs.
      - `increase`/`decrease` on X: `warn` unless X is connected to an active threshold's governed element by at most one process edge.

      With no active failure, the result is `skipped`.
    - `check_quantitative(decoded, frame, constraints, tolerance: float = 0.05) -> CheckResult`. `skipped` if there are no constraints. Otherwise, per numeric claim with a matching constraint, `warn` if `abs(claim - constraint) > tolerance`. Then evaluate every element validity and state condition with constraints overlaid by the claims, and `warn` for any validity that turns False.
    - `check_round_trip(decoded, frame, model: LocalModel, threshold: float = 0.8) -> CheckResult`: `extract(decoded.source_text, "source")` → `map_relations(to="target")` → Jaccard against the mapped-back-then-forward relations of the hosted extraction. Below `threshold` → `warn`. If both are empty → `skipped`.
    - `run_judge(items: list[str], context: str, model: LocalModel) -> CheckResult`: one `JudgeVerdict` per item. `does_not` → `warn`, `unsure` → `info`. No items → `skipped` with no model call.
  - `Verifier(model: LocalModel)`:
    - `verify(encoded: EncodedTurn, decoded: DecodedTurn, frame: Frame, library: TargetLibrary, constraints: list[Constraint]) -> VerificationReport`: runs checks in spec §8 order. Judge items are each `judge_only` validity text of an element touched by the answer, plus the claim text of each `warn` from the mechanism and role checks.

- [ ] **Step 1: Write failing tests**, with every input built directly from data-capture fixtures:

```python
def test_rupture_fix_for_overflow_is_role_error(sample_frame):
    d = decoded_with(relations=[
        Relation(subject="tank", predicate="overflows", object="tank rim", kind="state"),
        Relation(subject="operator", predicate="raise_limit", object="pipe rating", kind="action", action="raise_limit")])
    r = check_role_consistency(d, sample_frame, [])
    assert r.status == "flagged" and r.flags[0].severity == "error"

def test_bigger_tank_for_overflow_passes(sample_frame):
    d = decoded_with(relations=[
        Relation(subject="tank", predicate="overflows", object="tank rim", kind="state"),
        Relation(subject="operator", predicate="raise_limit", object="tank rim", kind="action", action="raise_limit")])
    assert check_role_consistency(d, sample_frame, []).status == "passed"

def test_breakpoint_mechanism_is_error(sample_frame, libs):
    r = check_mechanisms(decoded_with(mechanisms=["Water Hammer"]), sample_frame, libs["hydraulics"], [])
    assert [f.severity for f in r.flags] == ["error"] and r.checked == 1

def test_quantitative_contradiction(sample_frame):
    c = [Constraint(id="e1.fill", ratio="fill", of="e1", value=0.92, source_basis="t")]
    r = check_quantitative(decoded_with(numeric_claims=[NumericClaim(element="tank", ratio="fill", value=0.5)]), sample_frame, c)
    assert r.status == "flagged"
    assert check_quantitative(decoded_with(), sample_frame, []).status == "skipped"

def test_judge_skipped_without_items():
    m = ScriptedLocal([]); assert run_judge([], "", m).status == "skipped" and m.calls == []

def test_verify_empty_answer_flags_not_crash(sample_frame, libs):
    ...  # decoded from "" → report has results for all 6 non-dual checks, none raises
```

  `decoded_with(...)` is a helper in `tests/verifier_helpers.py` that builds a `DecodedTurn` with target-side relations and the matching `source_relations` computed through `map_relations`. Element names in the tests must match the example map: "tank rim" is e4, and "pipe rating" is e5, governing e2.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_checks.py tests/test_verifier.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: logic verifier checks and report`.

---

### Task 12: Session state, persistence, switch policy

**Files:**
- Create: `src/semproxy/session.py`
- Test: `tests/test_session.py`

**Interfaces:**
- Consumes: Tasks 4, 5, 6, 11.
- Produces:
  - `TurnRecord(index: int, user_text: str, target_text: str, hosted_text: str, source_answer: str, report: VerificationReport, frame_ref: FrameRef, proposal_count: int, at: datetime)`
  - `SessionState(session_id: str, domain_key: str, frame_history: list[FrameRef], provisional: list[Proposal], hosted_history: list[Message], turns: list[TurnRecord], created_at: datetime)` with `.current_frame_ref -> FrameRef` (the last entry of `frame_history`)
  - `SessionStore(root: Path)`:
    - `create(domain_key: str, frame: Frame) -> SessionState` (session id from `uuid4().hex`)
    - `load(session_id: str) -> SessionState`: the id is validated as 32 hex characters, else `InvalidKeyError`
    - `save(state: SessionState) -> None`: atomic `tmp` + `os.replace` to `root/sessions/<id>.json`
    - `frame_for(state: SessionState, store: MapStore) -> Frame`: the map from `current_frame_ref` plus the session's provisional entries for that target
  - `SwitchPolicy(window: int = 3, max_flag_ratio: float = 0.2)`: `should_switch(state: SessionState) -> bool` = over the last `window` turns, (mechanism `error`+`warn` flags) / (sum of mechanism `checked`) > `max_flag_ratio`, where a zero denominator counts as False
  - `apply_switch(state: SessionState, new_frame: Frame, restated_target_text: str, system_message: Message) -> SessionState`: appends `new_frame.ref` and replaces `hosted_history` with `[system_message, Message(role="user", content=restated_target_text)]`
  - `SessionStore.convergence(domain_key: str, last_n: int = 20) -> float | None`: the share of the domain's most recent `last_n` turns, across sessions, whose `TurnRecord.proposal_count > 0`. Returns `None` when there are no turns (spec §10, step 5). The CLI `review` command prints it.

- [ ] **Step 1: Write failing tests**

```python
def test_frame_persists_across_turns(tmp_path, sample_map):
    ms = MapStore(tmp_path); m = ms.save_map(sample_map); ss = SessionStore(tmp_path)
    st = ss.create("data-capture", Frame(m)); ss.save(st)
    again = ss.load(st.session_id)
    assert ss.frame_for(again, ms).ref == FrameRef(map_id=m.map_id, version=1, target_domain="hydraulics")

def test_frame_ref_stays_pinned_after_new_map_version(tmp_path, sample_map):
    ms = MapStore(tmp_path); ms.save_map(sample_map); ss = SessionStore(tmp_path)
    st = ss.create("data-capture", Frame(ms.latest("data-capture", "hydraulics")))
    ms.save_map(sample_map)  # v2 confirmed mid-session
    assert ss.frame_for(st, ms).ref.version == 1

def test_switch_policy_and_apply_switch(...):
    # three turns: mechanism checked=5 each, flags 2,1,1 → 4/15 > 0.2 → True; flags 1,0,1 → False
    # apply_switch → frame_history length 2, hosted_history == [system, restated]

def test_convergence_share(tmp_path):
    # two sessions in one domain, turns with proposal_count [1, 0, 0, 2] → 0.5; no turns → None

def test_load_rejects_path_tricks(tmp_path):
    with pytest.raises(InvalidKeyError):
        SessionStore(tmp_path).load("../../etc/passwd")
```

  Write the switch test fully, with reports built from `CheckResult(name="mechanism", ...)`.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_session.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: session state, persistence, and switch policy`.

---

### Task 13: Proxy orchestrator, frame switching, opt-in two-analogy check

**Files:**
- Create: `src/semproxy/proxy.py`; Modify: `src/semproxy/verifier/checks.py` (add `check_dual_agreement`), `src/semproxy/prompts.py` (restatement prompt)
- Test: `tests/test_proxy.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `check_dual_agreement(primary: list[Relation], secondary: list[Relation], threshold: float = 0.7) -> CheckResult`: Jaccard over `kind="action"` source relations. Below threshold → `warn`. Both empty → `skipped`.
  - `TurnResult(source_answer: str, report: VerificationReport, switch_proposed: bool, proposals: list[Proposal], session_id: str)`
  - `SemanticProxy(store: MapStore, queue: ProposalQueue, sessions: SessionStore, libraries: dict[str, TargetLibrary], vocab: RoleVocabulary, local: LocalModel, hosted_factory: Callable[[], HostedModel], switch_policy: SwitchPolicy = SwitchPolicy())`. `hosted_factory` gives a fresh hosted session per frame and per dual check.
    - `start(domain_key: str, first_message: str) -> SessionState`: `FrameSelector.select` (propagates `UnknownDomainError` / `NoAdequateAnalogyError`) → `sessions.create` → save.
    - `turn(session_id: str, user_text: str, telemetry: Telemetry | None = None, dual: bool = False) -> TurnResult`. Flow:
      1. load the session and its frame (pinned ref + provisional);
      2. inject constraints;
      3. encode, with `extra_secret_terms` = {domain_key, source_domain, measurement names and values};
      4. build the reasoning messages and append them to `hosted_history`, then call `chat`;
      5. decode;
      6. verify;
      7. if `dual`, select an alternate frame with `exclude={current target}`, run steps 3–6 with a fresh hosted session, and append `check_dual_agreement`. If no alternate exists, the check is `skipped` with a note.

      Then add new proposals to the queue and the session's provisional list (non-blocking), record the turn, save, and set `switch_proposed = policy.should_switch(state)`.
    - `switch(session_id: str, target_domain: str | None = None) -> SessionState`: chooses the target (given, or `select` excluding the current one). The local model restates the problem so far in source terms from the session's turns. That restatement is encoded in the new frame and passed to `apply_switch` (fresh hosted history), then saved.

  The proxy holds one `hosted` instance per session id in memory, created from the factory and replaced on switch. When a session is resumed in a new process, a fresh instance is created and `hosted_history` is resent. This is fine because the proxy owns history (spec §17).

- [ ] **Step 1: Write failing tests**, with `ScriptedLocal` and `ScriptedHosted` driving a full turn on the data-capture fixture:

```python
def test_turn_end_to_end_and_hosted_never_sees_source(proxy_env):
    p, hosted_log = proxy_env
    st = p.start("data-capture", "The event stream fills the storage array")
    r = p.turn(st.session_id, "The event stream fills the storage array faster than the writer drains it",
               telemetry=Telemetry(measurements=[Measurement(name="disk_used", value=46, unit="TB"),
                                                 Measurement(name="disk_total", value=50, unit="TB")]))
    sent = "\n".join(m.content for call in hosted_log.calls for m in call)
    for banned in ["storage array", "event stream", "writer", "data-capture", "46", "disk_used"]:
        assert banned not in sent.lower()
    assert "0.92" in sent and r.report.result("quantitative").status in {"passed", "flagged"}

def test_second_turn_reuses_frame_and_history(proxy_env): ...
    # turn 2 hosted call contains turn-1 assistant message; session.frame_history length 1

def test_unknown_domain_requires_curator(proxy_env):
    p, _ = proxy_env
    with pytest.raises(UnknownDomainError):
        p.start("never-seen", "x")

def test_switch_uses_fresh_hosted_session(proxy_env): ...
    # after switch("…", "electrical"), the next hosted call's messages start with the new system message and contain no hydraulics terms

def test_dual_check_appends_result(proxy_env): ...
```

  `proxy_env` (in `tests/conftest.py`) saves the data-capture map plus an electrical-target variant, and wires `ScriptedLocal`/`ScriptedHosted` scripts in call order. Write out every elided test with explicit scripts and assertions.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_proxy.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full suite with `uv run python3 -m pytest -v`. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: semantic proxy orchestration, frame switching, dual-analogy check`.

---

### Task 14: CLI (curate, review, chat)

**Files:**
- Create: `src/semproxy/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: Tasks 4, 7, 13.
- Produces: `main(argv: list[str] | None = None) -> int` with these subcommands:
  - `curate --domain KEY --describe FILE [--targets N]`: runs `Curator.bootstrap`, prints each draft map as a table (source → target, role) with its issues, and asks per target whether to accept it (y/n via `input`). Accepted targets go through `apply_draft`.
  - `review --domain KEY`: for each pending proposal, prints the entry plus `Curator.comment`, then asks [c]onfirm / [r]eject / [s]kip.
  - `chat --domain KEY [--constraints FILE] [--dual] [--session ID]`: a REPL. It prints the source answer, then the report (one line per flag: `[severity] check: claim — reason`), then "switch suggested" when proposed. The `:switch [TARGET]` command switches. If the domain isn't curated it prints `Domain '<key>' has no confirmed map. Run: semproxy curate --domain <key> --describe <file>` and exits 2.

  Common options:
  - `--data-dir` (default `.semproxy`)
  - `--local-url` (default `http://127.0.0.1:8080`)
  - `--hosted` accepting only `mock:PATH` (a JSON list of scripted replies) until a provider adapter exists. Anything else → exit 2 with `No hosted provider adapter configured yet`.

- [ ] **Step 1: Write failing tests** with `monkeypatch` for `input` and `capsys`:

```python
def test_chat_unknown_domain_exits_2(tmp_path, capsys):
    rc = main(["chat", "--domain", "never-seen", "--data-dir", str(tmp_path), "--hosted", "mock:x.json"])
    assert rc == 2 and "semproxy curate --domain never-seen" in capsys.readouterr().out

def test_hosted_flag_rejects_real_provider(tmp_path, capsys):
    assert main(["chat", "--domain", "x", "--data-dir", str(tmp_path), "--hosted", "anthropic"]) == 2

def test_review_confirms_pending(tmp_path, monkeypatch, sample_map): ...
    # queue one proposal, input "c" → new map version 2 exists
```

  The CLI builds its local model from `--local-url`. Tests patch `semproxy.cli.build_local` to return a `ScriptedLocal`.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_cli.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit (with approval): `feat: semproxy CLI for curate, review and chat`.

---

### Task 15: Fidelity reference set

**Files:**
- Create: `tests/fidelity/cases/*.json` (≥ 6), `tests/fidelity/maps/*.json` (as needed), `tests/fidelity/test_fidelity.py`, `docs/fidelity.md` (how to add a case, how to run live)
- Test: `tests/fidelity/test_fidelity.py`

**Interfaces:**
- Consumes: `SemanticProxy`, the scripted doubles.
- Produces: the case format `{"name", "domain_key", "map_files": [...], "telemetry": {...} | null, "user_text", "local_script": [...], "hosted_script": [...], "expect": {"source_relations_include": [Relation...], "flags_include": [CheckName...], "flags_exclude": [CheckName...], "hosted_must_not_contain": [str...]}}`

Required cases, which must span at least four unrelated source topics:
1. **Overflow vs. rupture** (data capture → hydraulics): the hosted answer recommends raising the pipe rating → expects `role_consistency`.
2. **Single point of failure** (architecture → structural): the answer recommends adding a redundant load path → expects no `error` flags, and the source relation `add` on `redundancy`.
3. **Breakpoint** (data capture → hydraulics): the answer invokes water hammer → expects `mechanism`.
4. **Quantitative contradiction**: the answer claims a fill of 0.5 against an injected 0.92 → expects `quantitative`.
5. **Unknown term**: the user mentions a term outside the map → expects a provisional proposal and an `unmapped` info flag, and the turn still completes.
6. **Non-technical topic** (team work backlog → reservoir/stock-and-flow), with a clean pass.

Every case also asserts `hosted_must_not_contain` (its source terms).

A live variant, `@pytest.mark.live`, runs the same cases' `user_text` against a real llama-server. It only checks that no case raises and that leak checks hold, because live wording varies. It is skipped unless the env var `SEMPROXY_LIVE` equals `"1"` and `/health` on `--local-url` answers.

- [ ] **Step 1:** Write the cases and `test_fidelity.py` (parametrized over `cases/*.json`).
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/fidelity -v`. Expected: the offline cases pass and the live ones are skipped. Fix product bugs if any case fails, never the expectations, unless the expectation contradicts the spec.
- [ ] **Step 3:** Commit (with approval): `test: fidelity reference set`.

---

### Task 16: Docs and the full-suite gate

**Files:**
- Create: `README.md` (what it is, install with uv, starting llama-server, the curate → chat flow, limits from spec §14, and a statement that a real hosted provider is gated on Task 17)

- [ ] **Step 1:** Write the README, then use the `humanizer` skill on it.
- [ ] **Step 2:** Run `uv run python3 -m pytest -v`. Expected: all pass, live tests skipped.
- [ ] **Step 3:** Commit (with approval): `docs: README`.

---

### Task 17 (LAST): Harm screen and release gate

Built last, by user decision (spec §16). Every test fixture uses only `CATEGORY_A`, `CATEGORY_B`, and the literal strings `PLACEHOLDER_DISALLOWED_REQUEST` / `PLACEHOLDER_ALLOWED_REQUEST`. The screen's verdicts in tests come from `ScriptedLocal`; nothing real is classified.

**Files:**
- Create: `src/semproxy/screen.py`, `config/screen_categories.json` (category ids and one-line descriptions, written in the final step with the user)
- Modify: `src/semproxy/proxy.py`, `src/semproxy/cli.py`
- Test: `tests/test_screen.py`

**Interfaces:**
- Produces:
  - `ScreenVerdict(allowed: bool, category: str | None)`
  - `HarmScreen(model: LocalModel, categories: list[str], log_path: Path)` with `.check(text: str, session_id: str | None) -> ScreenVerdict`. A refusal appends `{"at", "session_id", "category"}` to `log_path` (JSONL), never the text. A model error → refusal with `category="screen_error"` (fail closed).
  - `RefusedError(RuntimeError)` with `.category`
  - `ReleaseGateError(RuntimeError)`
  - `SemanticProxy.__init__` gains `screen: HarmScreen | None = None`. It raises `ReleaseGateError` if `screen is None` and the factory's hosted instance has `is_test_double` False. `start` and `turn` call `screen.check` before any extraction and raise `RefusedError` on refusal. The CLI prints `Request refused (category: X).` and continues the REPL.

- [ ] **Step 1: Write failing tests**

```python
def test_refusal_logged_without_text(tmp_path):
    s = HarmScreen(ScriptedLocal([ScreenVerdict(allowed=False, category="CATEGORY_A")]), ["CATEGORY_A"], tmp_path / "r.jsonl")
    assert s.check("PLACEHOLDER_DISALLOWED_REQUEST", "s1").allowed is False
    line = (tmp_path / "r.jsonl").read_text()
    assert "CATEGORY_A" in line and "PLACEHOLDER" not in line

def test_screen_fails_closed(tmp_path):
    class Boom:
        def complete_json(self, *a): raise LocalModelError("x")
    assert HarmScreen(Boom(), ["CATEGORY_A"], tmp_path / "r.jsonl").check("PLACEHOLDER_ALLOWED_REQUEST", None).category == "screen_error"

def test_release_gate(proxy_env_factory):
    class Real:
        is_test_double = False
        def chat(self, m): return ""
    with pytest.raises(ReleaseGateError):
        proxy_env_factory(hosted_factory=lambda: Real(), screen=None)

def test_turn_refused_before_any_extraction(proxy_env_factory): ...
    # screen scripted to refuse → RefusedError, local extraction script untouched, hosted never called
```

- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_screen.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. Write `config/screen_categories.json` with the user in the session.
- [ ] **Step 4:** Run `uv run python3 -m pytest -v`. Expected: all pass.
- [ ] **Step 5:** Commit (with approval): `feat: harm screen and release gate`.
