"""Company fundamentals and macro series from Alpha Vantage, cached in reference_snapshots.

Fundamentals change quarterly and macro series monthly, so long TTLs keep the free plan's daily budget for
price data. When the provider is unavailable or the budget is used up, the last cached copy is returned with
its fetch time; with no copy the caller reports the data as missing.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Instrument, ReferenceSnapshot
from app.providers import registry
from app.providers.http import ProviderError

log = logging.getLogger(__name__)
PROVIDER = "alphavantage"
OVERVIEW_TTL = timedelta(days=7)
MACRO_TTL = timedelta(days=3)

# id -> (label, query params, unit, how to summarize)
MACRO_SERIES = {
    "fed_funds": ("Federal funds rate", {"function": "FEDERAL_FUNDS_RATE", "interval": "monthly"}, "%", "level"),
    "treasury_10y": ("10-year Treasury yield", {"function": "TREASURY_YIELD", "interval": "monthly", "maturity": "10year"}, "%", "level"),
    "cpi": ("US CPI (inflation, year over year)", {"function": "CPI", "interval": "monthly"}, "index", "yoy"),
    "unemployment": ("US unemployment rate", {"function": "UNEMPLOYMENT"}, "%", "level"),
}

OVERVIEW_FIELDS = {
    "MarketCapitalization": "market_cap", "PERatio": "pe_ratio", "ForwardPE": "forward_pe",
    "PriceToSalesRatioTTM": "price_to_sales", "PriceToBookRatio": "price_to_book", "EVToEBITDA": "ev_to_ebitda",
    "ProfitMargin": "profit_margin", "OperatingMarginTTM": "operating_margin", "ReturnOnEquityTTM": "return_on_equity",
    "QuarterlyRevenueGrowthYOY": "revenue_growth_yoy", "QuarterlyEarningsGrowthYOY": "earnings_growth_yoy",
    "DilutedEPSTTM": "eps_ttm", "RevenueTTM": "revenue_ttm", "DividendYield": "dividend_yield",
    "PayoutRatio": "payout_ratio", "Beta": "beta",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cached(db: Session, kind: str, key: str, ttl: timedelta, fetch) -> tuple[dict | None, str]:
    """Return (payload, status) where status is fresh | cached | stale_cache | unavailable: <reason>."""
    row = db.scalar(select(ReferenceSnapshot).where(ReferenceSnapshot.kind == kind, ReferenceSnapshot.key == key))
    if row and _now() - row.fetched_at < ttl:
        return row.payload, "cached"
    provider = registry.build(db, PROVIDER)
    if provider is None:
        return (row.payload, "stale_cache") if row else (None, "unavailable: Alpha Vantage is not enabled or has no API key")
    try:
        payload = fetch(provider)
    except ProviderError as e:
        log.info("reference fetch failed", extra={"extra_fields": {"kind": kind, "key": key, "detail": str(e)}})
        return (row.payload, "stale_cache") if row else (None, f"unavailable: {e}")
    if row is None:
        row = ReferenceSnapshot(kind=kind, key=key, provider_id=PROVIDER)
        db.add(row)
    row.payload, row.fetched_at = payload, _now()
    db.commit()
    return payload, "fresh"


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def fundamentals(db: Session, inst: Instrument) -> dict:
    """Company overview metrics for US-listed equities; other asset classes are not applicable."""
    if inst.asset_class != "equity":
        return {"available": False, "reason": f"company fundamentals do not apply to {inst.asset_class} instruments"}

    def fetch(p):
        body = p.query({"function": "OVERVIEW", "symbol": inst.provider_symbol})
        if not body.get("Symbol"):
            raise ProviderError("alphavantage: no overview for this symbol")
        return body

    raw, status = _cached(db, "overview", inst.provider_symbol, OVERVIEW_TTL, fetch)
    if raw is None:
        return {"available": False, "reason": status}
    row = db.scalar(select(ReferenceSnapshot).where(ReferenceSnapshot.kind == "overview",
                                                    ReferenceSnapshot.key == inst.provider_symbol))
    metrics = {k: v for src, k in OVERVIEW_FIELDS.items() if (v := _num(raw.get(src))) is not None}
    return {"available": True, "provider": PROVIDER, "status": status, "fetched_at": row.fetched_at.isoformat(),
            "latest_quarter": raw.get("LatestQuarter"), "fiscal_year_end": raw.get("FiscalYearEnd"),
            "sector": raw.get("Sector"), "industry": raw.get("Industry"), "currency": raw.get("Currency"),
            "dividend_date": raw.get("DividendDate"), "ex_dividend_date": raw.get("ExDividendDate"),
            "metrics": metrics, "source_id": f"{PROVIDER}:overview:{inst.provider_symbol}:{raw.get('LatestQuarter')}"}


def _summarize(series_id: str, data: list[dict]) -> dict | None:
    label, _, unit, how = MACRO_SERIES[series_id]
    pts = [(d["date"], v) for d in data if (v := _num(d.get("value"))) is not None]
    if not pts:
        return None
    pts.sort(reverse=True)  # newest first
    date, latest = pts[0]
    at = lambda n: pts[n][1] if len(pts) > n else None  # noqa: E731
    if how == "yoy":
        if at(12) is None or at(24) is None:
            return None
        value, prev3, prev12 = (latest / at(12) - 1) * 100, (at(3) / at(15) - 1) * 100 if at(15) else None, (at(12) / at(24) - 1) * 100
        unit = "%"
    else:
        value, prev3, prev12 = latest, at(3), at(12)
    r = lambda x: None if x is None else round(x, 2)  # noqa: E731
    return {"id": series_id, "label": label, "unit": unit, "date": date, "value": r(value),
            "three_months_earlier": r(prev3), "twelve_months_earlier": r(prev12),
            "change_12m": r(value - prev12) if prev12 is not None else None}


def macro(db: Session) -> dict:
    """US macro snapshot: latest value and changes for a few headline series."""
    series, missing = [], {}
    for sid, (_, params, _, _) in MACRO_SERIES.items():
        raw, status = _cached(db, "macro", sid, MACRO_TTL, lambda p, params=params: p.query(params))
        summary = _summarize(sid, raw.get("data", [])) if raw else None
        if summary:
            series.append({**summary, "source_id": f"{PROVIDER}:macro:{sid}:{summary['date']}", "status": status})
        else:
            missing.setdefault(status if raw is None else "no usable data", []).append(MACRO_SERIES[sid][0])
    return {"available": bool(series), "provider": PROVIDER, "series": series,
            "missing": [f"{', '.join(labels)} ({reason})" for reason, labels in missing.items()],
            "region_note": "Macro series are for the United States." if series else None}
