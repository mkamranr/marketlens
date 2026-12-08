import json

import httpx
import pytest
from pydantic import BaseModel

from app.llm.clients import LLMError, OllamaClient
from app.llm.gateway import ROUTING_KEY, LLMGateway
from app.llm.secrets import encrypt
from app.models import LLMProvider, SystemSetting


class Answer(BaseModel):
    verdict: str
    score: float


def _provider(db, pid, ptype="openai_compatible", **kw):
    p = db.get(LLMProvider, pid) or LLMProvider(id=pid, name=pid, provider_type=ptype)
    p.provider_type, p.base_url, p.enabled = ptype, kw.get("base_url", "http://llm.test/v1"), kw.get("enabled", True)
    p.configuration_json = {"max_retries": kw.get("max_retries", 1), "timeout_s": 5}
    p.encrypted_api_key = kw.get("encrypted_api_key")
    db.merge(p)
    db.commit()


def _route(db, task, provider, model, fallback=None):
    row = db.get(SystemSetting, ROUTING_KEY)
    routing = dict(row.value_json)
    routing[task] = {"provider": provider, "model": model, "enabled": True, **({"fallback": fallback} if fallback else {})}
    row.value_json = routing
    db.commit()


def _chat(content, status=200):
    return httpx.Response(status, json={"model": "m1", "choices": [{"message": {"content": content}}],
                                        "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


def test_valid_structured_output_and_auth_header(db):
    seen = {}

    def handler(req: httpx.Request):
        seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return _chat('{"verdict": "ok", "score": 0.5}')

    _provider(db, "t-openai", encrypted_api_key=encrypt("sk-test-123"))
    _route(db, "t1", "t-openai", "m1")
    res = LLMGateway(db, httpx.MockTransport(handler)).structured("t1", "sys", "user", Answer)
    assert res.output == Answer(verdict="ok", score=0.5) and res.attempts == 1
    assert seen["auth"] == "Bearer sk-test-123"
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert res.usage == {"prompt_tokens": 10, "completion_tokens": 5}


def test_invalid_output_is_retried_with_feedback(db):
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        return _chat("not json" if len(calls) == 1 else '```json\n{"verdict": "fixed", "score": 1}\n```')

    _provider(db, "t-openai")
    _route(db, "t2", "t-openai", "m1")
    res = LLMGateway(db, httpx.MockTransport(handler)).structured("t2", "s", "u", Answer)
    assert res.output.verdict == "fixed" and res.attempts == 2
    assert "not valid for the schema" in calls[1]["messages"][-1]["content"]


def test_json_schema_unsupported_falls_back_to_json_object(db):
    formats = []

    def handler(req):
        body = json.loads(req.content)
        formats.append(body["response_format"]["type"])
        return httpx.Response(400, text="unsupported") if body["response_format"]["type"] == "json_schema" \
            else _chat('{"verdict": "x", "score": 2}')

    _provider(db, "t-openai")
    _route(db, "t3", "t-openai", "m1")
    assert LLMGateway(db, httpx.MockTransport(handler)).structured("t3", "s", "u", Answer).output.verdict == "x"
    assert formats == ["json_schema", "json_object"]


def test_server_errors_exhaust_retries_then_use_fallback(db, monkeypatch):
    monkeypatch.setattr("app.llm.gateway.time.sleep", lambda s: None)

    def handler(req):
        if req.url.host == "down.test":
            return httpx.Response(503)
        return _chat('{"verdict": "fallback", "score": 0}')

    _provider(db, "t-down", base_url="http://down.test/v1")
    _provider(db, "t-up", base_url="http://up.test/v1")
    _route(db, "t4", "t-down", "m1", fallback={"provider": "t-up", "model": "m2"})
    res = LLMGateway(db, httpx.MockTransport(handler)).structured("t4", "s", "u", Answer)
    assert res.provider_id == "t-up" and res.output.verdict == "fallback"


def test_unrouted_task_and_disabled_provider_raise(db):
    with pytest.raises(LLMError, match="no model is assigned"):
        LLMGateway(db).structured("unknown-task", "s", "u", Answer)
    _provider(db, "t-off", enabled=False)
    _route(db, "t5", "t-off", "m1")
    with pytest.raises(LLMError, match="disabled"):
        LLMGateway(db).structured("t5", "s", "u", Answer)


def test_ollama_client_sends_schema_as_format():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"model": "llama", "message": {"content": '{"a": 1}'},
                                         "prompt_eval_count": 7, "eval_count": 3})

    res = OllamaClient("http://ollama.test", httpx.MockTransport(handler)).chat(
        "llama", [{"role": "user", "content": "x"}], {"type": "object"}, 5)
    assert seen["format"] == {"type": "object"} and seen["stream"] is False
    assert res.text == '{"a": 1}' and res.usage == {"prompt_tokens": 7, "completion_tokens": 3}


