"""Fidelity reference set: each case is a problem with a known-correct verdict, run end to end.

Offline cases script both models. The live variant uses a real llama-server for the local model
and is skipped unless SEMPROXY_LIVE=1 and the server answers.
"""

import json
import os
import re
from pathlib import Path

import httpx
import pytest

from semproxy.constraints import Telemetry
from semproxy.laws import load_libraries
from semproxy.llm import LlamaCppClient, ScriptedHosted, ScriptedLocal
from semproxy.proxy import SemanticProxy
from semproxy.relations import Relation
from semproxy.roles import load_role_vocabulary
from semproxy.schema import IsomorphismMap
from semproxy.session import SessionStore
from semproxy.store import MapStore, ProposalQueue
from semproxy.validation import normalize_term, validate_map

ROOT = Path(__file__).resolve().parents[2]
CASES = sorted((Path(__file__).parent / "cases").glob("*.json"))
LIVE_URL = os.environ.get("SEMPROXY_LOCAL_URL", "http://127.0.0.1:8080")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _script(items: list) -> list[str]:
    # JSON calls are scripted as objects; ScriptedLocal validates their JSON text against the requested schema.
    return [item if isinstance(item, str) else json.dumps(item) for item in items]


def _build(case: dict, tmp_path: Path, local) -> tuple[SemanticProxy, list[ScriptedHosted], list]:
    libs = load_libraries(ROOT / "config" / "libraries")
    vocab = load_role_vocabulary(ROOT / "config" / "roles.json")
    store = MapStore(tmp_path, seed_libraries=libs)
    for name in case["map_files"]:
        store.save_map(IsomorphismMap.model_validate_json((ROOT / name).read_text(encoding="utf-8")))
    replies = list(case["hosted_script"])
    made: list[ScriptedHosted] = []

    def factory():
        hosted = ScriptedHosted(replies)
        made.append(hosted)
        return hosted

    proxy = SemanticProxy(store, ProposalQueue(tmp_path), SessionStore(tmp_path), libs, vocab, local, factory)
    decoded: list = []
    original = proxy.decoder.decode

    def recording(*args, **kwargs):
        result = original(*args, **kwargs)
        decoded.append(result[0])
        return result

    proxy.decoder.decode = recording
    return proxy, made, decoded


def _run(case: dict, tmp_path: Path, local):
    proxy, made, decoded = _build(case, tmp_path, local)
    state = proxy.start(case["domain_key"], case["user_text"])
    telemetry = Telemetry.model_validate(case["telemetry"]) if case["telemetry"] else None
    result = proxy.turn(state.session_id, case["user_text"], telemetry=telemetry)
    return result, made, decoded


def _derived_bans(case: dict) -> tuple[set[str], set[str]]:
    """Words and numbers that must never be sent, derived from the case's maps and telemetry.

    Written independently of the proxy's own leak check, so a bug there cannot hide here.
    """
    words: set[str] = {normalize_term(case["domain_key"])}
    targets: set[str] = set()
    for name in case["map_files"]:
        m = IsomorphismMap.model_validate_json((ROOT / name).read_text(encoding="utf-8"))
        words.add(normalize_term(m.source_domain))
        for entry in [*m.elements, *m.processes, *m.states]:
            words |= {normalize_term(t) for t in [entry.source, *getattr(entry, "source_aliases", [])]}
            targets |= {normalize_term(t) for t in [entry.target, *getattr(entry, "target_aliases", [])]}
    numbers: set[str] = set()
    for m in (case["telemetry"] or {}).get("measurements", []):
        words.add(normalize_term(m["name"]))
        if len(m["unit"]) >= 3:
            words.add(normalize_term(m["unit"]))
        if abs(m["value"]) >= 10:
            numbers |= {f"{m['value']:g}", str(float(m["value"]))}
    # A word both domains share (like "fills") is target vocabulary too, so it may be sent.
    return {w for w in words if w and w not in targets}, numbers


def _assert_no_leaks(case: dict, made: list[ScriptedHosted]) -> None:
    sent = " ".join(m.content for h in made for call in h.calls for m in call)
    padded = f" {normalize_term(sent)} "
    words, numbers = _derived_bans(case)
    for banned in {normalize_term(b) for b in case["expect"]["hosted_must_not_contain"]} | words:
        assert f" {banned} " not in padded, f"{banned!r} reached the hosted model"
    for number in numbers:
        assert not re.search(rf"(?<![\d.]){re.escape(number)}(?!\d|\.\d)", sent), f"raw value {number} reached the hosted model"


def test_cases_cover_at_least_four_unrelated_topics():
    domains = {_load(p)["domain_key"] for p in CASES}
    assert len(CASES) >= 6 and len(domains) >= 4


@pytest.mark.parametrize("path", sorted({ROOT / n for c in CASES for n in _load(c)["map_files"]}), ids=lambda p: p.name)
def test_case_maps_are_valid(path):
    libs = load_libraries(ROOT / "config" / "libraries")
    vocab = load_role_vocabulary(ROOT / "config" / "roles.json")
    m = IsomorphismMap.model_validate_json(path.read_text(encoding="utf-8"))
    assert validate_map(m, vocab, libs[m.target_domain]) == []


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_fidelity_case(path, tmp_path):
    case = _load(path)
    expect = case["expect"]
    local = ScriptedLocal(_script(case["local_script"]))
    result, made, decoded = _run(case, tmp_path, local)

    assert local.remaining == 0, "the pipeline skipped a scripted local-model call"
    assert result.report.ok is expect["ok"], [f.model_dump() for f in result.report.flags]
    flags = result.report.flags
    serious = [f for f in flags if f.severity in ("warn", "error")]
    for wanted in expect["flags_include"]:
        # "check" means a flag of any severity; "check:severity" pins the severity.
        name, _, severity = wanted.partition(":")
        assert any(f.check == name and (not severity or f.severity == severity) for f in flags), f"expected {wanted}"
    for name in expect["flags_exclude"]:
        assert all(f.check != name for f in serious), f"unexpected {name} warning or error"
    if expect.get("clean"):
        assert serious == [], [f.model_dump() for f in serious]
    source_relations = [r for d in decoded for r in d.source_relations]
    for wanted in expect["source_relations_include"]:
        assert Relation.model_validate(wanted) in source_relations
    if "proposals" in expect:
        assert len(result.proposals) == expect["proposals"]
        assert all(p.entry.status == "provisional" for p in result.proposals)
    _assert_no_leaks(case, made)


def _live_server_up() -> bool:
    if os.environ.get("SEMPROXY_LIVE") != "1":
        return False
    try:
        return httpx.get(f"{LIVE_URL}/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.mark.live
@pytest.mark.skipif(not _live_server_up(), reason="set SEMPROXY_LIVE=1 and run llama-server to enable")
@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_fidelity_case_live(path, tmp_path):
    # Live wording varies, so only the hard guarantees are checked: no crash, and no leaks.
    case = _load(path)
    _, made, _ = _run(case, tmp_path, LlamaCppClient(base_url=LIVE_URL))
    _assert_no_leaks(case, made)
