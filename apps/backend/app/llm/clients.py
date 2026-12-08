"""LLM backend clients. Each returns raw text; the gateway validates it against a schema.

- OpenAICompatibleClient: vLLM, OpenRouter and any server implementing /v1/chat/completions.
- OllamaClient: Ollama's native /api/chat (supports JSON-schema constrained output via `format`).
- MockLLMClient: deterministic, offline, clearly labelled demo output for development and tests.
"""

import json
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx


class LLMError(Exception):
    """Raised for provider failures. Messages never contain credentials."""


class RetryableLLMError(LLMError):
    pass


def _transport_error(e: httpx.TransportError, timeout: float) -> LLMError:
    # A read timeout means the model is still generating: retrying repeats the same slow generation, so give up.
    if isinstance(e, httpx.ReadTimeout):
        return LLMError(f"no response within {timeout:.0f} s (raise the provider timeout, or turn thinking off)")
    return RetryableLLMError(f"connection failed: {type(e).__name__}")


@dataclass
class LLMResult:
    text: str
    model: str
    latency_ms: int
    usage: dict = field(default_factory=dict)


class LLMClient(Protocol):
    def chat(self, model: str, messages: list[dict], schema: dict, timeout: float) -> LLMResult: ...

    def list_models(self, timeout: float) -> list[str]: ...


def _raise_for_status(r: httpx.Response) -> None:
    if r.status_code == 429 or r.status_code >= 500:
        raise RetryableLLMError(f"provider returned HTTP {r.status_code}")
    if r.status_code >= 400:
        raise LLMError(f"provider returned HTTP {r.status_code}: {r.text[:300]}")


class OpenAICompatibleClient:
    def __init__(self, base_url: str, api_key: str | None = None, transport: httpx.BaseTransport | None = None,
                 thinking: bool | None = None):
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(base_url=base_url.rstrip("/") + "/", headers=headers, transport=transport)
        self.thinking = thinking  # None = model default

    def _post(self, body: dict, timeout: float) -> httpx.Response:
        try:
            return self._http.post("chat/completions", json=body, timeout=timeout)
        except httpx.TransportError as e:
            raise _transport_error(e, timeout) from e

    def chat(self, model: str, messages: list[dict], schema: dict, timeout: float) -> LLMResult:
        body = {"model": model, "messages": messages, "temperature": 0,
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": schema.get("title", "output"), "schema": schema}}}
        if self.thinking is not None:  # vLLM / SGLang chat templates of hybrid reasoning models (e.g. Qwen3)
            body["chat_template_kwargs"] = {"enable_thinking": self.thinking}
        start = time.perf_counter()
        r = self._post(body, timeout)
        if r.status_code == 400:  # server without json_schema support: fall back to plain JSON mode
            body["response_format"] = {"type": "json_object"}
            r = self._post(body, timeout)
        _raise_for_status(r)
        data = r.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError("unexpected response shape from provider") from e
        usage = data.get("usage") or {}
        return LLMResult(text=text, model=data.get("model", model), latency_ms=int((time.perf_counter() - start) * 1000),
                         usage={"prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens")})

    def list_models(self, timeout: float) -> list[str]:
        try:
            r = self._http.get("models", timeout=timeout)
        except httpx.TransportError as e:
            raise LLMError(f"connection failed: {type(e).__name__}") from e
        _raise_for_status(r)
        return sorted(m["id"] for m in r.json().get("data", []))


class OllamaClient:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None, thinking: bool | None = None):
        self._http = httpx.Client(base_url=base_url.rstrip("/") + "/", transport=transport)
        self.thinking = thinking  # None = model default

    def chat(self, model: str, messages: list[dict], schema: dict, timeout: float) -> LLMResult:
        body = {"model": model, "messages": messages, "stream": False, "format": schema, "options": {"temperature": 0}}
        if self.thinking is not None:
            body["think"] = self.thinking
        start = time.perf_counter()
        try:
            r = self._http.post("api/chat", json=body, timeout=timeout)
        except httpx.TransportError as e:
            raise _transport_error(e, timeout) from e
        _raise_for_status(r)
        data = r.json()
        return LLMResult(text=(data.get("message") or {}).get("content", ""), model=data.get("model", model),
                         latency_ms=int((time.perf_counter() - start) * 1000),
                         usage={"prompt_tokens": data.get("prompt_eval_count"), "completion_tokens": data.get("eval_count")})

    def list_models(self, timeout: float) -> list[str]:
        try:
            r = self._http.get("api/tags", timeout=timeout)
        except httpx.TransportError as e:
            raise LLMError(f"connection failed: {type(e).__name__}") from e
        _raise_for_status(r)
        return sorted(m["name"] for m in r.json().get("models", []))


class MockLLMClient:
    """Answers from the <facts> JSON embedded in the prompt. Output is labelled as mock in every report."""

    def chat(self, model: str, messages: list[dict], schema: dict, timeout: float) -> LLMResult:
        from app.llm.mock_responses import respond  # local import: only the mock needs agent knowledge

        user = messages[-1]["content"]
        facts = json.loads(user.split("<facts>", 1)[1].split("</facts>", 1)[0]) if "<facts>" in user else {}
        return LLMResult(text=json.dumps(respond(schema.get("title", ""), facts)), model=model, latency_ms=0,
                         usage={"prompt_tokens": 0, "completion_tokens": 0})

    def list_models(self, timeout: float) -> list[str]:
        return ["mock-structured"]
