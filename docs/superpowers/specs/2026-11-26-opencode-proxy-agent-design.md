# semproxy in OpenCode: the proxy agent: design

Status: draft for review
Date: 2026-11-26
Parent design: `2026-11-23-semantic-proxy-layer-design.md`
Replaces: the earlier draft of this file, an OpenAI-compatible adapter using API keys, which the user rejected.

## Intent

semproxy should be used where people already work, as an integration with their coding agent, not as a standalone tool. The user talks to semproxy. The self-hosted open-weight model screens and disguises the problem, and only the disguised problem goes to the frontier model. The answer is translated back and verified before the user sees it.

The frontier model is reached through the agent harness's own session models and logins. **No API keys, ever** (user rule, 2026-11-26).

The first harness is OpenCode, because it is what the user runs.

Diagram of one turn: [`docs/diagrams/proxy-agent-flow.html`](../../diagrams/proxy-agent-flow.html).

## Goals

- **A "semproxy" agent in OpenCode** (user decision: the proxy agent). You pick it and chat normally. Each message runs semproxy's full pipeline:
  1. screen;
  2. extract;
  3. map;
  4. leak check;
  5. send to the frontier model;
  6. map back;
  7. verify.
- **The frontier model never receives your original message,** your files, your session history, or anything that hasn't passed semproxy's leak check.
- **The frontier call uses your existing OpenCode model access,** with no keys stored, typed or read by semproxy.
- **Every frontier call records tokens and cost** as reported by OpenCode, so the benchmark gets its cost columns.
- **The existing Python core** (`src/semproxy`) is reused unchanged in logic: map store, encoder, decoder, verifier, screen and sessions.

## Non-goals

- Other harnesses (Claude Code, VS Code) in this version. The design keeps the harness-specific part thin so they can follow.
- An MCP server. An MCP server can only reach the host's model through MCP sampling. The current MCP spec (2026-07-28) deprecates sampling, only 2 of 24 surveyed clients document support (developersdigest.tech, 2026-10-18), and in a host chat the host's own model would read the real topic first.
- The benchmark runner and reports. That is the next project; this one only records the data.

## Anti-goals

- **Any API key** in config, code, files, logs, tests or prompts.
- **The real topic reaching the frontier model** through any path: the session transcript, system instructions, tool output, a title-generation call or a compaction call.
- **A frontier call with tools.** The disguised problem is answered with no tool access, so it can't read your files.
- **A turn that fails silently** and shows you an unverified raw answer.

## Facts this design relies on

Checked 2026-11-26 against OpenCode's V2 documentation (opencode.ai/docs, build/plugins/server):

- **Plugins.** A plugin's server part runs inside the OpenCode server. Plugins load from `.opencode/plugins/` or from `plugins` in `opencode.json`.
- **Model calls.**
  - `ctx.experimental.generate.text({ model, prompt })` calls a chosen model directly. The docs mark it experimental.
  - `ctx.session.generate` returns `text`, `tokens` and `cost`, and its cost counts toward the session's totals.
- **Session hooks** run on prompt admission (`prompt`), on the agent loop's model call (`context`, which can edit system, messages, tools and options), and on title, compaction and generate calls.
  - "Prompt hooks transform input and do not expose a typed rejection API."
  - Hook edits affect only the outgoing model call, not stored history.
- **Agents** set a model, a system prompt and permissions. `{ action: "*", resource: "*", effect: "deny" }` denies every tool.
- **Commands and RPC.** Plugins can register commands. They can also expose RPC methods that clients call at `POST /api/rpc/{rpcID}/{method}`.

## The open question this design has to settle first

A proxy agent needs two things OpenCode's docs don't state outright:

1. **What you see.** The chat must show semproxy's verified, translated answer in place of a raw model reply.
2. **What the session's own model sees.** In a normal agent session, the session's model reads your message. In this design, semproxy has to be the only consumer of your raw message. Several candidate mechanisms exist, and each depends on behavior the docs describe only in part:
   - a `prompt` hook that consumes the message;
   - a `context` hook that replaces the session model's messages;
   - a session-model provider registered by the plugin (`ctx.provider.transform`) that is semproxy itself.

**So the first build step is a throwaway spike** that tries the candidate mechanisms against the running OpenCode and reports which one works. The rest of this design is the same whichever mechanism the spike picks.

**The preferred mechanism is the semproxy provider.** The plugin registers semproxy as a model provider, and the semproxy agent uses that model. When OpenCode's agent loop asks the "semproxy model" for a reply:
- semproxy receives the conversation, runs the pipeline, and returns the verified answer as the model's output;
- the real frontier call happens inside semproxy, through `ctx.experimental.generate.text`, with only the disguised problem;
- your message reaches only semproxy's pipeline;
- the transcript shows your message and semproxy's verified answer, which is exactly what you should see.

