"""Marketstack (https://marketstack.com) adapter: end-of-day stock data.

GET {base}/eod?access_key=..&symbols=..&date_from=..&date_to=..&limit=1000&offset=..
The free plan has ~100 requests per month, so this is configured as a fallback only.
Unadjusted OHLC is stored (consistent with recent split-adjusted bars unless a split occurs later).
"""

from datetime import date, datetime, timedelta, timezone

from app.providers.http import HttpProvider, ProviderError, RateLimited

RATE_CODES = {"rate_limit_reached", "usage_limit_reached"}


class MarketstackProvider(HttpProvider):
    default_limits = {"per_month": 100, "per_minute": 5}

    @property
    def base(self) -> str:
        return self.settings.get("base_url", "https://api.marketstack.com/v2").rstrip("/")

    def supports(self, instrument: dict) -> bool:
        # Non-US listings need an explicit meta.symbols.marketstack ticker (e.g. VOD.XLON); never guessed.
        override = (instrument["meta"].get("symbols") or {}).get("marketstack")
        return instrument["asset_class"] in ("equity", "etf") and (instrument.get("currency") == "USD" or bool(override))

    def _check(self, body: dict) -> None:
        err = body.get("error")
        if err:
            code = str(err.get("code", "error"))
            msg = f"marketstack: {code}: {str(err.get('message', ''))[:200]}"
            raise RateLimited(msg) if code in RATE_CODES else ProviderError(msg)

    def _get(self, path: str, params: dict) -> dict:
        body = self._json(self._request(f"{self.base}/{path}", {"access_key": self.api_key, **params}))
        self._check(body)
        return body

    def _fetch_daily(self, instrument: dict, start: date, end: date) -> list[tuple[date, dict]]:
        symbol = (instrument["meta"].get("symbols") or {}).get("marketstack") or instrument["symbol"]
        rows, offset = [], 0
        for _ in range(10):  # each page costs one request of the monthly budget
            body = self._get("eod", {"symbols": symbol, "date_from": start.isoformat(), "date_to": end.isoformat(),
                                     "limit": 1000, "offset": offset, "sort": "ASC"})
            data = body.get("data") or []
            for r in data:
                d = datetime.fromisoformat(r["date"][:10]).date()
                rows.append((d, {"open": r["open"], "high": r["high"], "low": r["low"], "close": r["close"],
                                 "volume": r.get("volume") or 0, "adjusted_close": r.get("adj_close")}))
            page = body.get("pagination") or {}
            offset += len(data)
            if not data or offset >= int(page.get("total", 0)):
                break
        return rows

    def test(self) -> str:
        end = datetime.now(timezone.utc).date()
        body = self._get("eod", {"symbols": "AAPL", "date_from": (end - timedelta(days=7)).isoformat(),
                                 "date_to": end.isoformat(), "limit": 10})
        return f"OK: {len(body.get('data') or [])} AAPL bars (used 1 of the monthly request budget)"
