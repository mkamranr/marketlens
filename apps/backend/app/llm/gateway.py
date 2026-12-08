"""LLM gateway: task -> (provider, model) routing, retries, fallback and structured-output validation.

Agents call `LLMGateway(db).structured(task, system, user, Schema)` and never talk to a provider directly.
Routing lives in system_settings["agent_routing"], editable from the Settings page.
"""

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.llm.clients import (LLMClient, LLMError, MockLLMClient, OllamaClient, OpenAICompatibleClient,
                             RetryableLLMError)
from app.llm.secrets import resolve_api_key
from app.models import LLMProvider, SystemSetting

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

ROUTING_KEY = "agent_routing"
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_MAX_RETRIES = 2


@dataclass
class StructuredResult:
    output: BaseModel
    provider_id: str
    provider_type: str
    model: str
    attempts: int
    usage: dict = field(default_factory=dict)
    latency_ms: int = 0


THINKING = {"on": True, "off": False}  # "default" (or unset) sends nothing and leaves the model's default


def build_client(p: LLMProvider, transport: httpx.BaseTransport | None = None) -> LLMClient:
    if p.provider_type == "mock":
        return MockLLMClient()
    if not p.base_url:
        raise LLMError(f"provider '{p.id}' has no base URL")
    thinking = THINKING.get((p.configuration_json or {}).get("thinking"))
    if p.provider_type == "openai_compatible":
        return OpenAICompatibleClient(p.base_url, resolve_api_key(p.encrypted_api_key, p.credential_reference), transport,
                                      thinking)
    if p.provider_type == "ollama":
        return OllamaClient(p.base_url, transport, thinking)
    raise LLMError(f"unknown provider type '{p.provider_type}'")


_slots: dict[str, tuple[int, threading.BoundedSemaphore]] = {}
_slots_lock = threading.Lock()


def _slot(provider_id: str, limit: int) -> threading.BoundedSemaphore | None:
    """Per-provider cap on simultaneous requests (0 = unlimited), shared by all research runs in this process."""
    if limit <= 0:
        return None
    with _slots_lock:
        if provider_id not in _slots or _slots[provider_id][0] != limit:
            _slots[provider_id] = (limit, threading.BoundedSemaphore(limit))
        return _slots[provider_id][1]


def get_routing(db: Session) -> dict:
    row = db.get(SystemSetting, ROUTING_KEY)
    return dict(row.value_json) if row else {}


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    return t.strip()


class LLMGateway:
    def __init__(self, db: Session, transport: httpx.BaseTransport | None = None):
        self.db = db
        self.transport = transport  # injectable for tests

    def route(self, task: str) -> list[tuple[str, str]]:
        """Ordered (provider_id, model) candidates for a task: primary, then optional fallback."""
        r = get_routing(self.db).get(task)
        if not r or not r.get("provider") or not r.get("model"):
            raise LLMError(f"no model is assigned to task '{task}' (Settings > Agents)")
        out = [(r["provider"], r["model"])]
        if (fb := r.get("fallback")) and fb.get("provider") and fb.get("model"):
            out.append((fb["provider"], fb["model"]))
        return out

    def structured(self, task: str, system: str, user: str, schema: type[T]) -> StructuredResult:
        errors = []
        for provider_id, model in self.route(task):
            provider = self.db.get(LLMProvider, provider_id)
            if provider is None or not provider.enabled:
                errors.append(f"{provider_id}: provider missing or disabled")
                continue
            try:
                return self._call(provider, model, task, system, user, schema)
            except LLMError as e:
                log.warning("llm call failed", extra={"extra_fields": {"task": task, "provider": provider_id,
                                                                          "model": model, "error": str(e)}})
                errors.append(f"{provider_id}/{model}: {e}")
        raise LLMError("; ".join(errors) or "no provider available")

    def _call(self, provider: LLMProvider, model: str, task: str, system: str, user: str,
              schema: type[T]) -> StructuredResult:
        cfg = provider.configuration_json or {}
        timeout = float(cfg.get("timeout_s", DEFAULT_TIMEOUT_S))
        max_retries = int(cfg.get("max_retries", DEFAULT_MAX_RETRIES))
        client = build_client(provider, self.transport)
        json_schema = schema.model_json_schema()
        messages = [
            {"role": "system", "content": f"{system}\n\nRespond with a single JSON object matching this JSON schema:\n"
                                          f"{json.dumps(json_schema)}"},
            {"role": "user", "content": user},
        ]
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        last_error = "unknown error"
        slot = _slot(provider.id, int(cfg.get("max_concurrent") or 0))
        for attempt in range(1, max_retries + 2):
            try:
                if slot:  # waiting for a free slot does not count against the request timeout
                    with slot:
                        res = client.chat(model, messages, json_schema, timeout)
                else:
                    res = client.chat(model, messages, json_schema, timeout)
            except RetryableLLMError as e:
                last_error = str(e)
                time.sleep(min(2 ** (attempt - 1), 8) if provider.provider_type != "mock" else 0)
                continue
            for k in usage:
                usage[k] += res.usage.get(k) or 0
            try:
                output = schema.model_validate_json(_strip_fences(res.text))
            except ValidationError as e:
                last_error = f"output failed schema validation: {e.error_count()} error(s)"
                messages += [{"role": "assistant", "content": res.text[:4000]},
                             {"role": "user", "content": "Your previous reply was not valid for the schema: "
                                                         f"{e.errors(include_url=False)[:5]}. Reply again with only the corrected JSON object."}]
                continue
            log.info("llm call", extra={"extra_fields": {"task": task, "provider": provider.id, "model": res.model,
                                                         "attempt": attempt, "latency_ms": res.latency_ms, **usage}})
            return StructuredResult(output=output, provider_id=provider.id, provider_type=provider.provider_type,
                                    model=res.model, attempts=attempt, usage=usage, latency_ms=res.latency_ms)
        raise LLMError(f"gave up after {max_retries + 1} attempts: {last_error}")