The docs show a plugin adding a provider with a local OpenAI-compatible base URL (for example `http://127.0.0.1:8000/v1`). So the core can be exposed as a small local HTTP endpoint that the provider points at. The spike confirms this end to end.

## Design

### Components

| Part | Language | Job |
|---|---|---|
| **semproxy core** (existing) | Python | The pipeline: screen, extract, map, leak check, verify, sessions. |
| **Core service** (new, `semproxy serve`) | Python | A loopback-only HTTP endpoint (127.0.0.1) that speaks the OpenAI chat-completions shape, so OpenCode can use semproxy as a model. Each request is one turn. It calls the frontier model through a callback to the plugin (below), never directly. |
| **OpenCode plugin** (new, `integrations/opencode/`) | TypeScript | Registers the semproxy provider and the `semproxy` agent. Exposes one RPC method, `frontier.generate`, that the core service calls to reach the frontier model with `ctx.experimental.generate.text`. Records usage. |
| **Frontier adapter** (new, Python `HostedModel`) | Python | Implements semproxy's existing `HostedModel` interface by calling the plugin's `frontier.generate` RPC through OpenCode's local service. `is_test_double = False`, so the release gate requires the harm screen. |

### How one turn works

The steps are numbered as in the diagram.

1. You send a message in a session using the `semproxy` agent.
2. OpenCode's agent loop asks the semproxy model (the core service) for a reply.
3. The core screens the message (the harm screen, which fails closed), then extracts and maps it with the local model.
4. The core runs the leak check on everything bound for the frontier model.
5. The core sends the disguised problem to the plugin's `frontier.generate`. The plugin calls the frontier model with no tools and no session context.
6. The frontier model answers. The plugin returns the text plus OpenCode's `tokens` and `cost`.
7. The core maps the answer back and writes it in your terms with the local model.
8. The core attaches the translated answer to the turn.
9. The core runs the verifier.
10. The core returns the verified answer, plus a short flags summary, as the semproxy model's reply. That reply is what you see.

### Session state

- **One semproxy session per OpenCode session.** It's keyed by the OpenCode session ID, which the core receives with each request.
- **The frontier conversation lives in semproxy's session record** (`hosted_history`), as it does today. Each frontier call sends that disguised history plus the new disguised message. Your own transcript never goes to the frontier model.
- **Switching analogies** is a command in the semproxy agent (`/semproxy-switch [target]`). It starts a fresh disguised history, as today.
- **New topics** still go through the curator first. The agent's first reply for an uncurated topic says which command runs the curator. The curator uses the same `frontier.generate` path, with the curator role.

### Frontier model choice

- **The frontier model is a plugin option** (`frontierModel: "provider/model"`), default unset.
- With it unset, the agent's first reply asks you to pick one. Any model your OpenCode can already use is allowed.

### Usage and cost

- **The plugin returns OpenCode's `tokens` and `cost`** for each frontier call. The core writes one usage record per logical call to `.semproxy/usage.jsonl`, owner-only: model, role, session, turn, tokens, latency, cost, and `cost_source = "opencode"`.
- **Local calls** are recorded with tokens and latency, at zero cost.
- **Subscription models may report a cost of 0.** OpenCode's cost comes from its own price data, so the report shows tokens alongside cost and never treats 0 as "free" without saying so.
- **No spending limit** (user decision).

### Isolation guarantees

The release gate already requires the screen. These rules are added on top:

- **The frontier call is not a chat session.** `ctx.experimental.generate.text` takes a model and a prompt, so no tools, history or project instructions are attached by semproxy. The spike checks what OpenCode adds to a `generate` call. If it adds instructions, the plugin's `generate` hook removes everything except semproxy's own system text.
- **The semproxy agent denies every tool,** so the session's own loop can't read your files.
- **Title generation.** The plugin's `title` hook sets the title itself (for example "semproxy session"), so no title model reads your message.
- **Compaction.** The plugin's `compaction` hook stops a compaction model from summarizing your real conversation. It sets a fixed summary instead, because semproxy holds its own state.
- **The core service listens on 127.0.0.1 only** and requires a per-launch token that the plugin generates. The token is a local secret and is never written to config.

### Fallback if the spike rules out the provider mechanism

Use a slash command (`/semproxy <question>`) that runs one disguised round trip and posts the verified answer with `ctx.session.synthetic`. It covers the same pipeline, but multi-turn conversation is clunkier.

## Decisions

| Decision | By |
|---|---|
| An integration, not a standalone tool; OpenCode first | User |
| The proxy agent as the way to use it | User |
| No API keys, ever | User |
| Frontier model through OpenCode's own model access | User |
| No spending limit | User |
| Python core reused, with a TypeScript plugin in front | Assistant's call: plugins are TypeScript; the tested core stays as is |
| A spike first, to pick the mechanism | Assistant's call: the key behavior isn't fully documented |
| Default diagram style | User |

