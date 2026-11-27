# OpenCode Proxy Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make semproxy usable inside OpenCode as a `semproxy` agent. You chat with it; your message reaches only semproxy's pipeline, and the frontier model is reached through OpenCode's own model access, with no API keys.

**Architecture:** A TypeScript OpenCode plugin starts the existing Python core as a loopback-only service (`semproxy serve`) and registers it as a model provider used by the `semproxy` agent. For the frontier call, the core calls back into the plugin's RPC method `frontier.generate` through `opencode api post`, and the plugin runs the prompt in a hidden, tool-less frontier session with `ctx.session.generate`. Task 1 is a throwaway spike that proved this mechanism; its report (`docs/superpowers/spikes/2026-11-26-proxy-agent-spike.md`) explains why `ctx.experimental.generate.text` and a direct HTTP callback were dropped.

**Tech Stack:**
- Python ≥ 3.12 with uv, pydantic, httpx and pytest (existing). The HTTP service uses the standard library's `http.server` (*plan call: no new Python dependency*).
- TypeScript with `@opencode/plugin`, managed by pnpm, tested with `bun test`.
- OpenCode v2.4.2, which is installed.

**Spec:** `docs/superpowers/specs/2026-11-26-opencode-proxy-agent-design.md`

## Global Constraints

- **No API keys, ever.** None in config, code, files, logs, tests or prompts.
- **Only the leak-checked disguised problem reaches the frontier model.** Never your message, your files, OpenCode's transcript, titles or compaction.
- **The frontier call has no tools and no session context.** It runs in a dedicated frontier session that denies every tool. The plugin strips that session's system prompt down to the provider's identity line (if any) and strips text other plugins inject, so the outbound body holds only the leak-checked prompt.
- **The core service listens on 127.0.0.1 only** and rejects any request without the per-launch token. The token is passed through the child process's environment and never written to disk or config.
- **No turn fails silently.** Every failure replies with a clear message, never an unverified raw answer.
- **The release gate stays in force.** The frontier adapter declares `is_test_double = False`, so the harm screen is required.
- **Pin OpenCode v2.4.2** (or the version the spike passes on). The plugin checks for every experimental API at load time and, if one is missing, disables itself with a clear message.
- **Installs need approval.** Adding pnpm packages (for example `@opencode/plugin`) or Python packages needs the user's approval at execution time. Commits on this repo are pre-approved; pushing is not.
- **Subagents** run only pre-approved commands (`uv run python3 -m pytest …`, `pnpm test`, read-only git). Anything needing approval runs in the main session.
- **Usage records never contain message text.**
- **Tests use mocks.** Live tests are marked `live` and skipped unless `SEMPROXY_LIVE=1` and the services are running.

## Review Focus

1. **A retried request for the same turn.** Expected: the cached reply comes back, with no second frontier call and no second usage record. Owner: Task 4, `test_duplicate_request_returns_cached_reply`.
2. **The local model is down mid-turn.** Expected: a clear reply naming the local model, and nothing saved. Owner: Task 4, `test_local_model_down_replies_clearly`.
3. **The frontier RPC fails or times out.** Expected: a reply saying the frontier model couldn't be reached, nothing saved, and a failed usage record. Owner: Task 3, `test_rpc_failure_raises_hosted_model_error` and Task 4, `test_frontier_failure_replies_clearly`.
4. **The core child process crashes.** Expected: the plugin restarts it once, then replies with an error. Owner: Task 6, `restarts the core once then reports`.
5. **A request whose last message isn't from the user** (for example a tool continuation). Expected: a short reply that nothing was processed, with no pipeline run. Owner: Task 4, `test_non_user_last_message_is_not_processed`.

---

## File Structure

- **`spikes/opencode-provider/`** (Task 1, throwaway): a minimal plugin plus a stub server. It is never imported by real code, and it's deleted once the plan finishes.
- **`docs/superpowers/spikes/2026-11-26-proxy-agent-spike.md`** (Task 1): the spike report, which is kept.
- **`src/semproxy/usage.py`** (Task 2): `UsageRecord`, `UsageLog` and the usage context.
- **`src/semproxy/llm/opencode_frontier.py`** (Task 3): `OpenCodeFrontier(HostedModel)`.
- **`src/semproxy/service/`** (Tasks 4–5):
  - `server.py`: the HTTP server, token check and streaming;
  - `chat.py`: one chat turn, de-duplication and the topic state machine;
  - `commands.py`: the command endpoints;
  - `mapping.py`: OpenCode session IDs to semproxy session IDs.
