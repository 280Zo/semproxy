# Semantic Proxy Layer: Abstraction Environment — Design

Status: draft for review
Date: 2026-11-23
Project folder: `Semantic Abstraction Engine`

---

## 1. Intent

A layer between the user and a hosted reasoning model. It restates a problem from
any complex **source domain** as an equivalent problem in an unrelated
**target domain** whose underlying dynamics match. The hosted model reasons inside
the target domain, using its full knowledge of how that domain works, and the layer
maps the conclusions back to the source domain and verifies that they still hold.

The tool is **domain-general**. It must work for any complex topic, including topics
the user knows little about. Examples in this document (system architecture,
data capture around a physics experiment) are illustrations, not the scope.

### Why

The main reason is **bias isolation**. Hosted models have strong opinions
about well-known topics. Moving the problem into an unrelated domain with identical
dynamics removes those opinions and leaves the model's general reasoning ability
(its "puzzle brain") to work on the structure of the problem.

## 2. Scope

The project has two parts:

| Part | Status |
|------|--------|
| **Abstraction**: build the isomorphic environment, translate in and out, verify | **In scope (this document)** |
| **Correlation**: revealing or partially revealing the source domain to the hosted model, or splitting problems across disclosure levels | **Out of scope until later. Do not design for it.** |

## 3. Use cases

Recorded on 2026-11-23 from the design conversation.

| Reason | Does an analogy help? | Verdict |
|--------|-----------------------|---------|
| **Avoiding bias / blind review.** The model has strong priors about the real topic (a famous company, a popular framework, a well-known debate) | Yes. Removing the label removes the priors | **Primary use case** |
| **Breaking out of stale answers.** In familiar fields the model reaches for the textbook answer | Yes, if the structure is preserved | Strong use case |
| **Testing reasoning.** Same structure in disguise tests understanding vs. recall | Yes. A known evaluation technique | Strong use case |
| **Confidentiality** (unreleased product, deal terms, client data) | Weakly. The shape of a problem can identify it, and the original can be reconstructed | Not a goal. Use pseudonymization or local-only models. An analogy is at most an extra layer |
| **Evading a provider's usage policies** | This is the main misuse of this kind of system, and it violates provider terms | **Anti-goal. Not supported** |

## 4. Goals, non-goals, anti-goals

**Goals**
- Semantic fidelity: a conclusion that is valid in the target domain is valid in the
  source domain once mapped back, or it is flagged.
- State consistency: the analogy chosen on turn 1 holds for the whole session, and
  any change is explicit and versioned.
- Dynamic mapping: maps are generated per context, not hand-written dictionaries.
- Works with a local model on a 16 GB VRAM GPU.
- A map vocabulary that grows and converges, so new user confirmations become rare.

**Non-goals**
- Correlation and reveal (see Scope).
- Confidentiality guarantees.
- Replacing domain expertise: the verifier checks that structure carries across,
  not that the source-domain model of the problem is correct.

**Anti-goals** (failure even if it technically works)
- Confident answers that came from a broken mapping and were not flagged.
- Silent analogy switches between turns.
- Use as a policy-evasion tool.

## 5. Core principles

### P1. Isomorphic logic: map the math, not the words
The mapping preserves the **governing relationships** (the equations and dynamics)
between elements, not their names. Each element is mapped by the role it plays in
the dynamics. Each verb is mapped by the process it represents. Each system state is
mapped by its place in the state machine. If two systems obey the same relationships,
reasoning in one transfers to the other.

Illustration from the conversation:
- Source: a process produces data faster than it can be stored, so storage fills and
  data is corrupted.
- Analogy: a tank is fed faster than it drains, so it overflows.

The hosted model doesn't need to know anything about the source. It applies rigorous
fluid reasoning to the tank, and that reasoning carries back.

### P2. Typed dynamics: bond graphs and stock-and-flow
Every map element has a **dynamic role**. Roles come from two established frameworks:

