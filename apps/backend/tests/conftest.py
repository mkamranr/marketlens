import os

import pytest

# Must be set before app modules read settings. Tests never touch external services.
os.environ["REDIS_URL"] = ""


@pytest.fixture(scope="session")
def db_url(tmp_path_factory):
    return f"sqlite:///{tmp_path_factory.mktemp('db') / 'test.db'}"


@pytest.fixture(scope="session")
def client(db_url):
    os.environ["DATABASE_URL"] = db_url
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

    with TestClient(app) as c:
        yield c


@pytest.fixture
def instrument_id(client):
    def lookup(symbol: str) -> str:
        res = client.get("/api/v1/instruments/search", params={"q": symbol}).json()
        return next(i["id"] for i in res if i["symbol"] == symbol)
    return lookup