- **`src/semproxy/cli.py`** (Task 4): adds the `serve` subcommand.
- **`integrations/opencode/`** (Task 6): `package.json`, `src/index.ts` (the plugin) and `test/*.test.ts`.
- **`tests/service/`** (Tasks 4–5) and **`tests/test_usage.py`**, **`tests/test_opencode_frontier.py`** (Tasks 2–3).
- **`tests/live/test_opencode_e2e.py`** (Task 7).

---

### Task 1: Spike (throwaway): prove the provider mechanism

Not TDD. This is throwaway code, labeled as such. Its deliverable is the report.

**Files:**
- Create: `spikes/opencode-provider/{package.json,index.ts,stub_server.py,README.md}`
- Create: `docs/superpowers/spikes/2026-11-26-proxy-agent-spike.md`

**Interfaces:**
- Produces: the report, with a PASS or FAIL for each criterion and the exact working calls (provider registration shape, RPC route and auth, streaming format and hook names), which Tasks 3, 4 and 6 copy.

- [ ] **Step 1:** Write a stub Python server (standard library only) that speaks OpenAI chat-completions on 127.0.0.1 with streaming. It logs each request's body (to stdout, or to a file under `/tmp/opencode/spike/`), calls the plugin's RPC `frontier.generate` with the fixed prompt `"Say OK."` and returns the RPC's text as the reply.
- [ ] **Step 2:** Write a minimal plugin that:
  - starts the stub with a token passed through its environment;
  - registers a provider `semproxy` / model `proxy` pointing at it, with the token as a header;
  - defines an agent `semproxy-spike` that uses that model and denies every tool;
  - implements RPC `frontier.generate` with `ctx.experimental.generate.text`;
  - registers `title` and `compaction` hooks that set fixed results;
  - logs every model request it can observe through a `context`, `generate` or `title` hook.
- [ ] **Step 3:** With the user's approval, run `pnpm install` in the spike folder, then load the plugin into a scratch OpenCode location (an empty folder under `/tmp/opencode/spike-location/`, not this repo).
- [ ] **Step 4:** Send a message containing the canary `SEMPROXY-CANARY-7f3a` to the `semproxy-spike` agent. Do this in the main session, so any approval prompt is visible.
- [ ] **Step 5:** Record PASS or FAIL for each spec criterion:
  - the provider registers and the agent uses it;
  - the RPC callback works while the provider request is open;
  - the canary appears in no frontier, title, compaction or other model request;
  - the chat shows the stub's reply;
  - streaming with keepalives is accepted.
- [ ] **Step 6:** Write the report. **If any criterion fails, stop the plan here** and bring the report to the user. The fallback (the slash-command design) needs a new plan.
- [ ] **Step 7:** Commit only the report: `docs: proxy agent spike report`.

---

### Task 2: Usage records

**Files:**
- Create: `src/semproxy/usage.py`
- Modify: `src/semproxy/llm/llamacpp.py` (adds an optional `usage_log`)
- Test: `tests/test_usage.py`, `tests/test_llm.py`

**Interfaces:**
- Produces:
  - `UsageRecord`, with fields:
    - `at`, `provider`, `model`, `role`, `session_id`, `turn_index`, `phase`;
    - `attempts`, `ok`;
    - `prompt_tokens`, `completion_tokens`, `reasoning_tokens`, `cached_tokens`;
    - `latency_s`, `cost`, `cost_unit`;
    - `cost_source`, one of `"opencode"`, `"none"` or `"unknown"`.
  - `UsageLog(path: Path)` with `.write(record) -> None` (appends JSONL; creates the file with mode 0600), `.records() -> list[UsageRecord]` and `.total(session_id=None, turn_index=None, role=None) -> float`.
  - `usage_context(session_id: str | None, turn_index: int | None, phase: str)`, a context manager that sets a `contextvars` value, and `current_context() -> tuple[str | None, int | None, str | None]`.
  - `LlamaCppClient(..., usage_log: UsageLog | None = None, role: str = "local")`, which writes one record per logical call: `provider="local"`, cost 0, `cost_source="none"`, tokens from llama-server's `usage` if present, latency and attempts covering retries.

- [ ] **Step 1: Write failing tests:**
  - `test_record_has_no_text_fields`: `UsageRecord.model_fields` contains no `text`, `content`, `prompt` or `messages`.
  - `test_log_is_owner_only`: the file mode is `0o600`.
  - `test_context_is_picked_up`: inside `usage_context("s", 2, "turn")`, a written record has `session_id == "s"` and `turn_index == 2`.
  - `test_total_filters_by_turn`.
  - In `test_llm.py`: `test_llamacpp_writes_one_record_per_logical_call`. A failed attempt followed by a success gives one record with `attempts == 2` and `ok is True`.
