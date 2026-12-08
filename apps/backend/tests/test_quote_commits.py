"""Regression: listing quotes must not hold a write transaction while providers record calls in another session.

On SQLite a second writer waits for the first; the market snapshot used to keep its quote inserts uncommitted
while a real-provider top-up (recorded via a separate session in providers.http) ran -> "database is locked".
"""

from datetime import datetime, timezone


def _top_up_in_other_session(db, inst, *args, **kwargs):
    from app.db.session import get_session_factory
    from app.models import ProviderCall

    with get_session_factory()() as other:  # what providers.http.acquire does for every outbound call
        other.add(ProviderCall(provider_id="test", endpoint="/daily", called_at=datetime.now(timezone.utc)))
        other.commit()
    return 0


def test_market_snapshot_with_provider_top_ups(client, monkeypatch):
    from app.services import market_data

    monkeypatch.setattr(market_data, "ensure_history", _top_up_in_other_session)
    r = client.get("/api/v1/market/snapshot")
    assert r.status_code == 200 and len(r.json()) > 3


def test_watchlist_with_provider_top_ups(client, monkeypatch, instrument_id):
    from app.services import market_data

    wl = client.post("/api/v1/watchlists", json={"name": "lock-check"}).json()["id"]
    for s in ("SPY", "QQQ", "AAPL"):
        client.post(f"/api/v1/watchlists/{wl}/items", json={"instrument_id": instrument_id(s)})
    monkeypatch.setattr(market_data, "ensure_history", _top_up_in_other_session)
    try:
        assert client.get("/api/v1/watchlists").status_code == 200
    finally:
        client.delete(f"/api/v1/watchlists/{wl}")
