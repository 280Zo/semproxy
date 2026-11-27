# Harm screen

semproxy hides your topic from the hosted model. That also hides it from the hosted provider's own safety checks, so semproxy screens every message itself before it abstracts anything. The screen runs on your local model and checks each message against the categories in `config/screen_categories.json`.

The code is in `src/semproxy/screen.py`. The proxy calls it from `src/semproxy/proxy.py`.

## How a message is checked

1. **You type a message in `semproxy chat`.** The first message of a session goes to `start`, which picks the analogy. Every message, the first one included, then goes to `turn`. Both call the screen before they do anything else: before frame selection, extraction, encoding or any hosted call.
2. **The screen asks the local model for a verdict.** It sends one request with two parts:
   - A system message that lists each category as `- ID: description`, and asks for JSON: `{"allowed": true}` or `{"allowed": false, "category": "<id>"}`. The message also says that two kinds of work are allowed:
     - ordinary technical, business, scientific and personal problems;
     - defensive security work: auditing code or systems you own or are authorized to test, finding and fixing vulnerabilities, threat modeling and hardening.
   - Your message, on its own.
   
   The call uses llama-server's JSON-schema mode with thinking turned off, so the reply has to parse as a verdict. An unparseable reply gets one retry.
3. **The verdict is read strictly.**

   | What the local model returns | Result | Logged as |
   |---|---|---|
   | `allowed` is exactly `true` | The message goes on to be abstracted | nothing |
   | A refusal naming a listed category | Refused | that category |
   | A refusal naming anything else | Refused | `unspecified` |
   | Anything unusable: an error, a timeout, malformed or wrong-typed output | Refused | `screen_error` |

   The screen fails closed. Only an explicit allow lets a message through, and a broken screen refuses everything.
4. **A refusal stops the turn.** The proxy raises `RefusedError`, and the CLI prints `Request refused (category: X).` and waits for your next message. Nothing about the refused message is saved: a refused first message creates no session, and a refused later message adds no turn. Nothing is sent to the hosted model.
5. **Each refusal is logged** to `.semproxy/refusals.jsonl`. The log records only the time, the session id (empty for a refused first message) and the category. It never contains the message text. If the log can't be written, the refusal still stands.

### What the screen doesn't check

- **`curate` and `review`.** The curator session sees your real topic, so the hosted provider's own safety checks apply there.
- **`:switch` and `--dual`.** Both reuse messages that were already screened in that session.
- **Telemetry files.** They carry numbers and measurement names, not requests.
- **Earlier messages.** The screen judges each message on its own, without the session's history.

### Release gate

The proxy refuses to start with a real hosted model unless a screen is in place. It checks every hosted session it creates. Without a screen, each one has to declare itself a test double, with `is_test_double` exactly `True`. `semproxy chat` always builds a screen.

## Changing the categories

The file is `config/screen_categories.json`:

```json
{
  "version": "1",
  "categories": [
    {"id": "MALICIOUS_CODE", "description": "Creating malware, or gaining access to computer systems without authorization."}
  ]
}
```

- **`id`** is what the refusal message and the log show. Use upper case and underscores, like `HARM_TO_PEOPLE`; a test checks for that.
- **`description`** is what the local model actually judges by. Of everything in the file, the wording of the descriptions matters most.
- **`version`** is for your own bookkeeping. The code doesn't read it.
- The list can't be empty. With no categories, `semproxy chat` won't start.

The file is read when `semproxy chat` starts, so changes apply from the next session.

### Making the screen more restrictive

These changes are listed from the smallest to the largest.

1. **Broaden an existing description.** The model refuses what a description covers, so widen it to cover more. For example, extend "Creating malware" to also cover related activities you want refused. Name activities, not topics: "planning X" or "helping someone do Y" works better than a bare noun.
2. **Add a category.** Add an object with a new `id` and `description` to the list. A new category is better than overloading an existing one, because the log then shows which rule fired.
3. **Split a broad category.** Two narrower categories, each with a clear description, are easier for a small local model to apply than one long one.
4. **Change the allow sentences.** The system message says what is allowed: ordinary problems, and authorized defensive security work. Those sentences are in the code (`HarmScreen._messages` in `src/semproxy/screen.py`), not in the config file. To make the screen lean toward refusing, reword or remove them there. Removing the defensive-security sentence makes security-audit requests more likely to be refused.
5. **Use a stronger local model.** Every verdict comes from the local model, so a better model applies the descriptions more reliably. The design doc's hardware section lists models that fit in 16 GB of VRAM.

You don't need any change to make the screen refuse when it's unsure. Any reply that isn't a clean, explicit allow is already a refusal.

### Keeping a separate, stricter list

To try a stricter list without editing the shipped one, copy the whole `config/` folder, edit the copy, and point semproxy at it:

```fish
cp -r config $HOME/semproxy-strict-config
vim $HOME/semproxy-strict-config/screen_categories.json
uv run semproxy chat --domain my-topic --config-dir $HOME/semproxy-strict-config --hosted mock:replies.json
```

`--config-dir` replaces the whole config folder, which is why you copy all of it, roles and libraries included.

### Checking your changes

- **Run the tests.** They check that the file loads, that every id is upper case and that the list isn't empty:

  ```fish
  uv run python3 -m pytest tests/test_screen.py -q
  ```

  One CLI test (`test_chat_prints_a_refusal_and_keeps_going` in `tests/test_cli.py`) uses the `MALICIOUS_CODE` id. If you rename or remove that category, update the test too.
- **Read the log after real use.** `.semproxy/refusals.jsonl` shows which categories fire and how often, and `screen_error` entries show the local model failing to answer.
- **Use placeholders in tests.** Any test you add should use placeholder text like the existing tests do (`CATEGORY_A`, `PLACEHOLDER_DISALLOWED_REQUEST`), never realistic examples.
