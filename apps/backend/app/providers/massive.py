"""Massive (https://massive.com) REST adapter: US stocks/ETFs daily aggregates.

GET /v2/aggs/ticker/{ticker}/range/1/day/{from}/{to}  (split-adjusted; `t` = window start, Unix ms, US/Eastern day).
Auth: Authorization: Bearer <key> (keeps the key out of URLs, including `next_url` pagination).
"""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.providers.http import HttpProvider, ProviderError

ET = ZoneInfo("America/New_York")


class MassiveProvider(HttpProvider):
    default_limits = {"per_minute": 5}

    @property
    def base(self) -> str:
        return self.settings.get("base_url", "https://api.massive.com").rstrip("/")

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    def supports(self, instrument: dict) -> bool:
        return instrument["asset_class"] in ("equity", "etf") and instrument.get("currency") == "USD"

    def _ticker(self, instrument: dict) -> str:
        return (instrument["meta"].get("symbols") or {}).get("massive") or instrument["symbol"]

    def _fetch_daily(self, instrument: dict, start: date, end: date) -> list[tuple[date, dict]]:
        url = f"{self.base}/v2/aggs/ticker/{self._ticker(instrument)}/range/1/day/{start}/{end}"
        params: dict | None = {"adjusted": "true", "sort": "asc", "limit": 50000}
        rows = []
        for _ in range(20):  # pagination guard
            body = self._json(self._request(url, params, self._headers()))
            if body.get("status") not in ("OK", "DELAYED"):
                raise ProviderError(f"massive: {body.get('status')}: {str(body.get('error') or body.get('message'))[:200]}")
            for r in body.get("results") or []:
                d = datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc).astimezone(ET).date()
                rows.append((d, {"open": r["o"], "high": r["h"], "low": r["l"], "close": r["c"],
                                 "volume": r.get("v", 0), "adjusted_close": r["c"]}))
            url, params = body.get("next_url"), None
            if not url:
                break
        return rows

    def test(self) -> str:
        end = datetime.now(timezone.utc).date()
        rows = self._fetch_daily({"symbol": "AAPL", "meta": {}}, end - timedelta(days=10), end)
        return f"OK: {len(rows)} AAPL daily bars in the last 10 days"
