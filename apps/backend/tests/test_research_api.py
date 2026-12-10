from sqlalchemy import select

from app.graphs.research import STEPS
from app.models import LLMProvider

ADMIN = {"Authorization": "Bearer test-admin-token"}


def _start(client, iid, **kw):
    return client.post("/api/v1/research", json={"instrument_id": iid, **kw}, headers=kw.pop("headers", {}))


def test_research_run_end_to_end(client, instrument_id):
    iid = instrument_id("NVDA")
    r = _start(client, iid, horizons=["5d", "30d"])
    assert r.status_code == 202
    run_id = r.json()["id"]
    # TestClient runs background tasks before returning, so the run is finished here.
    assert client.get(f"/api/v1/research/{run_id}").json()["status"] == "completed"

    progress = client.get(f"/api/v1/research/{run_id}/progress").json()
    expected = {n: "completed" for n, _, _ in STEPS}
    expected["event_study"] = "skipped"  # needs the SEC contact, which tests never configure
    expected["onchain_analysis"] = "skipped"  # crypto only
    assert {s["name"]: s["status"] for s in progress["steps"]} == expected
    assert ["synthesis", "report"] in progress["edges"]
    tech = next(s for s in progress["steps"] if s["name"] == "technical_analysis")
    assert tech["provider_id"] == "mock" and tech["duration_s"] is not None

    report = client.get(f"/api/v1/research/{run_id}/report").json()
    assert report["instrument"]["symbol"] == "NVDA" and report["validation"]["passed"]
    assert report["technical"]["calculated"]["indicators"]["rsi14"] is not None
    assert report["news"]["analysis"]["items"]
    assert any("mock LLM" in w for w in report["warnings"])
    fc = report["forecasts"]
    assert fc["status"] == "completed"
    assert {f["horizon"] for f in fc["forecasts"] if f["is_primary"]} == {"5d", "30d"}
    assert all(0 <= f["probability_positive"] <= 1 for f in fc["forecasts"])
    assert any(c["check"] == "Forecasts match requested horizons" and c["ok"] for c in report["validation"]["checks"])
    assert "not investment advice" in report["disclaimer"]
    # Phase 4: rule-based outlook per horizon; demo prices mean low evidence quality, so the label is withheld.
    assert [o["horizon"] for o in report["outlooks"]] == ["5d", "30d"]
    assert all(o["label"] == "insufficient_evidence" and "synthetic" in o["withheld_reason"] for o in report["outlooks"])
    assert report["schema_version"] == 2 and report["findings"] and report["invalidation"]
    assert report["risk"]["metrics"]["volatility_20d"] > 0
    assert set(report["historical_patterns"]["by_horizon"]) == {"5d", "30d"}
    assert report["fundamentals"]["data"]["available"] is False  # Alpha Vantage not configured in tests
    assert report["contrarian"]["status"] == "completed" and report["summary"]["narrative"]["executive_summary"]
    assert all(c["severity"] in ("critical", "warning") for c in report["validation"]["checks"])

    evidence = client.get(f"/api/v1/research/{run_id}/evidence").json()
    news_ev = [e for e in evidence if e["source_type"] == "news"]
    assert news_ev and all(e["source"]["url"] and e["source"]["published_at"] for e in news_ev)
    assert {"news", "calculation"} <= {e["source_type"] for e in evidence}

    agents = client.get(f"/api/v1/research/{run_id}/agents").json()
    assert agents[0]["agent_name"] == "validate_request"

    runs = client.get("/api/v1/research", params={"instrument_id": iid}).json()
    assert runs[0]["id"] == run_id and runs[0]["symbol"] == "NVDA"
    assert client.post(f"/api/v1/research/{run_id}/retry").status_code == 409


def test_idempotency_and_validation(client, instrument_id):
    iid = instrument_id("AAPL")
    first = client.post("/api/v1/research", json={"instrument_id": iid}, headers={"Idempotency-Key": "k-1"})
    again = client.post("/api/v1/research", json={"instrument_id": iid}, headers={"Idempotency-Key": "k-1"})
    assert first.status_code == 202 and again.status_code == 200 and first.json()["id"] == again.json()["id"]
    assert _start(client, iid, horizons=["7y"]).status_code == 422
    assert _start(client, "missing").status_code == 422
    assert _start(client, iid, mode="deep").status_code == 422
    assert client.get("/api/v1/research/nope/report").status_code == 404


