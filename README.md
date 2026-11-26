# semproxy

semproxy is a semantic proxy layer. You bring a problem from any domain, and semproxy restates it as a problem in an unrelated domain that follows the same dynamics. A hosted model reasons about that restated problem without ever seeing your topic. semproxy then translates the answer back and checks whether the reasoning still holds in your domain.

The main use is bias isolation. Hosted models carry strong opinions about well-known topics: famous companies, popular frameworks, familiar debates. Stated as a tank that fills faster than it drains, the same problem gets reasoned from first principles.

The design is in [docs/superpowers/specs/2026-11-23-semantic-proxy-layer-design.md](docs/superpowers/specs/2026-11-23-semantic-proxy-layer-design.md).

## How it works

semproxy maps structure, not words. Every element of your problem gets a dynamic role taken from bond graphs (effort, flow, storage, resistance and so on) or from stock-and-flow modeling (stock, inflow, outflow, delay, feedback). A storage array that fills up becomes a tank, not a pipe, because both store what flows in.

A turn goes through these steps:

1. A local model pulls the relations out of your message ("event stream fills storage array").
2. Code maps them through the session's map ("feed pipe fills tank"). The local model writes them up as prose in the target domain.
3. Measurements become dimensionless ratios ("the tank has a fill ratio of 0.92"). Raw numbers stay on your machine, whether they come from a `--constraints` file or appear in your message. Free-text relations that contain a number are dropped before the prose is written.
4. Everything bound for the hosted model is scanned for original-topic words, your topic's name and raw values of 10 or more. Single-digit values are too common in ordinary text to treat as secrets. A leak stops the turn.
5. The hosted model answers. The local model pulls out its relations, code maps them back, and the local model writes the answer in your terms.
6. The verifier checks the answer:
   - words with no counterpart;
   - mechanisms that don't exist in your domain;
   - fixes aimed at the wrong limit (a stronger pipe for a full tank);
   - numbers that contradict the measurements;
   - whether the relations survive a round trip.

   A local judge looks at whatever code can't settle.

Every new topic goes through a curator first. The curator is a separate hosted session that drafts the map for you to confirm. When a word comes up that the map doesn't cover, the local model proposes a counterpart. The turn carries on with that proposal marked as provisional, and you confirm or reject it later in `semproxy review`. As you confirm terms, a topic's vocabulary grows and new proposals become rare.

## Setup

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```fish
uv sync
```

For real use, start llama-server with a local model. semproxy expects it on port 8080. Since llama.cpp v0.7.0 the server's default port is 9931, so pass the port explicitly:

```fish
llama-server -hf <user>/<model-repo>:<quant> --port 8080
```

`-hf` downloads a GGUF model from Hugging Face. semproxy talks to the server's OpenAI-compatible `/v1/chat/completions` endpoint and asks for JSON-schema output. The design doc's hardware section lists models that fit in 16 GB of VRAM. If you run the server on another port, pass `--local-url http://127.0.0.1:<port>` to semproxy.

## Using it

The commands run from this checkout, which is where they find `config/`. From anywhere else, pass `--config-dir`.

Start a new topic: describe your problem in a text file, then let the curator draft maps.

```fish
uv run semproxy curate --domain my-topic --describe problem.txt --hosted mock:replies.json
```

Talk through the proxy:

```fish
uv run semproxy chat --domain my-topic --hosted mock:replies.json
```

Each answer comes back in your terms, followed by one line per flag, for example `[error] role_consistency: ...`. These options and commands are available:

- `--constraints FILE` adds measurements (a JSON telemetry file).
- `--dual` also solves the problem in a second analogy and compares the recommended actions.
- `--session ID` resumes a session.
- `:switch` restates the problem in another analogy and starts a fresh hosted session.
- `:quit` exits.

Confirm or reject proposed terms:

```fish
uv run semproxy review --domain my-topic --hosted mock:replies.json
```

## Hosted provider: not connected yet

`--hosted` accepts only `mock:FILE`, a JSON list of scripted replies. No real provider adapter is written yet.

Hiding the topic from the hosted model also hides it from the provider's own safety checks, so semproxy screens every request itself before abstracting it. This harm screen was Task 17 in the [implementation plan](docs/superpowers/plans/2026-11-23-semantic-proxy-layer.md). The local model checks each message against the categories in `config/screen_categories.json`. A refused request is never abstracted or sent anywhere, and the refusal is logged by category only, never with its text. If the screen itself fails, for example because the local model is down, the request is refused.

As a release gate, the proxy refuses to start with a real hosted model unless a screen is in place. The command line always runs with one.

[docs/harm-screen.md](docs/harm-screen.md) explains how a message is checked and how to add categories or make the screen stricter.

## Limits

- Fidelity is bounded by map coverage. A mechanism outside the map is flagged; semproxy doesn't reason about it.
- Assigning roles is the weakest step. The local model can type an element wrongly. The fixed role vocabulary, schema-constrained JSON, curator review and the role check all reduce the risk without removing it.
- The verifier checks that structure carries across. It doesn't check that you described the problem correctly, so a wrong description comes back as a faithfully wrong answer.
- The leak check matches whole words and number forms. It catches "storage array" and "46" but not "storage arrays" or a paraphrase.
- The verifier reads sentence structure, not negation. "The tank is not full" still names the failure state.
- Early sessions on a topic need more confirmations. The share falls as the vocabulary grows, and `semproxy review` shows it.
- The harm screen judges each message on its own, without the session's history.
- The curator session sees both domains. That suits bias isolation, but it rules out using semproxy to keep a topic confidential.

## Data

Everything is stored under `.semproxy/` (`--data-dir` changes this):

- **Maps:** versioned and never edited in place. A change is a new version.
- **Proposals:** the queue of terms waiting for your review.
- **Sessions:** each session is pinned to the map version it started on.

Session files hold your original messages and raw measurement values, so treat them as sensitive. `refusals.jsonl` records each refused request's time, session and category.

## Tests

```fish
uv run python3 -m pytest -q
```

`tests/fidelity/` holds the fidelity reference set: six problems across four unrelated topics, each with a known-correct verdict. [docs/fidelity.md](docs/fidelity.md) explains what each case proves and how to run them against a real local model.

## License

MIT. See [LICENSE](LICENSE).
