"""Accounts, sessions, roles and user management."""

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ADMIN, PASSWORD


@pytest.fixture
def new_client(client):
    """A fresh, signed-out client (separate cookie jar) and a clean login-throttle state."""
    from app.main import app
    from app.services import auth

    auth._failures.clear()
    yield lambda: TestClient(app)
    auth._failures.clear()


def _login(c, email, password=PASSWORD):
    return c.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_sign_in_required_and_health_public(new_client, instrument_id):
    anon = new_client()
    assert anon.get("/api/v1/health").status_code == 200
    assert anon.get("/api/v1/instruments/search", params={"q": "AAPL"}).status_code == 401
    assert anon.get("/api/v1/auth/me").status_code == 401
    r = _login(anon, "READONLY@test.local ")  # email is case- and whitespace-insensitive
    assert r.status_code == 200 and r.json()["role"] == "readonly" and "password_hash" not in r.text
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert anon.get("/api/v1/auth/me").json()["email"] == "readonly@test.local"


def test_roles(new_client, instrument_id):
    iid = instrument_id("SPY")
    ro, std = new_client(), new_client()
    _login(ro, "readonly@test.local")
    _login(std, "standard@test.local")
    for c in (ro, std):
        assert c.get(f"/api/v1/instruments/{iid}/quote").status_code == 200
        assert c.post("/api/v1/research", json={"instrument_id": iid}).status_code == 403
        assert c.post(f"/api/v1/instruments/{iid}/forecasts", json={"horizons": ["5d"]}).status_code == 403
        assert c.get("/api/v1/admin/users").status_code == 403
    admin = new_client()
    _login(admin, "admin@test.local")
    assert admin.get("/api/v1/admin/users").status_code == 200  # admin session works without the token


def test_logout_and_refresh_rotate_tokens(new_client):
    c = new_client()
    _login(c, "standard@test.local")
    old = c.cookies.get("ml_session")
    r = c.post("/api/v1/auth/refresh")
    assert r.status_code == 200 and c.cookies.get("ml_session") != old
    stale = new_client()
    stale.cookies.set("ml_session", old)
    assert stale.get("/api/v1/auth/me").status_code == 401  # rotated token no longer works
    assert c.post("/api/v1/auth/logout").status_code == 204
    assert c.get("/api/v1/auth/me").status_code == 401


def test_failed_logins_are_throttled(new_client):
    c = new_client()
    for _ in range(5):
        assert _login(c, "standard@test.local", "wrong-password").status_code == 401
    assert _login(c, "standard@test.local").status_code == 429  # locked even with the right password
    assert _login(new_client(), "nobody@test.local", "x").status_code == 429  # same client address


def test_user_management(new_client, client):
    r = client.post("/api/v1/admin/users", headers=ADMIN,
                    json={"email": "New.User@test.local", "name": "New", "role": "standard", "password": "temporary-pass-1"})
    assert r.status_code == 201 and r.json()["email"] == "new.user@test.local" and r.json()["must_change_password"]
    uid = r.json()["id"]
    assert client.post("/api/v1/admin/users", headers=ADMIN, json={"email": "new.user@test.local",
                                                                    "password": "temporary-pass-1"}).status_code == 422
    assert client.post("/api/v1/admin/users", headers=ADMIN, json={"email": "x@test.local", "password": "short"}).status_code == 422

    u = new_client()
    assert _login(u, "new.user@test.local", "temporary-pass-1").status_code == 200
    assert u.post("/api/v1/auth/password", json={"current_password": "wrong", "new_password": "another-pass-2"}).status_code == 422
    assert u.post("/api/v1/auth/password", json={"current_password": "temporary-pass-1",
                                                 "new_password": "another-pass-2"}).status_code == 204
    assert u.get("/api/v1/auth/me").json()["must_change_password"] is False

    # Role change and deactivation sign the user out everywhere.
    assert client.patch(f"/api/v1/admin/users/{uid}", headers=ADMIN, json={"role": "analyst"}).json()["role"] == "analyst"
    assert u.get("/api/v1/auth/me").status_code == 401
    _login(u, "new.user@test.local", "another-pass-2")
    client.patch(f"/api/v1/admin/users/{uid}", headers=ADMIN, json={"active": False})
    assert u.get("/api/v1/auth/me").status_code == 401
    assert _login(u, "new.user@test.local", "another-pass-2").status_code == 401

    # The last active administrator cannot be removed.
    admin_id = next(x["id"] for x in client.get("/api/v1/admin/users", headers=ADMIN).json() if x["role"] == "admin")
    assert client.patch(f"/api/v1/admin/users/{admin_id}", headers=ADMIN, json={"role": "standard"}).status_code == 422
    assert client.patch(f"/api/v1/admin/users/{admin_id}", headers=ADMIN, json={"active": False}).status_code == 422
    audit = client.get("/api/v1/admin/audit-logs", headers=ADMIN).json()
    assert any(a["resource_type"] == "user" and a["action"] == "update" for a in (audit if isinstance(audit, list) else audit["items"]))


def test_bootstrap_admin_only_when_no_users(db, monkeypatch):
    from app.core.config import get_settings
    from app.models import User
    from app.services import auth

    monkeypatch.setattr(get_settings(), "initial_admin_email", "boot@test.local")
    monkeypatch.setattr(get_settings(), "initial_admin_password", "bootstrap-pass-1")
    auth.bootstrap_admin(db)  # users already exist: nothing happens
    assert db.query(User).filter(User.email == "boot@test.local").count() == 0


def test_research_records_creator(client, instrument_id, db):
    from app.models import ResearchRun, User

    run_id = client.post("/api/v1/research", json={"instrument_id": instrument_id("QQQ"), "mode": "quick",
                                                   "horizons": ["5d"]}).json()["id"]
    run = db.get(ResearchRun, run_id)
    assert db.get(User, run.created_by).email == "analyst@test.local"