## Tests

- **Core service:** request and response shape; loopback-only binding; requests without the token are rejected; a screen refusal becomes a refusal reply; a leak becomes a "not sent" reply, never a raw answer.
- **Frontier adapter:** a mock RPC; usage records written per call; the release gate still applies.
- **Plugin:** unit tests with a fake `ctx` for the provider, agent and RPC registration, and for the title and compaction hooks.
- **End to end:** run against a real OpenCode and a real local model. Marked live, and skipped unless both are running.

## Settled after the builder check (user decisions, 2026-11-26)

1. **Choosing the topic: the local model suggests it, and you confirm.**
   - On a session's first message, the local model compares it with your saved topics and suggests one, such as `data-capture`. The semproxy agent replies with the suggestion and sends nothing to the frontier model yet.
   - Your next message confirms it ("yes"), names another topic, or says "new topic".
   - The first message is then processed as the first turn.
   - Topic suggestion is a local-only call, screened first.
   - A topic with no confirmed map leads to `/semproxy-curate`.
2. **Curation and review happen inside OpenCode.**
   - `/semproxy-curate <description>` runs the curator on the description you give. The curator sees your real topic, as in the CLI; the provider's own checks apply there.
   - The draft maps are shown in chat as tables, with their issues. You accept a target with `/semproxy-accept <target>`.
   - `/semproxy-review` lists pending proposed terms. `/semproxy-confirm <id>` and `/semproxy-reject <id>` resolve them, with the same validation as the CLI.
   - **Plumbing:** the commands are plugin commands. They call extra endpoints on the core service (`/curate`, `/accept`, `/review`, `/resolve`, `/switch`, `/constraints` and `/topic`) with the same token, and post their output with `ctx.session.synthetic`. These commands never go through the frontier reasoning path.

## Settled after the builder check (assistant's calls)

1. **Lifecycle.** The plugin starts `semproxy serve` as a child process in its `setup` and stops it in cleanup.
   - The plugin generates the per-launch token and passes it, together with OpenCode's server URL and auth headers, to the child through its environment. They never go into config.
   - The plugin registers the provider in memory (`ctx.provider.transform`), with the token as a header.
   - If the child crashes, the plugin restarts it once, then replies with an error message.
   - Python comes from the semproxy checkout's `uv` environment, whose path is a plugin option. The data dir defaults to the checkout's `.semproxy/`.
   - semproxy doesn't start llama-server. The user runs it, and the plugin reports clearly when it isn't reachable.
2. **The callback into OpenCode.** The core calls `POST /api/rpc/semproxy/frontier.generate` on the OpenCode server, using the URL and auth headers the plugin passed in. The spike must prove this round trip works while the provider request is still open.
3. **What the core reads from each request.** It ignores OpenCode's replayed history, system prompt and tool definitions.
   - It takes the last user message as the turn, and its own session record as the state.
   - Requests are de-duplicated by the last message's ID, so a retry returns the cached result without a second frontier call.
   - The endpoint streams. It sends keepalive chunks while the pipeline runs, then the answer. The spike confirms OpenCode accepts this.
4. **Session mapping.** `.semproxy/opencode-sessions.json` maps OpenCode session IDs to semproxy session IDs. It holds only the two IDs, so it is safe to keep.
5. **Telemetry.** Numbers typed in a message are already protected secrets.
   - A constraints file can be attached with `/semproxy-constraints <path>`, which stores it in the semproxy session.
   - If there's no file, the quantitative check is skipped, exactly as in the CLI.
6. **Usage.**
   - `LocalModel` and `HostedModel` stay as they are. The clients write usage records through the `usage.py` context: the session, the turn, and a role for each pipeline stage.
   - The frontier adapter returns text and writes its own record from the RPC's tokens and cost.
   - The dual check, the curator and switch all record usage.
7. **The spike passes only if all of these hold:**
   - The provider registers and the semproxy agent uses it.
   - The callback round trip works while the provider request is open.
   - A canary string in your message never appears in any outbound model request: the frontier `generate` call, title, compaction, or any other model call. This is checked by capturing every request.
   - Your chat shows the verified answer.

   One canary run per hook path is enough to choose the mechanism. The live end-to-end test keeps that canary check permanently.
8. **API stability.** The plugin pins the OpenCode version the spike passes on. At load time it checks that every experimental API it uses exists, and if one doesn't it disables itself with a clear message.

## Left to the builder

- The plugin's package layout and build steps.
- The exact wording of the flags summary in replies.
- The core service's port choice (pick a free port, then pass it to the plugin).
