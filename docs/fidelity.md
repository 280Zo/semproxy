# Fidelity reference set

The proxy's promise is semantic fidelity: a conclusion reached in the analogy holds in the original domain, or the proxy flags it. These cases are how that promise is measured. Each one is a small problem, in a different domain, with a known-correct verdict.

They live in `tests/fidelity/cases/`. The maps they use are in `examples/maps/` and `tests/fidelity/maps/`.

| Case | Domain | What must happen |
|------|--------|------------------|
| 01 | data capture → hydraulics | A stronger-pipe fix for a full tank comes back as "raise the bandwidth limit" and is flagged by the role check |
| 02 | system architecture → structural | "Add redundant load paths" comes back as "add redundancy" with no errors |
| 03 | data capture → hydraulics | Reasoning through water hammer, which has no counterpart in data, is flagged |
| 04 | emergency department → hydraulics | An answer that assumes a half-full basin, when the measured fill is 0.92, is flagged; the raw counts are never sent |
| 05 | data capture → hydraulics | An unmapped word gets a provisional mapping, the turn completes, and conclusions that use it are marked |
| 06 | team backlog → hydraulics (stock and flow) | A non-technical problem passes cleanly |

Every case also lists words that must never reach the hosted model.

## Running

```fish
uv run python3 -m pytest tests/fidelity -v
```

The live variant runs the same cases with a real local model, against llama-server's OpenAI-compatible API. Live wording varies from run to run, so it checks only that nothing crashes and nothing leaks:

```fish
set -x SEMPROXY_LIVE 1
set -x SEMPROXY_LOCAL_URL http://127.0.0.1:8080
uv run python3 -m pytest tests/fidelity -v -m live
```

## Adding a case

Copy a case file and change it. The fields:

- `domain_key` and `map_files`: the topic, and the maps to load (paths relative to the repository root).
- `telemetry`: `null`, or `{"measurements": [{"name", "value", "unit"}]}`.
- `user_text`: the question.
- `local_script`: the local model's replies, in call order. Text replies are strings. JSON replies are objects that must match the schema the caller asks for. A plain turn calls the local model in this order:
  1. frame selection: an extraction of the user's terms
  2. encoding: an extraction, then one term proposal per unmapped term, then the prose
  3. decoding: an extraction of the answer, any term proposals, then the source prose
  4. round trip: a re-extraction of the source prose
  5. one judge verdict per item the judge receives
- `hosted_script`: the hosted model's replies.
- `expect`:
  - `ok`: whether the report should pass.
  - `flags_include`: checks that must raise a flag of any severity.
  - `flags_exclude`: checks that must raise no warning or error.
  - `source_relations_include`: relations that must come back in the original domain.
  - `proposals` (optional): the number of new terms.
  - `hosted_must_not_contain`: words that must never be sent.

When a case fails, fix the code, not the expectation. The only exception is an expectation that contradicts the design spec.
