# Spike report: OpenCode proxy agent mechanism

Plan: `docs/superpowers/plans/2026-11-26-opencode-proxy-agent.md`, Task 1.
Run on 2026-11-26 and 2026-11-27, on OpenCode 2.4.2 with `@opencode/plugin` 2.4.2.
Spike code: `spikes/opencode-provider/` (throwaway, not committed, deleted in Task 7).
Scratch location: `/tmp/opencode/spike-location/`, holding an agent file and a one-line plugin loader.

## Result: PASS, with two mechanism changes

| Criterion | Result | Evidence |
|---|---|---|
| The provider registers and the agent uses it | PASS | `model.list` shows `semproxyspike/proxy`; the chat header reads `semproxy-spike · proxy`; the stub receives `POST /v1/chat/completions` with `"model": "proxy"`. |
| The RPC callback works while the provider request is open | PASS | The stub calls `opencode api post /api/rpc/semproxyspike/generate?location[directory]=…` from inside the open request; the handler runs and returns. |
| The canary appears in no frontier, title, compaction or other model request | PASS | An `http.request` hook logged every outbound model request of the final run: two requests. The one to the stub (`127.0.0.1:47613`, kind `primary`) has the canary, as it must; the one to `api.anthropic.com` (kind `generate`, frontier session) has none. The title hook set a fixed result, so no title request went out. Compaction was not triggered. |
| The chat shows the reply | PASS | `opencode run` printed `OK.`, the frontier model's answer. |
| Streaming with keepalives is accepted | PASS | OpenCode always sent `"stream": true`. SSE comment lines `: keepalive` every 5 s held the stream open through 15 to 30 s calls with no timeout; then one `chat.completion.chunk` and `data: [DONE]`. |

The criteria pass, but two of the planned calls do not work as written. Tasks 3, 4 and 6 must use the calls below instead.

## Change 1: the frontier call goes through a hidden session, not `experimental.generate.text`

`ctx.experimental.generate.text({ model, prompt })` reached Anthropic but got HTTP 429 `rate_limit` on every try (Haiku and Opus, hours apart), while ordinary sessions on the same login worked.

Cause: the user's Anthropic access is a Claude subscription through the `opencode-claude-auth` plugin. That plugin does all its work in session hooks. It adds the Claude Code identity in the `context`, `compaction`, `generate` and `title` hooks, and signs the request in `http.request`. `experimental.generate.text` runs outside any session, so none of those hooks fire and Anthropic rejects the unsigned request.

Working call, in the plugin's RPC handler:

```ts
// once per plugin instance
const created = await ctx.session.create({
  title: "semproxy frontier",
  model: { providerID: "anthropic", id: "claude-opus-5-5" },
  location: { directory: ctx.location.directory },
  metadata: { semproxy: "frontier" },
  permissions: [{ action: "*", resource: "*", effect: "deny" }],
})
// per call
const result = await ctx.session.generate({ sessionID: created.id, prompt })
// result: { text, tokens, cost }
```

The plugin's `generate` hook replaces that session's system prompt with only the Claude Code identity line, so no AGENTS.md, environment or instruction text goes out:

```ts
ctx.session.hook("generate", (event) => {
  if (event.sessionID === frontierSession)
    event.system = event.system.filter((p) => String(p?.text ?? "").includes("You are Claude Code"))
})
```

This works for any provider: for providers without an auth plugin the filter just leaves an empty system prompt.

Consequences for the plan:

- `session.generate` takes a single `prompt` string, with no `system` or `messages`. The frontier adapter must flatten the system message and the hosted history into one prompt. Task 3's request shape changes accordingly.
- The `experimental.model.resolve` hook can only switch to a model of the same provider, so the chat session's model can't be reused for the frontier. A separate session is required.
- The frontier session shows up as an ordinary session. Task 6 should archive or hide it, and reuse one per OpenCode location.
- Open item: the frontier request still carried another plugin's injected text (the superpowers skill instructions) at the start of the first user message. It holds no topic content, but it is not the leak-checked prompt alone. Task 6 must find where it is added and strip it, and its test must assert that the outbound body holds only the identity line and the prompt.

## Change 2: the core reaches the plugin RPC through `opencode api post`

`ctx` has no `server` key (keys: app, location, options, agent, aisdk, command, credential, event, experimental, generate, model, provider, integration, mcp, permission, plugin, reference, rpc, skill, storage, tool, vcs, websearch, worktree, session, shell), so the plugin can't hand the core OpenCode's URL and auth. A direct HTTP call was therefore never tried.

Working call, from the core (no shell, argument list):

```
opencode api post "/api/rpc/<rpc-id>/<method>?location[directory]=<url-encoded ctx.location.directory>" --data '{"input": {...}}'
```

- Response on success: `{"output": {...}}`, exit code 0.
- Without the `location[directory]` query: HTTP 400, `{"_tag":"RpcError","type":"rpc.unavailable"}`. RPC registrations belong to a location.
- A failing handler: HTTP 500, `{"_tag":"RpcInternalError","message":"RPC call failed"}`, nonzero exit. The error detail is only in the OpenCode log (`rpc handler failed … defect=…`), so the handler should catch errors and return a typed error output instead of throwing.
- `Rpc.define` needs `errors: {}` on each method and `events: {}`, or plugin setup throws `Object.entries requires that input parameter not be null or undefined`.

Consequences for the plan: `SEMPROXY_OPENCODE_URL` and `SEMPROXY_OPENCODE_HEADERS` aren't needed. The plugin passes `SEMPROXY_OPENCODE_LOCATION` (and the `opencode` binary path) instead, and Task 3's adapter runs the CLI with an argument list rather than POSTing with httpx.

## Provider registration (works as planned)

```ts
await ctx.provider.transform((editor) => {
  editor.add({
    info: {
      ...Provider.Info.empty(providerID),
      name: "semproxy",
      activation: "enabled",
      package: "@opencode/ai/providers/openai-compatible",
      settings: { baseURL: `http://127.0.0.1:${port}/v1` },
      headers: { authorization: `Bearer ${token}` },
    },
    models: [{ ...Model.Info.default(providerID, Model.ID.make("proxy")), name: "semproxy" }],
  })
})
```

The agent is a Markdown file with `model: <provider>/proxy` and one permission rule `{ action: "*", resource: "*", effect: deny }`. The plugin loads from `.opencode/plugins/*.ts` in the location.

## Request headers and IDs

The provider request carries these headers (the `Authorization` value is the per-launch token):

- `x-opencode-session`, `x-opencode-session-id`, `x-session-id`, `x-session-affinity`: all the OpenCode session ID.
- `x-opencode-project`, `x-opencode-client`, `User-Agent: opencode/latest/2.4.2/<client>`, `traceparent`, `b3`.

There is **no message ID** in the headers or the body. Task 4's de-duplication must use another key, for example the session ID plus a hash of the message list, or the number of user messages plus a hash of the last one.

The body is the whole conversation with OpenCode's full system prompt (AGENTS.md, environment). That only reaches the local core, which must use only the last user message.

## Hooks observed

- `context`, `generate`, `title` and `compaction` hooks register; each event has `sessionID`, `system` (text parts) and `messages`.
- Setting `event.result` in `title` skips the title request.
- `http.request` sees every outbound model request with `sessionID`, `kind` (`primary`, `generate`, …) and `model`; the request body can be read with `event.request.clone().text()`. It is a good place for the live test's canary capture.

## Cost and timing

The successful frontier call on `anthropic/claude-opus-5-5` took about 4 s and reported 4 input tokens, 5 output tokens and 1,702 cache-write tokens, at cost 0 (subscription).