def test_failing_agent_makes_run_partial_not_successful(client, instrument_id, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr("app.agents.technical.run", boom)
    run_id = _start(client, instrument_id("MSFT")).json()["id"]
    run = client.get(f"/api/v1/research/{run_id}").json()
    assert run["status"] == "partial"
    steps = {s["name"]: s for s in client.get(f"/api/v1/research/{run_id}/progress").json()["steps"]}
    assert steps["technical_analysis"]["status"] == "failed"
    assert "provider exploded" in steps["technical_analysis"]["error"]
    report = client.get(f"/api/v1/research/{run_id}/report").json()
    assert report["agents"]["technical_analysis"] == "failed"
    # The LLM explanation is optional evidence (the trend is computed in code), so its failure is a warning.
    check = next(c for c in report["validation"]["checks"] if c["check"] == "Analyzing technical indicators completed")
    assert not check["ok"] and check["severity"] == "warning"
    assert any("failed" in w for w in report["warnings"])
    retry = client.post(f"/api/v1/research/{run_id}/retry")
    assert retry.status_code == 202 and retry.json()["id"] != run_id


def test_disabled_agent_is_skipped(client, instrument_id):
    assert client.patch("/api/v1/admin/agents/news_analysis", json={"enabled": False}, headers=ADMIN).status_code == 200
    try:
        run_id = _start(client, instrument_id("TSLA")).json()["id"]
        steps = {s["name"]: s["status"] for s in client.get(f"/api/v1/research/{run_id}/progress").json()["steps"]}
        assert steps["news_analysis"] == "skipped"
        assert client.get(f"/api/v1/research/{run_id}").json()["status"] == "completed"
    finally:
        client.patch("/api/v1/admin/agents/news_analysis", json={"enabled": True}, headers=ADMIN)


def test_instrument_news_endpoint(client, instrument_id):
    iid = instrument_id("NVDA")
    items = client.get(f"/api/v1/instruments/{iid}/news").json()
    assert items and all(i["published_at"] and i["trust_tier"] for i in items)
    assert client.get("/api/v1/instruments/nope/news").status_code == 404


# ---------------------------------------------------------------- admin

def test_admin_requires_admin_session_or_token(client, monkeypatch):
    assert client.get("/api/v1/admin/providers").status_code == 403  # signed in, but as an analyst
    assert client.get("/api/v1/admin/providers", headers={"Authorization": "Bearer wrong"}).status_code == 401
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "admin_api_token", None)  # token unset: bearer access disabled
    assert client.get("/api/v1/admin/providers", headers=ADMIN).status_code == 401


def test_admin_provider_lifecycle_never_leaks_keys(client, db):
    body = {"id": "my-vllm", "name": "My vLLM", "provider_type": "openai_compatible",
            "base_url": "http://127.0.0.1:9/v1", "api_key": "sk-super-secret", "enabled": True}
    r = client.post("/api/v1/admin/providers", json=body, headers=ADMIN)
    assert r.status_code == 201
    assert "sk-super-secret" not in r.text and r.json()["has_api_key"] and r.json()["api_key_source"] == "encrypted"
    listing = client.get("/api/v1/admin/providers", headers=ADMIN)
    assert "sk-super-secret" not in listing.text and "encrypted_api_key" not in listing.text
    stored = db.get(LLMProvider, "my-vllm").encrypted_api_key
    assert stored and "sk-super-secret" not in stored

    assert client.post("/api/v1/admin/providers", json=body, headers=ADMIN).status_code == 422  # duplicate id
    assert client.post("/api/v1/admin/providers", json={**body, "id": "bad", "base_url": "file:///etc"},
                       headers=ADMIN).status_code == 422
    r = client.patch("/api/v1/admin/providers/my-vllm", json={"api_key": ""}, headers=ADMIN)
    assert r.json()["has_api_key"] is False

    test = client.post("/api/v1/admin/providers/my-vllm/test", headers=ADMIN).json()
    assert test["ok"] is False and test["error"]  # unreachable host: reported, not raised
    mock = client.post("/api/v1/admin/providers/mock/test", headers=ADMIN).json()
    assert mock["ok"] and mock["models"] == ["mock-structured"]

    assert client.patch("/api/v1/admin/agents/technical_analysis", json={"provider": "nope", "model": "x"},
                        headers=ADMIN).status_code == 422
    agent = client.patch("/api/v1/admin/agents/technical_analysis", json={"provider": "mock", "model": "mock-structured"},
                         headers=ADMIN).json()
    assert agent["provider"] == "mock"

    logs = client.get("/api/v1/admin/audit-logs", headers=ADMIN)
    assert "sk-super-secret" not in logs.text
    actions = {(l["action"], l["resource_type"]) for l in logs.json()}
    assert {("create", "llm_provider"), ("update", "llm_provider"), ("update", "agent")} <= actions


def test_admin_health_and_news_sync(client):
    health = client.get("/api/v1/admin/system/health", headers=ADMIN).json()
    assert health["database"] and any(p["id"] == "mock" for p in health["llm_providers"])
    assert any(f["agent"] == "technical_analysis" for f in health["recent_agent_failures"])
    sync = client.post("/api/v1/admin/news/sync", headers=ADMIN).json()
    assert sync["mock-news"]["status"] == "ok"
    sources = client.get("/api/v1/admin/news/sources", headers=ADMIN).json()
    assert {s["id"] for s in sources} >= {"mock-news", "news-bundles"}


def test_workflow_chart_edges_match_graph():
    """The edges drawn in the UI flowchart are exactly the graph's normal-path edges."""
    from app.graphs.research import EDGES, PARALLEL_AFTER_MARKET, build_graph

    b = build_graph().builder
    real = {e for e in b.edges if "__" not in e[0] + e[1]}
    for sources, target in b.waiting_edges:
        real |= {(s, target) for s in sources}
    assert set(b.branches) == {"validate_request", "market_data"}  # conditional: on failure jump to the report
    real |= {("validate_request", "market_data")} | {("market_data", n) for n in PARALLEL_AFTER_MARKET}
    assert real == set(EDGES)
    assert {n for e in EDGES for n in e} == {n for n, _, _ in STEPS}
