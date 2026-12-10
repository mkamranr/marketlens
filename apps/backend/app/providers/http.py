"""Shared plumbing for real (HTTP) market-data providers: errors, call budgets, daily-bar conventions.

Budgets are enforced from the provider_calls table so they survive restarts. API keys travel only in
headers or query strings handed to httpx; they are never logged, stored in provider_calls or put in errors.
"""

import threading
import time as _time
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select

from app.db.session import get_session_factory
from app.models import ProviderCall
from app.providers.base import RawBar
from app.providers.mock import UTC_SESSION, _session_close_utc
from app.quantitative import calendars


class ProviderError(Exception):
    """The provider failed or refused the request (bad key, plan restriction, outage). Fallback is allowed."""


class RateLimited(ProviderError):
    """A call budget is exhausted. Callers must not burn a fallback provider's budget because of this."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


WINDOWS = {"per_minute": "minute", "per_day": "day", "per_month": "month"}
_lock = threading.Lock()

# Tests replace this to inject httpx.MockTransport.
client_factory: Callable[..., httpx.Client] = httpx.Client


def _window_start(kind: str, now: datetime) -> datetime:
    if kind == "per_minute":
        return now - timedelta(minutes=1)
    if kind == "per_day":
        return now - timedelta(days=1)  # rolling 24h: conservative whatever the vendor's reset time
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)  # calendar month (UTC)


def usage(provider_id: str, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(timezone.utc)
    with get_session_factory()() as db:
        return {k: db.scalar(select(func.count(ProviderCall.id)).where(
            ProviderCall.provider_id == provider_id, ProviderCall.called_at >= _window_start(k, now))) or 0
            for k in WINDOWS}


def acquire(provider_id: str, limits: dict, endpoint: str, wait_up_to: float = 0.0) -> int:
    """Reserve one call within every configured budget and record it; returns the call id.

    Only a per-minute limit is waited out (up to `wait_up_to` seconds); daily/monthly exhaustion raises."""
    deadline = _time.monotonic() + wait_up_to
    while True:
        with _lock, get_session_factory()() as db:
            now = datetime.now(timezone.utc)
            blocked = None
            for kind, label in WINDOWS.items():
                limit = limits.get(kind)
                if not limit:
                    continue
                start = _window_start(kind, now)
                used = db.scalar(select(func.count(ProviderCall.id)).where(
                    ProviderCall.provider_id == provider_id, ProviderCall.called_at >= start)) or 0
                if used >= limit:
                    blocked = (kind, label, limit)
                    break
            if blocked is None:
                call = ProviderCall(provider_id=provider_id, called_at=now, endpoint=endpoint[:200])
                db.add(call)
                db.commit()
                return call.id
        kind, label, limit = blocked
        if kind != "per_minute" or _time.monotonic() + 1 > deadline:
            raise RateLimited(f"{provider_id}: {limit} calls per {label} budget used", 60 if kind == "per_minute" else None)
        _time.sleep(min(5.0, max(0.0, deadline - _time.monotonic())))


def finish(call_id: int, status: str) -> None:
    with get_session_factory()() as db:
        call = db.get(ProviderCall, call_id)
        if call:
            call.status = status[:32]
            db.commit()


class HttpProvider:
    """Base class: subclasses implement `supports`, `_fetch_daily` and `test`."""

    provider_id = ""
    kind = "real"
    default_limits: dict = {}

    def __init__(self, provider_id: str, settings: dict, api_key: str | None, wait_up_to: float = 0.0):
        self.provider_id = provider_id
        self.settings = settings
        self.api_key = api_key
        limits = settings["limits"] if "limits" in settings else self.default_limits  # {} = no budget
        self.limits = {k: v for k, v in limits.items() if k in WINDOWS}
        self.wait_up_to = wait_up_to

    # --------------------------------------------------------------- http
    def _request(self, url: str, params: dict | None = None, headers: dict | None = None) -> httpx.Response:
        path = httpx.URL(url).path
        call_id = acquire(self.provider_id, self.limits, path, self.wait_up_to)
        try:
            with client_factory(timeout=float(self.settings.get("timeout_s", 30))) as client:
                r = client.get(url, params=params, headers=headers)
        except httpx.HTTPError as e:
            finish(call_id, "network_error")
            raise ProviderError(f"{self.provider_id}: network error ({type(e).__name__})") from None
        finish(call_id, str(r.status_code))
        if r.status_code == 429:
            raise RateLimited(f"{self.provider_id}: rate limited by the provider (HTTP 429)", 60)
        if r.status_code in (401, 403):
            raise ProviderError(f"{self.provider_id}: not authorized (HTTP {r.status_code}); check the API key and plan")
        if r.status_code >= 400:
            raise ProviderError(f"{self.provider_id}: HTTP {r.status_code}")
        return r

    def _json(self, r: httpx.Response) -> dict:
        try:
            return r.json()
        except ValueError:
            raise ProviderError(f"{self.provider_id}: response is not JSON") from None

    # --------------------------------------------------------------- interface
    def history_start(self, today: date) -> date:
        days = self.settings.get("history_days")
        return today - timedelta(days=int(days)) if days else date(2019, 1, 1)

    def supports(self, instrument: dict) -> bool:
        raise NotImplementedError

    def _fetch_daily(self, instrument: dict, start: date, end: date) -> list[tuple[date, dict]]:
        """Return (session date, {open, high, low, close, volume, adjusted_close?}) rows."""
        raise NotImplementedError

    def test(self) -> str:
        raise NotImplementedError

    def get_ohlcv(self, instrument: dict, timeframe: str, start: date, end: date) -> list[RawBar]:
        if timeframe != "1d":
            raise ValueError(f"{self.provider_id} adapter serves daily bars only")
        start = max(start, self.history_start(datetime.now(timezone.utc).date()))
        if start > end:
            return []
        rows = self._fetch_daily(instrument, start, end)
        return completed_bars(rows, instrument, start, end)


def session_open(d: date, instrument: dict) -> datetime:
    """Bar timestamp convention shared with the mock provider: the session OPEN."""
    if instrument["asset_class"] in UTC_SESSION:
        return datetime.combine(d, time(0, 0), tzinfo=timezone.utc)
    return datetime.combine(d, calendars.session_hours(instrument.get("exchange"))[0],
                            tzinfo=ZoneInfo(instrument["timezone"]))


def completed_bars(rows: list[tuple[date, dict]], instrument: dict, start: date, end: date,
                   now: datetime | None = None) -> list[RawBar]:
    """Keep only sessions in [start, end] whose close has passed, so no bar describes an unfinished session."""
    now = now or datetime.now(timezone.utc)
    out = []
    for d, v in sorted(rows, key=lambda r: r[0]):
        if not start <= d <= end or _session_close_utc(d, instrument) > now:
            continue
        out.append(RawBar(session_open(d, instrument), float(v["open"]), float(v["high"]), float(v["low"]),
                          float(v["close"]), float(v.get("volume") or 0), v.get("adjusted_close")))
    return out
