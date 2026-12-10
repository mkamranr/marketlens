import os

import pytest

# Must be set before app modules read settings. Tests never touch external services.
os.environ["REDIS_URL"] = ""
os.environ["ADMIN_API_TOKEN"] = "test-admin-token"
os.environ["MARKETLENS_SECRET_KEY"] = "test-secret-key"
os.environ["MARKET_SYNC_INTERVAL_MINUTES"] = "0"
ADMIN = {"Authorization": "Bearer test-admin-token"}
os.environ["SCHEDULER_ENABLED"] = "false"
PASSWORD = "correct-horse-battery"
USERS = {"admin@test.local": "admin", "analyst@test.local": "analyst", "standard@test.local": "standard",
         "readonly@test.local": "readonly"}


@pytest.fixture(scope="session")
def db_url(tmp_path_factory):
    return f"sqlite:///{tmp_path_factory.mktemp('db') / 'test.db'}"


@pytest.fixture(scope="session")
def client(db_url, tmp_path_factory):
    os.environ["DATABASE_URL"] = db_url
    os.environ["NEWS_BUNDLE_DIR"] = str(tmp_path_factory.mktemp("bundles"))
    from app.core.cache import get_cache
    from app.core.config import get_settings
    from app.db.session import Base, get_engine, get_session_factory

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_cache.cache_clear()

    import app.models  # noqa: F401
    from app.scripts.seed import seed

    Base.metadata.create_all(get_engine())
    with get_session_factory()() as db:
        seed(db, backfill=False)  # history is backfilled lazily on first access

    from fastapi.testclient import TestClient
    from app.main import app

    from app.services import auth

    with get_session_factory()() as db:
        for email, role in USERS.items():
            auth.create_user(db, email, role.title(), role, PASSWORD, "tests", must_change_password=False)

    with TestClient(app) as c:
        # Shared client is signed in as an analyst; admin endpoints use the ADMIN bearer token.
        assert c.post("/api/v1/auth/login", json={"email": "analyst@test.local", "password": PASSWORD}).status_code == 200
        yield c


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Provider HTTP fails like an unreachable host unless a test injects its own MockTransport."""
    import httpx

    from app.providers import http as phttp

    def refuse(request):
        raise httpx.ConnectError("network access is disabled in tests", request=request)

    monkeypatch.setattr(phttp, "client_factory", lambda **kw: httpx.Client(transport=httpx.MockTransport(refuse), **kw))


@pytest.fixture
def instrument_id(client):
    def lookup(symbol: str) -> str:
        res = client.get("/api/v1/instruments/search", params={"q": symbol}).json()
        return next(i["id"] for i in res if i["symbol"] == symbol)
    return lookup


@pytest.fixture
def db(client):
    from app.db.session import get_session_factory

    with get_session_factory()() as session:
        yield session
