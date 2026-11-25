import json

import httpx
import pytest
from pydantic import BaseModel

from semproxy.llm import (
    LlamaCppClient,
    LocalModelError,
    Message,
    ScriptedHosted,
    ScriptedLocal,
)


class Out(BaseModel):
    x: int


def _reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_llamacpp_sends_schema_and_thinking_off():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        seen["path"] = req.url.path
        return _reply('{"x": 3}')

    c = LlamaCppClient(transport=httpx.MockTransport(handler))
    assert c.complete_json([Message(role="user", content="hi")], Out) == Out(x=3)
    assert seen["path"] == "/v1/chat/completions"
    assert seen["response_format"]["type"] == "json_schema"
    assert seen["response_format"]["json_schema"]["schema"] == Out.model_json_schema()
    assert seen["chat_template_kwargs"] == {"enable_thinking": False}
    assert seen["temperature"] == 0.2


def test_llamacpp_retries_once_then_raises():
    n = {"calls": 0}

    def handler(req):
        n["calls"] += 1
        return _reply("not json")

    with pytest.raises(LocalModelError):
        LlamaCppClient(transport=httpx.MockTransport(handler)).complete_json([Message(role="user", content="q")], Out)
    assert n["calls"] == 2


def test_llamacpp_retry_includes_validation_error_and_recovers():
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return _reply('{"x": "nope"}' if len(bodies) == 1 else '{"x": 5}')

    out = LlamaCppClient(transport=httpx.MockTransport(handler)).complete_json([Message(role="user", content="q")], Out)
    assert out == Out(x=5)
    assert [m["role"] for m in bodies[1]["messages"]] == ["user", "assistant", "user"]
    assert bodies[1]["messages"][1]["content"] == '{"x": "nope"}'
    assert "x" in bodies[1]["messages"][-1]["content"]


def test_llamacpp_http_error_retried_then_raises():
    n = {"calls": 0}

    def handler(req):
        n["calls"] += 1
        return httpx.Response(500, text="boom")

    with pytest.raises(LocalModelError):
        LlamaCppClient(transport=httpx.MockTransport(handler)).complete_text([Message(role="user", content="q")])
    assert n["calls"] == 2


def test_llamacpp_complete_text_and_malformed_reply():
    replies = iter([_reply("hello"), httpx.Response(200, json={"oops": 1}), httpx.Response(200, json={})])
    c = LlamaCppClient(transport=httpx.MockTransport(lambda req: next(replies)))
    assert c.complete_text([Message(role="user", content="q")]) == "hello"
    with pytest.raises(LocalModelError):
        c.complete_text([Message(role="user", content="q")])


def test_scripted_doubles():
    loc = ScriptedLocal([Out(x=1), '{"x": 2}'])
    assert loc.complete_json([], Out).x == 1 and loc.complete_json([], Out).x == 2
    with pytest.raises(AssertionError):
        loc.complete_text([])
    assert ScriptedHosted(["a"]).is_test_double is True


def test_scripted_local_records_calls_and_checks_types():
    class Other(BaseModel):
        y: int

    loc = ScriptedLocal([Other(y=1), "text", Out(x=1)])
    msgs = [Message(role="user", content="q")]
    with pytest.raises(AssertionError):
        loc.complete_json(msgs, Out)
    assert loc.complete_text(msgs) == "text"
    with pytest.raises(AssertionError):
        loc.complete_text(msgs)
    assert loc.calls == [msgs, msgs, msgs]


def test_scripted_hosted_pops_and_records():
    h = ScriptedHosted(["one", "two"])
    assert h.chat([Message(role="user", content="a")]) == "one"
    assert h.chat([]) == "two"
    assert len(h.calls) == 2
    with pytest.raises(AssertionError):
        h.chat([])
