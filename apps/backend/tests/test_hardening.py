"""Security headers, cross-site request refusal and the Prometheus endpoint."""

import pytest

from tests.conftest import PASSWORD


def test_security_headers(client):
    r = client.get("/api/v1/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["content-security-policy"].startswith("default-src 'none'")
    assert r.headers["cache-control"] == "no-store"
    assert "content-security-policy" not in client.get("/docs").headers  # Swagger UI needs its CDN assets


def test_cross_site_writes_refused(client, instrument_id):
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app)
    body = {"email": "standard@test.local", "password": PASSWORD}
    assert c.post("/api/v1/auth/login", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/v1/auth/login", json=body, headers={"Origin": "http://testserver"}).status_code == 200  # same site
    r = c.post("/api/v1/watchlists", json={"name": "x"}, headers={"Origin": "http://localhost:5173"})  # allowed origin
    assert r.status_code == 201
    assert c.get("/api/v1/watchlists", headers={"Origin": "https://evil.example"}).status_code == 200  # reads: CORS applies
    assert c.delete(f"/api/v1/watchlists/{r.json()['id']}", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.delete(f"/api/v1/watchlists/{r.json()['id']}").status_code == 204


@pytest.fixture
def metrics_token(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "metrics_token", "scrape-me")


def test_metrics_disabled_without_token(client):
    assert client.get("/metrics").status_code == 404


def test_metrics(client, metrics_token):
    from app.services import scheduler

    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    scheduler.run_job("cleanup")
    client.get("/api/v1/health")
    text = client.get("/metrics", headers={"Authorization": "Bearer scrape-me"}).text
    assert 'marketlens_http_requests_total{method="GET",route="/api/v1/health",status="200"}' in text
    assert "marketlens_http_request_seconds_bucket" in text
    assert "marketlens_research_queue_length" in text
    assert 'marketlens_job_last_success{job="cleanup"} 1.0' in text
    assert "# TYPE marketlens_research_runs gauge" in text
