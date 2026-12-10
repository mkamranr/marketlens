"""Alpha Vantage (https://www.alphavantage.co) adapter. Free keys allow ~25 requests per day.

Functions used: TIME_SERIES_DAILY (compact: last 100 sessions on free keys), FX_DAILY, DIGITAL_CURRENCY_DAILY,
and commodity series such as WTI (a single daily value: stored as open = high = low = close, volume 0).
Instruments map via meta.symbols.alphavantage, e.g. {function: WTI}; equities, FX pairs and crypto map by default.
"""

from datetime import date

from app.providers.http import HttpProvider, ProviderError, RateLimited

SERIES_KEYS = ("Time Series (Daily)", "Time Series FX (Daily)", "Time Series (Digital Currency Daily)")
COMMODITY_FUNCTIONS = {"WTI", "BRENT", "NATURAL_GAS", "COPPER", "ALUMINUM", "WHEAT", "CORN", "COTTON", "SUGAR", "COFFEE"}


def _field(values: dict, n: int) -> float | None:
    """Values are keyed like '1. open' or '1a. open (USD)'; pick the first key with the given number."""
    for k, v in values.items():
        if k.startswith(f"{n}.") or k.startswith(f"{n}a."):
            return float(v)
    return None


class AlphaVantageProvider(HttpProvider):
    default_limits = {"per_day": 25, "per_minute": 5}

    @property
    def base(self) -> str:
        return self.settings.get("base_url", "https://www.alphavantage.co/query")

    def _query(self, instrument: dict) -> dict | None:
        override = (instrument["meta"].get("symbols") or {}).get("alphavantage")
        if isinstance(override, dict):
            return dict(override)
        ac, sym = instrument["asset_class"], instrument["symbol"]
        if ac in ("equity", "etf"):
            if not override and instrument.get("currency") != "USD":
                return None  # non-US listings need an explicit ticker (e.g. SHEL.LON); never guessed
            return {"function": "TIME_SERIES_DAILY", "symbol": override or sym, "outputsize": "compact"}
        if ac == "forex" and len(sym) == 6:
            return {"function": "FX_DAILY", "from_symbol": sym[:3], "to_symbol": sym[3:], "outputsize": "full"}
        if ac == "crypto" and "-" in sym:
            base, quote = sym.split("-", 1)
            return {"function": "DIGITAL_CURRENCY_DAILY", "symbol": base, "market": quote}
        return None

    def supports(self, instrument: dict) -> bool:
        return self._query(instrument) is not None

    def _get(self, params: dict) -> dict:
        body = self._json(self._request(self.base, {**params, "apikey": self.api_key}))
        if "Error Message" in body:
            raise ProviderError(f"alphavantage: {str(body['Error Message'])[:200]}")
        note = body.get("Information") or body.get("Note")
        if note and not any(k in body for k in (*SERIES_KEYS, "data", "Global Quote")):
            text = str(note)
            if "rate limit" in text.lower() or "requests per day" in text.lower():
                raise RateLimited(f"alphavantage: {text[:200]}")
            if "premium endpoint" in text.lower():
                raise ProviderError(f"alphavantage: {params.get('function')} is a premium endpoint (not in your plan)")
            raise ProviderError(f"alphavantage: {text[:200]}")
        return body

    def query(self, params: dict) -> dict:
        """Reference/economic endpoints (OVERVIEW, FEDERAL_FUNDS_RATE, ...); counts against the same budget."""
        return self._get(params)

    def _fetch_daily(self, instrument: dict, start: date, end: date) -> list[tuple[date, dict]]:
        q = self._query(instrument)
        if q is None:
            raise ProviderError(f"alphavantage: no mapping for {instrument['symbol']}")
        if q.get("function") in COMMODITY_FUNCTIONS:
            q.setdefault("interval", "daily")
        body = self._get(q)
        rows = []
        if q["function"] in COMMODITY_FUNCTIONS:
            for r in body.get("data") or []:
                if r.get("value") in (None, "", "."):
                    continue
                v = float(r["value"])
                rows.append((date.fromisoformat(r["date"]), {"open": v, "high": v, "low": v, "close": v, "volume": 0}))
            return rows
        series = next((body[k] for k in SERIES_KEYS if k in body), None)
        if series is None:
            raise ProviderError("alphavantage: unexpected response (no time series)")
        for d, values in series.items():
            o, h, lo, c, v = (_field(values, n) for n in range(1, 6))
            rows.append((date.fromisoformat(d), {"open": o, "high": h, "low": lo, "close": c, "volume": v or 0}))
        return rows

    def test(self) -> str:
        body = self._get({"function": "GLOBAL_QUOTE", "symbol": "IBM"})
        price = (body.get("Global Quote") or {}).get("05. price")
        if not price:
            raise ProviderError("alphavantage: unexpected response to GLOBAL_QUOTE")
        return "OK: IBM end-of-day quote received (used 1 of the daily request budget)"