- [ ] **Step 2:** Run `uv run python3 -m pytest tests/test_usage.py tests/test_llm.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full suite. Expected: all pass.
- [ ] **Step 5:** Commit: `feat: usage records for model calls`.

---

### Task 3: Frontier adapter over the plugin RPC

**Files:**
- Create: `src/semproxy/llm/opencode_frontier.py`
- Test: `tests/test_opencode_frontier.py`

**Interfaces:**
- Consumes: `UsageLog` and `current_context` (Task 2); the RPC route and auth shape from the spike report (Task 1).
- Produces: `OpenCodeFrontier(location: str, model: str, role: str, usage_log: UsageLog | None, opencode_bin: str = "opencode", timeout: float = 300.0, runner: Callable[[list[str], float], CompletedProcess] | None = None)`.
  - `is_test_double = False`.
  - `chat(messages: list[Message]) -> str` runs, as an argument list with no shell, `[opencode_bin, "api", "post", "/api/rpc/semproxy/generate?location[directory]=<url-encoded location>", "--data", <json>]` with `{"input": {"model": model, "session": <semproxy session ID from current_context(), or "" outside a session>, "prompt": <flattened prompt>}}`. The RPC id is `semproxy` and the method `generate`, a plain method name as in the spike; the plan calls it `frontier.generate` for short.
    - `session.generate` takes one prompt string, so `flatten(messages)` renders the system message and the hosted history into one prompt with plain role markers. It is a pure function with its own test.
  - On exit code 0 it reads `{"output": {"text", "tokens", "cost"}}`; an output of `{"error": <code>}` (the plugin's typed error) is a failure. It writes a usage record with `cost_source="opencode"` and returns the text.
  - Failures (nonzero exit, timeout, bad JSON, typed error) raise `HostedModelError` whose message holds only the exit code, error code or exception type, never stdout or stderr. They still write a record with `ok=False`.
  - `runner` defaults to `subprocess.run` with `capture_output=True, text=True, timeout=…`; tests pass a fake.

- [ ] **Step 1: Write failing tests:**
  - `test_command_is_an_argument_list_with_location` (no shell; the location is URL-encoded in the query)
  - `test_flatten_renders_system_and_history`
  - `test_request_carries_session_from_context`
  - `test_usage_record_from_rpc_output`
  - `test_rpc_failure_raises_hosted_model_error`: nonzero exit, timeout and a typed error output each raise; the error text holds neither stdout nor stderr.
  - `test_is_not_a_test_double_so_gate_applies`: `SemanticProxy` built with this adapter and no screen raises `ReleaseGateError`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: frontier adapter over the OpenCode plugin RPC`.

---

### Task 4: Core service: chat turns

**Files:**
- Create: `src/semproxy/service/{__init__,server,chat,mapping}.py`
- Modify: `src/semproxy/cli.py`, to add `serve`
- Test: `tests/service/test_chat.py`, `tests/service/test_server.py`

**Interfaces:**
- Consumes: `SemanticProxy`, `HarmScreen`, `OpenCodeFrontier` (Task 3) and `usage_context` (Task 2).
- Produces:
  - `SessionMapping(root: Path)` with `.get(opencode_id: str) -> str | None` and `.set(opencode_id: str, semproxy_id: str)`. The file is `.semproxy/opencode-sessions.json` and holds IDs only.
  - `ChatService(proxy: SemanticProxy, mapping: SessionMapping, store: MapStore, local: LocalModel)` with `.handle(opencode_session_id: str, turn_key: str, last_user_text: str) -> str`.
    - OpenCode sends no message ID (spike report), so `turn_key` is a SHA-256 of the request's message list with the system message removed. A retried request has the same key; the next turn has a new one.
    - It de-duplicates by `(opencode_session_id, turn_key)`, caching replies in memory.
    - It runs the topic state machine:
      1. The first message gets a local suggestion and the reply "Is this about `<key>`?". The first message is held.
      2. A confirmation starts the semproxy session and runs the held first message as turn 0.
      3. A topic with no map gets a reply pointing to `/semproxy-curate`.
    - After that, each message is one `proxy.turn`.
    - Replies are the source answer plus a flags summary, one line per warn or error flag.
    - Refusals, leaks and model errors become clear replies, and nothing is saved.
  - `suggest_topic(text: str, topics: list[str], local: LocalModel) -> str | None`, a local JSON call that must return a known key or None.
  - `serve(host: str = "127.0.0.1", port: int, token: str, chat: ChatService, commands: Commands | None)`.
    - It accepts OpenAI chat-completions requests.
    - It reads the OpenCode session ID from the `x-opencode-session` header and computes `turn_key` from the body. It ignores the body's system message (OpenCode's own prompt) and uses only the last user message as text.
    - It streams SSE: a `: keepalive` comment line every 5 s while the turn runs, then one `chat.completion.chunk` with the reply, then `data: [DONE]`.
    - Without `Authorization: Bearer <token>` it answers 401.
    - It refuses to bind to anything other than 127.0.0.1.
  - CLI: `semproxy serve --port N`. The token comes from `SEMPROXY_SERVICE_TOKEN`, the OpenCode location from `SEMPROXY_OPENCODE_LOCATION`, the `opencode` binary from `SEMPROXY_OPENCODE_BIN` (default `opencode`) and the frontier model from `SEMPROXY_FRONTIER_MODEL`. All are set by the plugin, never typed by you.

