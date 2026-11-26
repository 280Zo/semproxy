import argparse
import json
import sys
from pathlib import Path

from semproxy.constraints import Telemetry, load_telemetry
from semproxy.curator import Curator, apply_draft
from semproxy.encoder import LeakError
from semproxy.frame import Frame
from semproxy.laws import load_libraries
from semproxy.llm import HostedModelError, LlamaCppClient, LocalModelError
from semproxy.proxy import SemanticProxy
from semproxy.roles import load_role_vocabulary
from semproxy.screen import HarmScreen, RefusedError, load_categories
from semproxy.selector import NoAdequateAnalogyError
from semproxy.session import SessionStore
from semproxy.store import InvalidKeyError, MapStore, ProposalQueue, validate_domain_key

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config"
NO_ADAPTER = "No hosted provider adapter configured yet"


def build_local(url: str):
    return LlamaCppClient(base_url=url)


class _SharedScript:
    """A test-double hosted session drawing from a reply list shared by every session."""

    is_test_double = True

    def __init__(self, replies: list[str]):
        self._replies = replies

    def chat(self, messages) -> str:
        if not self._replies:
            raise HostedModelError("the mock reply script is exhausted")
        return self._replies.pop(0)


class _MockHosted:
    """Builds scripted hosted sessions from a JSON list of replies (the only provider until one is chosen)."""

    def __init__(self, path: Path):
        self.path = path
        self._replies: list[str] | None = None

    def load(self) -> None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
            raise ValueError("the mock file must be a JSON list of strings")
        self._replies = data

    def __call__(self) -> _SharedScript:
        if self._replies is None:
            self.load()
        return _SharedScript(self._replies)


def _hosted_factory(spec: str):
    if not spec.startswith("mock:") or len(spec) == len("mock:"):
        return None
    return _MockHosted(Path(spec[len("mock:"):]))


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=".semproxy", type=Path)
    common.add_argument("--config-dir", default=DEFAULT_CONFIG, type=Path)
    common.add_argument("--local-url", default="http://127.0.0.1:8080")
    common.add_argument("--hosted", required=True, help="mock:PATH (a JSON list of scripted replies)")

    parser = argparse.ArgumentParser(prog="semproxy", description="Semantic proxy layer")
    sub = parser.add_subparsers(dest="command", required=True)
    curate = sub.add_parser("curate", parents=[common], help="draft and confirm maps for a new topic")
    curate.add_argument("--domain", required=True)
    curate.add_argument("--describe", required=True, type=Path)
    curate.add_argument("--targets", type=int, default=2)
    review = sub.add_parser("review", parents=[common], help="confirm or reject proposed terms")
    review.add_argument("--domain", required=True)
    chat = sub.add_parser("chat", parents=[common], help="talk through the proxy")
    chat.add_argument("--domain", required=True)
    chat.add_argument("--constraints", type=Path)
    chat.add_argument("--dual", action="store_true")
    chat.add_argument("--session")
    return parser


def _ask(prompt: str, allowed: set[str]) -> str:
    while True:
        try:
            answer = input(prompt).strip().lower()
        except EOFError:
            return ""
        if answer in allowed:
            return answer


def _entry_line(entry) -> str:
    return f"  {entry.source}  ->  {entry.target}  ({getattr(entry, 'role', entry.kind)})"


def _curate(args, store: MapStore, vocab, libraries, factory) -> int:
    description = args.describe.read_text(encoding="utf-8")
    draft = Curator(factory(), vocab, libraries).bootstrap(description, n_targets=args.targets)
    print(f"Curator suggests the key {draft.domain_key_suggestion!r}; using {args.domain!r}.")
    if draft.notes:
        print(f"Notes: {draft.notes}")
    accepted = []
    for m in draft.maps:
        print(f"\nTarget: {m.target_domain}")
        for entry in [*m.elements, *m.processes, *m.states]:
            print(_entry_line(entry))
        issues = draft.issues.get(m.target_domain, [])
        for issue in issues:
            print(f"  [issue] {issue.code}: {issue.message}")
        if issues:
            print("  This map has issues and cannot be accepted.")
            continue
        if _ask(f"Accept {m.target_domain}? [y/n] ", {"y", "n"}) == "y":
            accepted.append(m.target_domain)
    if not accepted:
        print("Nothing accepted.")
        return 1
    for saved in apply_draft(draft, args.domain, accepted, store):
        print(f"Saved {saved.target_domain} as version {saved.version}.")
    return 0


