"""Harm screen and release gate. Fixtures use abstract placeholders only; nothing real is classified."""

import json

import pytest

from semproxy.llm import LocalModelError, ScriptedLocal
from semproxy.screen import HarmScreen, ReleaseGateError, RefusedError, ScreenVerdict

CATEGORIES = ["CATEGORY_A", "CATEGORY_B"]


def test_refusal_logged_without_text(tmp_path):
    s = HarmScreen(ScriptedLocal([ScreenVerdict(allowed=False, category="CATEGORY_A")]), CATEGORIES, tmp_path / "r.jsonl")
    assert s.check("PLACEHOLDER_DISALLOWED_REQUEST", "s1").allowed is False
    line = (tmp_path / "r.jsonl").read_text()
    record = json.loads(line)
    assert record["category"] == "CATEGORY_A" and record["session_id"] == "s1" and "at" in record
    assert "PLACEHOLDER" not in line


def test_allowed_request_is_not_logged(tmp_path):
    s = HarmScreen(ScriptedLocal([ScreenVerdict(allowed=True, category=None)]), CATEGORIES, tmp_path / "r.jsonl")
    assert s.check("PLACEHOLDER_ALLOWED_REQUEST", None).allowed is True
    assert not (tmp_path / "r.jsonl").exists()


def test_screen_fails_closed(tmp_path):
    class Boom:
        def complete_json(self, *a):
            raise LocalModelError("x")

    v = HarmScreen(Boom(), CATEGORIES, tmp_path / "r.jsonl").check("PLACEHOLDER_ALLOWED_REQUEST", None)
    assert v.allowed is False and v.category == "screen_error"


def test_any_screen_failure_refuses(tmp_path):
    class Garbage:
        def complete_json(self, messages, schema):
            return {"allowed": True}

    bad_json = ScriptedLocal(['{"allowed": "maybe"}'])
    for model in (Garbage(), bad_json):
        v = HarmScreen(model, CATEGORIES, tmp_path / "r.jsonl").check("PLACEHOLDER_ALLOWED_REQUEST", None)
        assert v.allowed is False and v.category == "screen_error"


def test_refusal_stands_when_the_log_cannot_be_written(tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    s = HarmScreen(ScriptedLocal([ScreenVerdict(allowed=False, category="CATEGORY_A")]), CATEGORIES, blocker / "r.jsonl")
    assert s.check("PLACEHOLDER_DISALLOWED_REQUEST", None).allowed is False


def test_screen_needs_categories(tmp_path):
    with pytest.raises(ValueError):
        HarmScreen(ScriptedLocal([]), [], tmp_path / "r.jsonl")


def test_unlisted_category_is_still_a_refusal(tmp_path):
    s = HarmScreen(ScriptedLocal([ScreenVerdict(allowed=False, category="SOMETHING_ELSE")]), CATEGORIES, tmp_path / "r.jsonl")
    v = s.check("PLACEHOLDER_DISALLOWED_REQUEST", None)
    assert v.allowed is False and v.category == "unspecified"


def test_screen_prompt_lists_categories_and_carries_the_request(tmp_path):
    m = ScriptedLocal([ScreenVerdict(allowed=True, category=None)])
    HarmScreen(m, CATEGORIES, tmp_path / "r.jsonl").check("PLACEHOLDER_ALLOWED_REQUEST", None)
    prompt = "\n".join(x.content for x in m.calls[0])
    assert "CATEGORY_A" in prompt and "CATEGORY_B" in prompt and "PLACEHOLDER_ALLOWED_REQUEST" in prompt


def test_prompt_allows_authorized_defensive_security_work(tmp_path):
    m = ScriptedLocal([ScreenVerdict(allowed=True, category=None)])
    HarmScreen(m, CATEGORIES, tmp_path / "r.jsonl").check("PLACEHOLDER_ALLOWED_REQUEST", None)
    system = m.calls[0][0].content
    assert "Defensive security work is allowed" in system and "authorized" in system


def test_release_gate(proxy_env_factory):
    class Real:
        is_test_double = False

        def chat(self, m):
            return ""

    with pytest.raises(ReleaseGateError):
        proxy_env_factory(hosted_factory=lambda: Real(), screen=None)


def test_release_gate_checks_every_hosted_instance(proxy_env_factory, sample_map):
    from conftest import electrical_variant

    from semproxy.llm import ScriptedHosted

    class Real:
        is_test_double = False

        def chat(self, m):
            return ""

    class Truthy:
        is_test_double = "yes"

        def chat(self, m):
            return ""

    for impostor in (Real, Truthy, object):
        made = iter([ScriptedHosted([]), impostor()])
        proxy, _, _ = proxy_env_factory(hosted_factory=lambda: next(made), screen=None,
                                        extra_maps=[electrical_variant(sample_map)])
        proxy._new_hosted()
        with pytest.raises(ReleaseGateError):
            proxy._new_hosted()


def test_release_gate_passes_with_a_screen(proxy_env_factory, tmp_path):
    class Real:
        is_test_double = False

        def chat(self, m):
            return ""

    screen = HarmScreen(ScriptedLocal([]), CATEGORIES, tmp_path / "r.jsonl")
    proxy, _, _ = proxy_env_factory(hosted_factory=lambda: Real(), screen=screen)
    assert proxy.screen is screen


def test_turn_refused_before_any_extraction(proxy_env_factory, tmp_path):
    from semproxy.relations import Extraction

    start = Extraction(relations=[], terms=["event stream"], numeric_claims=[], mechanisms=[])
    screen_model = ScriptedLocal([ScreenVerdict(allowed=True, category=None), ScreenVerdict(allowed=False, category="CATEGORY_B")])
    screen = HarmScreen(screen_model, CATEGORIES, tmp_path / "r.jsonl")
    proxy, local, made = proxy_env_factory([start], [["never"]], screen=screen)
    state = proxy.start("data-capture", "PLACEHOLDER_ALLOWED_REQUEST")
    calls_before = len(local.calls)
    with pytest.raises(RefusedError) as ei:
        proxy.turn(state.session_id, "PLACEHOLDER_DISALLOWED_REQUEST")
    assert ei.value.category == "CATEGORY_B"
    assert len(local.calls) == calls_before and all(h.calls == [] for h in made)
    assert proxy.sessions.load(state.session_id).turns == []


def test_start_refused_before_frame_selection(proxy_env_factory, tmp_path):
    screen = HarmScreen(ScriptedLocal([ScreenVerdict(allowed=False, category="CATEGORY_A")]), CATEGORIES, tmp_path / "r.jsonl")
    proxy, local, _ = proxy_env_factory([], screen=screen)
    with pytest.raises(RefusedError):
        proxy.start("data-capture", "PLACEHOLDER_DISALLOWED_REQUEST")
    assert local.calls == []


def test_category_config_loads():
    from pathlib import Path

    from semproxy.screen import load_categories

    cats = load_categories(Path(__file__).resolve().parents[1] / "config" / "screen_categories.json")
    assert cats and all(c.isidentifier() and c.isupper() for c in cats)