- [ ] **Step 1: Write failing tests** in `test_chat.py`, using scripted models:
  - `test_first_message_asks_to_confirm_topic_and_sends_nothing`: the hosted model is never called.
  - `test_confirmation_runs_the_held_first_message`
  - `test_uncurated_topic_points_to_curate`
  - `test_duplicate_request_returns_cached_reply`: the same session and `turn_key` twice gives one hosted call and one usage record.
  - `test_local_model_down_replies_clearly`
  - `test_frontier_failure_replies_clearly`
  - `test_non_user_last_message_is_not_processed`
  - `test_refusal_and_leak_replies_never_include_raw_answer`
  - `test_mapping_file_holds_ids_only`
- [ ] **Step 2: Write failing tests** in `test_server.py`, using a real socket on 127.0.0.1:
  - `test_missing_token_is_401`
  - `test_non_loopback_bind_refused`
  - `test_stream_has_keepalive_then_reply_then_done`
- [ ] **Step 3:** Run `uv run python3 -m pytest tests/service -q`. Expected: FAIL.
- [ ] **Step 4:** Implement.
- [ ] **Step 5:** Run the full suite. Expected: all pass.
- [ ] **Step 6:** Commit: `feat: semproxy serve for OpenCode chat turns`.

---

### Task 5: Core service: command endpoints

**Files:**
- Create: `src/semproxy/service/commands.py`
- Modify: `src/semproxy/service/server.py`, to route paths
- Test: `tests/service/test_commands.py`

**Interfaces:**
- Consumes: `Curator`, `apply_draft`, `ProposalQueue` and `SemanticProxy.switch`.
- Produces: `Commands(...)`, with one method per endpoint. Each returns Markdown text for `ctx.session.synthetic`:
  - `POST /topic` with `{session, key}`;
  - `POST /curate` with `{session, description}` (a pending draft is kept per session);
  - `POST /accept` with `{session, target}`;
  - `GET /review?domain=`;
  - `POST /resolve` with `{id, decision}` (validation as in the CLI; an invalid confirmation stays pending);
  - `POST /switch` with `{session, target?}`;
  - `POST /constraints` with `{session, path}` (the path must be a readable JSON telemetry file);
  - `POST /end` with `{session}` (the OpenCode session ID): returns the mapped semproxy session ID so the plugin can delete that session's frontier transcript, and removes the mapping. Saved semproxy session files are kept.

  All endpoints need the token.

- [ ] **Step 1: Write failing tests:**
  - one per endpoint, covering the happy path and one error path;
  - `test_curate_output_is_a_markdown_table_with_issues`;
  - `test_resolve_invalid_confirmation_stays_pending`;
  - `test_constraints_rejects_unreadable_path`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full suite. Expected: all pass.
- [ ] **Step 5:** Commit: `feat: semproxy service command endpoints`.

---

### Task 6: OpenCode plugin

**Files:**
- Create: `integrations/opencode/{package.json,tsconfig.json,src/index.ts,test/plugin.test.ts,README.md}`