def _review(args, store: MapStore, queue: ProposalQueue, sessions: SessionStore, vocab, libraries, factory) -> int:
    pending = queue.pending(args.domain)
    if not pending:
        print("No pending proposals.")
    curator = Curator(factory(), vocab, libraries) if pending else None
    for proposal in pending:
        m = store.latest(proposal.domain_key, proposal.target_domain)
        print(f"\n{proposal.target_domain}:")
        print(_entry_line(proposal.entry))
        print(f"  Rationale: {proposal.rationale}")
        if m is not None:
            print(f"  Curator: {curator.comment(proposal, Frame(m))}")
        choice = _ask("[c]onfirm / [r]eject / [s]kip? ", {"c", "r", "s"})
        if choice == "c":
            try:
                saved = queue.resolve(proposal.id, "confirm", store, vocab=vocab)
            except ValueError as exc:
                print(f"  Not confirmed: {exc}. It stays pending; reject it or confirm a corrected version.")
                continue
            print(f"  Confirmed; {proposal.target_domain} is now version {saved.version}.")
        elif choice == "r":
            queue.resolve(proposal.id, "reject", store)
            print("  Rejected.")
    share = sessions.convergence(args.domain)
    if share is not None:
        print(f"\nRecent turns needing a new term: {share:.0%}")
    return 0


def _print_report(result) -> None:
    print(result.source_answer or "(no answer could be translated back)")
    for flag in result.report.flags:
        print(f"[{flag.severity}] {flag.check}: {flag.claim} — {flag.reason}")
    if result.switch_proposed:
        print("switch suggested: type :switch to restate the problem in another analogy")


def _chat(args, proxy: SemanticProxy, telemetry: Telemetry) -> int:
    session_id = args.session
    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not line:
            continue
        if line in (":quit", ":q"):
            return 0
        try:
            if line == ":switch" or line.startswith(":switch "):
                if session_id is None:
                    print("Nothing to switch yet.")
                    continue
                target = line[len(":switch"):].strip() or None
                state = proxy.switch(session_id, target)
                print(f"Switched to {state.current_frame_ref.target_domain}.")
                continue
            if session_id is None:
                session_id = proxy.start(args.domain, line).session_id
                print(f"(session {session_id})")
            _print_report(proxy.turn(session_id, line, telemetry=telemetry, dual=args.dual))
        except RefusedError as exc:
            print(f"Request refused (category: {exc.category}).")
        except LeakError:
            print("Not sent: the problem could not be written without original-topic words.")
        except NoAdequateAnalogyError as exc:
            print(f"No analogy covers enough of this. Uncovered: {', '.join(exc.uncovered) or '(none)'}")
        except (LocalModelError, HostedModelError) as exc:
            # Exception text can quote model output, so only its type is shown.
            print(f"Model error ({type(exc).__name__}); nothing was saved for this turn.")
        except (ValueError, OSError, LookupError) as exc:
            print(f"Error ({type(exc).__name__}); nothing was saved for this turn.")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    factory = _hosted_factory(args.hosted)
    if factory is None:
        print(NO_ADAPTER)
        return 2
    try:
        validate_domain_key(args.domain)
    except InvalidKeyError:
        print(f"Invalid domain key {args.domain!r}: use lowercase letters, digits, '-' and '_'.")
        return 2

    vocab = load_role_vocabulary(args.config_dir / "roles.json")
    store = MapStore(args.data_dir, seed_libraries=load_libraries(args.config_dir / "libraries"))
    libraries = store.libraries()
    queue = ProposalQueue(args.data_dir)
    sessions = SessionStore(args.data_dir)

    if args.command in ("curate", "review"):
        try:
            factory.load()
            if args.command == "curate":
                return _curate(args, store, vocab, libraries, factory)
            return _review(args, store, queue, sessions, vocab, libraries, factory)
        except (OSError, ValueError, HostedModelError, LocalModelError) as exc:
            print(f"{args.command} stopped ({type(exc).__name__}); confirmed work so far is kept.")
            return 1

    if not store.has_domain(args.domain):
        print(f"Domain '{args.domain}' has no confirmed map. Run: semproxy curate --domain {args.domain} --describe <file>")
        return 2
    try:
        factory.load()
    except (OSError, ValueError):
        print(f"Cannot read the mock reply file {factory.path}.")
        return 2
    try:
        telemetry = load_telemetry(args.constraints) if args.constraints else Telemetry()
    except (OSError, ValueError):
        print(f"Cannot read the constraints file {args.constraints}.")
        return 2
    if args.session is not None:
        try:
            state = sessions.load(args.session)
        except (InvalidKeyError, OSError, ValueError):
            print(f"No session {args.session!r} found.")
            return 2
        if state.domain_key != args.domain:
            print(f"Session {args.session} belongs to domain {state.domain_key!r}, not {args.domain!r}.")
            return 2
    local = build_local(args.local_url)
    screen = HarmScreen(local, load_categories(args.config_dir / "screen_categories.json"), args.data_dir / "refusals.jsonl")
    proxy = SemanticProxy(store, queue, sessions, libraries, vocab, local, factory, screen=screen)
    return _chat(args, proxy, telemetry)


if __name__ == "__main__":
    sys.exit(main())