def _configure(db, pid, **cfg):
    p = db.get(LLMProvider, pid)
    p.configuration_json = {**p.configuration_json, **cfg}
    db.commit()


def test_thinking_switch_is_sent_only_when_set(db):
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return _chat('{"verdict": "ok", "score": 1}')

    _provider(db, "t-think")
    _route(db, "t6", "t-think", "m1")
    gw = LLMGateway(db, httpx.MockTransport(handler))
    gw.structured("t6", "s", "u", Answer)
    _configure(db, "t-think", thinking="off")
    gw.structured("t6", "s", "u", Answer)
    _configure(db, "t-think", thinking="on")
    gw.structured("t6", "s", "u", Answer)
    assert "chat_template_kwargs" not in bodies[0]
    assert [b["chat_template_kwargs"] for b in bodies[1:]] == [{"enable_thinking": False}, {"enable_thinking": True}]

    seen = {}
    OllamaClient("http://ollama.test", httpx.MockTransport(lambda r: seen.update(json.loads(r.content)) or httpx.Response(
        200, json={"message": {"content": "{}"}})), thinking=False).chat("m", [{"role": "user", "content": "x"}], {}, 5)
    assert seen["think"] is False


def test_read_timeout_is_not_retried(db):
    calls = []

    def handler(req):
        calls.append(req)
        raise httpx.ReadTimeout("slow", request=req)

    _provider(db, "t-slow", max_retries=2)
    _route(db, "t7", "t-slow", "m1")
    with pytest.raises(LLMError, match="no response within 5 s"):
        LLMGateway(db, httpx.MockTransport(handler)).structured("t7", "s", "u", Answer)
    assert len(calls) == 1


def test_max_concurrent_caps_simultaneous_requests(db):
    import threading
    import time

    from app.db.session import get_session_factory

    active, peak, lock = [0], [0], threading.Lock()

    def handler(req):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1
        return _chat('{"verdict": "ok", "score": 1}')

    _provider(db, "t-gpu")
    _configure(db, "t-gpu", max_concurrent=1)
    _route(db, "t8", "t-gpu", "m1")

    def call():
        with get_session_factory()() as s:
            LLMGateway(s, httpx.MockTransport(handler)).structured("t8", "s", "u", Answer)

    threads = [threading.Thread(target=call) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak[0] == 1


def test_provider_config_validation(client):
    admin = {"Authorization": "Bearer test-admin-token"}
    ok = client.patch("/api/v1/admin/providers/mock", headers=admin,
                      json={"configuration": {"timeout_s": 300, "thinking": "off", "max_concurrent": 2, "junk": 1}})
    assert ok.status_code == 200 and ok.json()["configuration"] == {"timeout_s": 300, "thinking": "off", "max_concurrent": 2}
    assert client.patch("/api/v1/admin/providers/mock", headers=admin,
                        json={"configuration": {"thinking": "maybe"}}).status_code == 422
    client.patch("/api/v1/admin/providers/mock", headers=admin, json={"configuration": {}})