**Interfaces:**
- Consumes: the spike report's working calls, and the service endpoints from Tasks 4 and 5.
- Produces: the plugin `semproxy`, with options `{ checkout: string, frontierModel?: string, localUrl?: string }`:
  - **Setup:**
    - check that the experimental APIs exist, and disable itself with a message if any is missing;
    - generate a token;
    - start `uv run --project <checkout> semproxy serve --port <free port>` with `SEMPROXY_SERVICE_TOKEN`, `SEMPROXY_OPENCODE_LOCATION` (`ctx.location.directory`), `SEMPROXY_OPENCODE_BIN` and `SEMPROXY_FRONTIER_MODEL` in the child's environment;
    - restart the child once on a crash.
  - **Provider:** `semproxy/proxy`, pointing at the service, with the token as a header.
  - **Agent:** `semproxy`, using `semproxy/proxy` and denying every tool.
  - **RPC `frontier.generate`** (`Rpc.define` with `errors: {}` per method and `events: {}`): input `{model, session, prompt}`.
    - It keeps one frontier session per semproxy session (user decision, 2026-11-27). On first use for a `session` it creates one with `ctx.session.create({ title: "semproxy frontier", model, location, metadata: { semproxy: "frontier", semproxySession: session }, permissions: [deny everything] })`, and reuses it after that, finding it again by metadata after a restart. An empty `session` (curation, review) gets a session that is removed right after the call.
    - Frontier sessions are deleted by `/semproxy-end` and, at plugin startup, when last used more than 30 days ago.
    - First check whether `session.generate` writes messages into the session at all, and note it in `integrations/opencode/README.md`.
    - It runs `ctx.session.generate({ sessionID, prompt })` and returns `{text, tokens, cost}`.
    - It never throws: failures return `{error: <code>}` (`no_model`, `provider`, `rate_limit`, `internal`), with no message text.
    - With no `frontierModel` set, it returns `{error: "no_model"}`, and the core replies asking you to set one.
  - **Hooks:**
    - `title` sets "semproxy session"; `compaction` sets a fixed summary.
    - `generate` on the frontier session replaces `system` with only the parts containing the provider's identity line (`You are Claude Code` for the Claude subscription plugin), or none.
    - The text other plugins inject into the frontier request (the spike saw the superpowers instructions at the start of the first user message) is found and removed; the mechanism is chosen in this task after reading where it's added.
  - **Commands:** `/semproxy-topic`, `/semproxy-curate`, `/semproxy-accept`, `/semproxy-review`, `/semproxy-confirm`, `/semproxy-reject`, `/semproxy-switch`, `/semproxy-constraints` and `/semproxy-end`. Each one calls its endpoint and posts the result with `ctx.session.synthetic`. `/semproxy-end` also deletes the frontier session of the returned semproxy session.

- [ ] **Step 1:** With the user's approval, set up pnpm in `integrations/opencode/` with `@opencode/plugin`, pinned to the version the spike used.
- [ ] **Step 2: Write failing `bun test` tests** with a fake `ctx`:
  - `disables itself when an experimental API is missing`
  - `registers provider, agent, rpc, hooks and commands`
  - `agent denies every tool`
  - `frontier.generate passes only the given prompt`: one frontier session per semproxy session is created and reused, with every tool denied.
  - `semproxy-end and the 30-day sweep delete frontier sessions`
  - `frontier session system is stripped to the identity line`
  - `frontier.generate returns a typed error and never throws`
  - `frontier.generate without frontierModel errors clearly`
  - `title and compaction hooks never forward messages`
  - `restarts the core once then reports`
  - `token never appears in config or logs`
- [ ] **Step 3:** Run `pnpm test`. Expected: FAIL.
- [ ] **Step 4:** Implement.
- [ ] **Step 5:** Run `pnpm test`. Expected: PASS.
- [ ] **Step 6:** Commit: `feat: OpenCode plugin for the semproxy agent`.

---

### Task 7: Live end-to-end check and docs

**Files:**
- Create: `tests/live/test_opencode_e2e.py`, `docs/opencode.md`
- Modify: `README.md` (an "Using it in OpenCode" section and a link to `docs/opencode.md`)
- Delete: `spikes/opencode-provider/`

- [ ] **Step 1:** Write a live test, skipped unless `SEMPROXY_LIVE=1`, OpenCode is reachable and llama-server answers. It:
  1. curates a tiny topic from a fixture;
  2. sends a message containing the canary through the `semproxy` agent;
  3. asserts that the reply comes back and that the canary appears in no captured outbound model request;
  4. asserts that a usage record exists for the turn.
- [ ] **Step 2:** Write `docs/opencode.md`, covering installation (the plugin entry in `opencode.json`), starting llama-server, choosing `frontierModel`, the commands, and the isolation guarantees and limits. Run the `humanizer` skill on it.
- [ ] **Step 3:** Delete the spike folder, and run the full suite and `pnpm test`.
- [ ] **Step 4:** Commit: `docs: using semproxy in OpenCode; live end-to-end test`.