- **Bond graphs** (Paynter, early 1960s) for energy-based physical systems. They
  describe mechanical, electrical, hydraulic and thermal systems in one language,
  where analogies rest on shared physical concepts, not just equations that happen
  to look alike ([Broenink, *Concise Intro to Bond Graphs*](https://web.mat.upc.edu/carles.batlle/MOSS/broenink.pdf);
  [Cudmore et al., BondGraphTools](https://arxiv.org/pdf/1906.10799)). Core roles:
  **effort** (voltage, pressure, force), **flow** (current, volume flow, velocity),
  **storage / capacitance** (capacitor, tank, spring), **inertia** (inductor, mass),
  **resistance** (resistor, valve, damper), **sources**, and **junctions**. Power is
  effort × flow.
- **Stock-and-flow** (system dynamics) for domains without energy conservation, such
  as economics, organizations, software and biology. Core roles: **stock**,
  **inflow / outflow**, **rate**, **delay**, **feedback loop** (reinforcing or
  balancing), **threshold**.

Both frameworks share these cross-cutting roles: **failure threshold**, **state**,
**transition**.

Why types matter. In the conversation's first draft, data filling up drives was
mapped to "pressure exceeds a pipe's rating, so it ruptures". That is an
effort-limit failure. The real dynamic is a storage-limit failure (overflow). The
fixes differ: a stronger pipe vs. a bigger tank or a faster drain. With an untyped
mapping, the hosted model would correctly recommend a stronger pipe, and that advice
would mean nothing in the source domain. Types let the verifier catch this.

The role vocabulary can be extended, through the same confirmation process as terms
(see P7).

### P3. Constraint grounding
A hosted model reasons deeply about an abstraction only when that world has stated
laws and limits. The **constraint injector** supplies them from real telemetry
(latency, limits, capacities, rates). Constraints are injected as
**dimensionless ratios** where possible (utilization = load ÷ capacity, headroom,
the ratio of response times). Ratios carry over between domains exactly, and they
hide telltale raw numbers (for example "40 Gbps") that would undo bias isolation.

### P4. Bias isolation by separate sessions
- The **reasoning session** (hosted) only ever sees the target domain.
- The **curator session** (hosted, separate) sees both domains and builds and maintains
  the map with the user.
- The local model sees both domains and runs the proxy.

The reasoning session is told it's working on a self-contained problem with stated
laws, and that it must reason only from those laws plus standard knowledge of the
target domain. It's never told what the source is. *(Builder's call; see §12.)*

### P5. Verify, don't trust
Deterministic checks run first. Model judgment runs last and only on what the code
checks can't settle. A conclusion that can't be mapped back is flagged, never
silently rewritten.

### P6. Session consistency
The active map (the **frame**) is locked for the session. It only grows: terms are
added, never silently changed. Any switch of the target domain creates a new frame
version with an explicit handover that is recorded in the session history.

### P7. A growing shared language
The map vocabulary starts from a curated base set and grows through confirmed
additions. Over time it converges, so confirmations become rare.

### P8. Fail loudly at the edges
Every mapping records its **validity range**, the conditions under which source and
target behave the same (for example "laminar flow only" or "below yield"). If a
source mechanism has no counterpart in the chosen target, the system tries another
target domain or flags that mechanism. It never stretches the analogy.

## 6. Architecture

```
            ┌──────────────────── curator session (hosted, sees both) ────────────────────┐
            │  generates base set · reviews local proposals · user confirms/rejects       │
            └──────────────▲──────────────────────────────────────────┬──────────────────┘
                           │ proposals                                │ confirmed entries
                           │                                          ▼
 user ──► [Local proxy] ──────────────────────────────────────► Map store (versioned)
            │  1. Frame selector   : picks target domain, builds the session frame
            │  2. Encoder          : extract typed relations → map by code → write target text
            │  3. Constraint inj.  : telemetry → dimensionless ratios → target "laws"
            ▼
     reasoning session (hosted, sees target only)
            │
            ▼
       [Local proxy]
            │  4. Decoder          : extract typed relations from answer → map back by code
            │  5. Logic verifier   : mechanism, quantitative, validity, unmapped, round-trip
            │  6. Teacher          : unknown term → typed proposal → curator queue
            ▼
 user ◄── source-domain answer + verification report (flags shown, never hidden)
```

### Components

| # | Component | Runs on | Job |
|---|-----------|---------|-----|
| 0 | **Curator** | Hosted, separate session | Generates the base set: role vocabulary, target-domain law libraries, seed mappings for a source domain. Reviews local proposals with the user |
| 1 | **Frame selector** | Local | Classifies the source problem's elements into roles. Picks the target domain whose law library covers the most of them. Builds and locks the session frame |
| 2 | **Encoder** | Local + code | Extracts typed relations (subject, relation, object) from the user's message. Code maps them through the frame. The local model writes the target-domain prose from the mapped relations |
| 3 | **Constraint injector** | Code | Converts source telemetry into dimensionless ratios and writes them into the target's stated laws |
| 4 | **Decoder** | Local + code | Extracts typed relations from the hosted answer and maps them back by code |
| 5 | **Logic verifier** | Code, then local judge | See §8 |
| 6 | **Teacher** | Local | For a term or mechanism outside the frame, proposes a typed mapping with its reasoning. Queues it for the curator. Marks it *provisional* in this session |

## 7. The isomorphism map (JSON)

The map covers nouns, **verbs (processes)**, and **system states and transitions**,
each typed by its dynamic role.

### Schema outline

```jsonc
{
  "map_id": "string",
  "version": 3,
  "source_domain": "string",
  "target_domain": "string",
  "role_vocabulary_version": "string",
  "elements": [            // nouns
    { "id": "e1", "source": "storage array", "target": "tank",
      "role": "storage", "framework": "bond_graph|stock_flow",
      "validity": ["level < capacity", "no partial writes"],
      "status": "confirmed|provisional|rejected|deprecated",
      "provenance": { "proposed_by": "curator|local", "confirmed_by": "user",
                      "confirmed_at": "2026-11-23", "rationale": "string" } }
  ],
  "processes": [           // verbs
    { "id": "p1", "source": "writes", "target": "drains into",
      "role": "outflow", "from": "e2", "to": "e1", "status": "...", "provenance": {} }
  ],
  "states": [
    { "id": "s1", "source": "storage saturated", "target": "tank full",
      "condition": "ratio(e1.level, e1.capacity) >= 1.0" }
  ],
  "transitions": [
    { "from": "s0", "to": "s1", "trigger": "inflow_rate > outflow_rate for t > headroom/Δrate" }
  ],
  "constraints": [         // filled by the constraint injector
    { "id": "c1", "ratio": "utilization", "of": "e1", "value": 0.92,
      "source_basis": "telemetry:disk_used/disk_total" }
  ],
  "breakpoints": [         // mechanisms with no counterpart in this target
    { "target_mechanism": "water hammer", "reason": "data has no momentum" }
  ]
}
```

### Sample configuration: System Architecture → Structural Engineering

This was the original requested sample. It is still useful for testing the structure.

| Source | Target | Role | Validity range |
|--------|--------|------|----------------|
| request load | applied load | effort | static or slowly varying load |
| service capacity | load rating | failure threshold | — |
| utilization | stress ÷ yield strength | dimensionless ratio | below 1.0 = elastic |
| dependency | load path (*bears on*) | junction / process | — |
| single point of failure | load-bearing member with no redundant path | element | — |
| redundancy | redundant load paths | element | independent failures only |
| cascading failure | progressive collapse | state transition | — |
| retry storm | dynamic load amplification | feedback (reinforcing) | flagged: approximate |
| healthy → degraded → down | elastic → plastic → fracture | states | — |

## 8. Logic verifier

The checks run in order. The cheap, deterministic ones come first.

1. **Unmapped-term check.** Every domain term in the hosted answer is in the frame,
   or it goes to the Teacher. Its claims are marked *provisional* until confirmed.
2. **Mechanism check.** Every mechanism the answer relies on maps to a typed element
   or process whose validity range holds under the injected constraints. A mechanism
   listed in `breakpoints` (for example water hammer) flags the claim.
3. **Role-consistency check.** The answer's recommended action acts on an element of
   the right role. "Strengthen the pipe" (effort limit) against a storage-limit
   failure is flagged.
4. **Quantitative check.** Numeric conclusions are scaled back through the ratios
   and tested against the real constraints.
5. **Round-trip check.** Re-encoding the decoded answer must reproduce the hosted
   answer's relations.
6. **Optional two-analogy check.** Solve in two different target domains (for
   example hydraulic and electrical). If both map back to the same conclusion,
   confidence is high. If they disagree, one mapping has a fault. This doubles the
   hosted calls, so it is opt-in.
7. **Local judge.** Only for what checks 1–6 can't settle: does the mapped-back claim
   make sense in the source domain?

Output: the source-domain answer plus a verification report that lists every flag.

## 9. State management across turns

- **Session record:** frame (id + version), the conversation in both domains,
  injected constraints per turn, verifier reports, provisional terms.
- **Frame lock:** turn N uses the same frame as turn N-1, plus any confirmed
  additions.
- **Dynamic switching:** if coverage drops below a threshold (too many unmapped or
  flagged mechanisms over recent turns), the proxy proposes a switch. A switch
  creates frame version N+1 and restates the current state of the problem in the
  new target. The hosted session is told the problem has been restated. Switches
  are never silent.
- **Persistence:** confirmed map entries persist across sessions in the map store.
  Session records persist per session.

## 10. Map language lifecycle

1. **Bootstrap.** The curator session generates the role vocabulary, a law library
   per target domain, and seed mappings for the source domain.
2. **Use.** The frame selector builds session frames from confirmed entries.
3. **Propose.** When something new comes up, the local Teacher proposes a typed
   mapping with its reasoning. The proposal is provisional in the current session.
4. **Confirm.** In the curator session, the user confirms, edits or rejects it. The
   curator can comment.
5. **Converge.** Track the share of turns that need a new proposal. That share
   should fall over time.

The provenance on every entry (who proposed it, who confirmed it, when, why) makes the
map auditable.

## 11. Hardware and performance (local model)

Findings from 2026 sources (single-source claims marked):

| Model | Size on disk (16 GB fit) | Suited for |
|-------|--------------------------|------------|
| Gemma 4 26B-A4B (MoE) | ~14.4 GB, QAT Q4 | Default. Best published score for not adding unsupported claims |
| gpt-oss-20b (MoE) | ~12–13 GB, MXFP4 | Fast. Its thinking step can't be fully turned off |
| Gemma 4 12B | smaller | Top JSON/schema score on Local Agent Bench. Good for extraction |
| Qwen3.6-35B-A3B | 22 GB, needs some RAM offload | Second-opinion judge, about 2× slower |

Sources: [Kitebase, 2026-10-23](https://kitebase.dev/blog/choosing-a-local-llm-stack/),
[Atomic Chat, 2026-08](https://atomic.chat/blog/guides/best-local-llm-16gb),
[Local Agent Bench](https://localagentbench.com/results/).

- Use llama.cpp's JSON-schema mode so extraction output always parses.
- Turn thinking off for schema-bound calls. Schema enforcement doesn't apply while
  the model is thinking (Kitebase).
- Latency estimate: about 190 tok/s for Gemma 4 26B on an RTX 5070 Ti (single
  source). With 4–5 local calls per turn, that adds roughly **5–15 seconds per turn**,
  and more on the first turn. The local judge is skipped when the code checks pass
  cleanly.

## 12. Approaches considered

| Approach | Outcome |
|----------|---------|
| A. Text rewriter: the local model rewrites prose both ways, and a model judges | Rejected: fidelity rests on a model judging itself |
| **B. Graph-backed proxy**: extract typed relations, map by code, write prose with the local model, verify with code | **Chosen (2026-11-23)** |
| C. Formal logic: full logical form plus proofs | Rejected: research-sized, and small models do poorly at producing logic |
| Static dictionary of term pairs | Rejected by user: "just a static map". Replaced by dynamic, curated, growing maps |
| Router between analogy / pure-math abstraction / split-and-reveal | Rejected by user. Reveal belongs to Correlation, which is out of scope. Isomorphic dynamics replaces the separate math path |
| **Isomorphic logic with typed roles** (user's proposal) | **Adopted as the core mechanism** |

## 13. Decision log

| Date | Decision | By |
|------|----------|----|
| 2026-11-22 | Project framed: a translation layer between user and model, with fidelity and multi-turn state as priorities | User |
| 2026-11-23 | A local model does the proxy work. Maps are dynamic, not static dictionaries | User |
| 2026-11-23 | Approach B (graph-backed) chosen | User |
| 2026-11-23 | Split into Abstraction (now) and Correlation (out of scope) | User |
| 2026-11-23 | Core mechanism: isomorphic logic, mapping nouns, verbs and states. Three components: isomorphism map, constraint injector, logic verifier | User |
| 2026-11-23 | Primary purpose: bias isolation ("puzzle brain") | User |
| 2026-11-23 | Tool is domain-general. The quantum example was illustrative only | User |
| 2026-11-23 | A curator session (separate hosted) generates the base set. Local proposals are confirmed by the user there | User |
| 2026-11-23 | Typed roles from bond graphs plus stock-and-flow. Ratios for constraints. Verifier checks in order. The reasoning session is told it's working on a self-contained problem but not the source | Assistant's call; open to change |
| 2026-11-23 | Python with pydantic schemas. llama.cpp as the default local runtime, behind an interface | Assistant's call; open to change |
| 2026-11-23 | First version is the full working tool. Hosted provider stays pluggable. A new topic triggers a curator run first | User |
| 2026-11-23 | Telemetry from message/file. Safe expression language. Fresh session on frame switch. Non-blocking confirmations. Harm screen before abstraction. Reference problem set for fidelity | Assistant's call; open to change (§16, §17) |

## 14. Known limits

- **Fidelity is bounded by map coverage.** Mechanisms outside the map are flagged,
  not reasoned about.
- **Role assignment is the weakest step.** The local model may type an element
  wrongly. Mitigations: a fixed role vocabulary, enforced JSON output, curator
  review, the role-consistency check.
- **The verifier checks that structure carries across, not that the source-domain
  model is right.** If the source problem is described wrongly, the answer will be
  faithfully wrong.
- **Early sessions need more confirmations.** The burden falls as the language
  converges.
- **The curator session sees both domains.** That fits bias isolation, but it
  rules out confidentiality as a goal (see §3).

## 15. Left to the builder

- Module layout, storage format for the map store (JSON files vs. SQLite).
- Prompt wording for each local call and for the reasoning session's framing.
- Coverage threshold for proposing a switch (start at about 20% flagged
  mechanisms over the last 3 turns, then tune).
- How the curator session is driven: CLI, chat, or API.

## 16. Calls made after the builder review

These are the assistant's calls. Each one can be changed.

- **Telemetry input (v1).** Numbers come from the user's message or from an optional
  structured constraints file (JSON/YAML). No live connectors in v1. With no numbers,
  the quantitative check is skipped and the report says so. The other checks still run.
- **Machine-checkable conditions.** `condition`, `trigger` and `validity` entries are
  written in a small, safe expression language: ratios, comparisons, and/or, and named
  quantities. It is parsed by the proxy, never `eval`. Free-text validity notes are
  allowed but marked `judge_only` and sent to the local judge. Law libraries state
  their laws in the same expression language, plus a text description.
- **Frame switch.** A switch starts a **fresh** reasoning session seeded with the
  restated problem. Showing one session two analogies of the same problem could let
  it triangulate the source and weaken bias isolation.
- **Pending confirmations never block a turn.** The answer is delivered with
  provisional claims flagged. Proposals go to a queue, and the curator review happens
  whenever the user chooses.
- **Policy-evasion anti-goal, enforced minimally.** Before abstraction, the local model
  screens the source request. Anything that seeks seriously harmful capability
  (weapons, malware, attacks on people or systems) is refused and not abstracted. The
  refusal is logged without the request content. Hiding the topic from the hosted model
  removes the provider's own safety check, so the proxy has to run that check itself.
  **Build order (user, 2026-11-23):** this screen is the **last** task, built once
  everything else is in its final form. Its tests use abstract category labels and
  clearly fake placeholders, never realistic harmful requests. It is a **release gate**:
  no real hosted-provider adapter is used outside tests until the screen is in place.

## 17. User answers after the builder review (2026-11-23)

- **First version = the full working tool.** Everything in this document runs end to
  end: the curator session, the frame selector, encoder, constraint injector, decoder,
  verifier with all seven checks (the two-analogy check is opt-in), the Teacher, session
  state and the map store. *Assistant's call:* include a reference set of 5–10 source
  problems with known-correct conclusions across unrelated topics, so fidelity can be
  measured, not just asserted.
- **Hosted provider: undecided, keep it pluggable.** One `HostedModel` interface
  serves both the reasoning and curator sessions. It ships with a scripted mock for tests.
  A real provider adapter is added once one is chosen. The proxy keeps session history
  itself and resends it, so it doesn't depend on a provider's server-side sessions.
- **New topic: the curator runs first, once.** A source domain the map store hasn't
  seen triggers a curator run, plus user confirmation of the seed map, before turn 1.
  Later sessions on the same domain reuse the confirmed map. The map store is keyed by
  a normalized source-domain label. The curator suggests the label and the user
  confirms it.

## 18. Original deliverables, traced

1. JSON schema for concept mappings → §7 (to be written as a JSON Schema plus pydantic models).
2. Bidirectional translation class structure → §6 components 2 and 4, in Python.
3. Multi-turn context consistency → §9.
