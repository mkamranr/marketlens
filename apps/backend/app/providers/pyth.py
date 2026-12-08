"""Pyth Pro (https://docs.pyth.network/pro) adapter: crypto, FX, metals and US equities.

GET {base}/{channel}/history?symbol=Crypto.BTC/USD&from=<unix s>&to=<unix s>&resolution=D
Auth: Authorization: Bearer <Pro API key>. Response: {s: ok|no_data|error, t, o, h, l, c, v}.
Symbols map via meta.symbols.pyth or by convention (BTC-USD -> Crypto.BTC/USD, EURUSD -> FX.EUR/USD,
AAPL -> Equity.US.AAPL/USD). Pyth's synthetic 24/7 index feeds (US500, US30) are NOT mapped to official indices.
"""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.providers.http import HttpProvider, ProviderError

NY = ZoneInfo("America/New_York")


def session_date(t: int) -> date:
    """Daily bars may start at 00:00 UTC (crypto), 17:00 New York (FX/metals) or the equity open.
    A bar starting at/after 17:00 New York belongs to the next trading date."""
    local = datetime.fromtimestamp(t, tz=timezone.utc).astimezone(NY)
    return local.date() + timedelta(days=1) if local.hour >= 17 else local.date()


class PythProvider(HttpProvider):
    default_limits = {"per_minute": 30}

    @property
    def base(self) -> str:
        return self.settings.get("base_url", "https://pyth.dourolabs.app/v1").rstrip("/")

    @property
    def channel(self) -> str:
        return self.settings.get("channel", "fixed_rate@200ms")

    def _symbol(self, instrument: dict) -> str | None:
        override = (instrument["meta"].get("symbols") or {}).get("pyth")
        if override:
            return override
        ac, sym = instrument["asset_class"], instrument["symbol"]
        if ac == "crypto" and "-" in sym:
            base, quote = sym.split("-", 1)
            return f"Crypto.{base}/{quote}"
        if ac == "forex" and len(sym) == 6:
            return f"FX.{sym[:3]}/{sym[3:]}"
        if ac in ("equity", "etf") and instrument.get("currency") == "USD":
            return f"Equity.US.{sym}/USD"
        return None

    def supports(self, instrument: dict) -> bool:
        return self._symbol(instrument) is not None

    def _history(self, symbol: str, start: date, end: date) -> list[tuple[date, dict]]:
        frm = int(datetime.combine(start - timedelta(days=1), time(0), tzinfo=timezone.utc).timestamp())
        to = int(datetime.combine(end + timedelta(days=1), time(23, 59), tzinfo=timezone.utc).timestamp())
        r = self._request(f"{self.base}/{self.channel}/history",
                          {"symbol": symbol, "from": frm, "to": to, "resolution": "D"},
                          {"Authorization": f"Bearer {self.api_key}"})
        body = self._json(r)
        if body.get("s") == "no_data":
            return []
        if body.get("s") != "ok":
            raise ProviderError(f"pyth: {str(body.get('errmsg') or body.get('s'))[:200]}")
        vols = body.get("v") or [0] * len(body["t"])
        return [(session_date(t), {"open": o, "high": h, "low": lo, "close": c, "volume": v or 0})
                for t, o, h, lo, c, v in zip(body["t"], body["o"], body["h"], body["l"], body["c"], vols)]

    def _fetch_daily(self, instrument: dict, start: date, end: date) -> list[tuple[date, dict]]:
        symbol = self._symbol(instrument)
        if symbol is None:
            raise ProviderError(f"pyth: no symbol mapping for {instrument['symbol']}")
        return self._history(symbol, start, end)

    def test(self) -> str:
        end = datetime.now(timezone.utc).date()
        rows = self._history("Crypto.BTC/USD", end - timedelta(days=7), end)
        return f"OK: {len(rows)} BTC/USD daily bars in the last 7 days"
