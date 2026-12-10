"""Company fundamentals (SEC EDGAR) and US macro series (Alpha Vantage), cached in reference_snapshots.

Fundamentals change with each annual report and macro series monthly, so long TTLs keep request volume low.
When a source is unavailable or its budget is used up, the last cached copy is returned with its fetch time;
with no copy the caller reports the data as missing.
"""

import logging
import os
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Instrument, ReferenceSnapshot, SystemSetting
from app.providers import registry, sec_edgar
from app.providers.http import ProviderError

log = logging.getLogger(__name__)
PROVIDER = "alphavantage"
FACTS_TTL = timedelta(days=7)
TICKERS_TTL = timedelta(days=7)
MACRO_TTL = timedelta(days=3)
SETTINGS_KEY = "reference_data"

# id -> (label, query params, unit, how to summarize)
MACRO_SERIES = {
    "fed_funds": ("Federal funds rate", {"function": "FEDERAL_FUNDS_RATE", "interval": "monthly"}, "%", "level"),
    "treasury_10y": ("10-year Treasury yield", {"function": "TREASURY_YIELD", "interval": "monthly", "maturity": "10year"}, "%", "level"),
    "cpi": ("US CPI (inflation, year over year)", {"function": "CPI", "interval": "monthly"}, "index", "yoy"),
    "unemployment": ("US unemployment rate", {"function": "UNEMPLOYMENT"}, "%", "level"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cached(db: Session, kind: str, key: str, ttl: timedelta, provider_id: str,
            fetch: Callable[[], dict]) -> tuple[dict | None, str, datetime | None]:
    """Return (payload, status, fetched_at); status is fresh | cached | stale_cache | unavailable: <reason>."""
    row = db.scalar(select(ReferenceSnapshot).where(ReferenceSnapshot.kind == kind, ReferenceSnapshot.key == key))
    if row and _now() - row.fetched_at < ttl:
        return row.payload, "cached", row.fetched_at
    try:
        payload = fetch()
    except ProviderError as e:
        log.info("reference fetch failed", extra={"extra_fields": {"kind": kind, "key": key, "detail": str(e)}})
        return (row.payload, "stale_cache", row.fetched_at) if row else (None, f"unavailable: {e}", None)
    if row is None:
        row = ReferenceSnapshot(kind=kind, key=key, provider_id=provider_id)
        db.add(row)
    row.payload, row.fetched_at = payload, _now()
    db.commit()
    return payload, "fresh", row.fetched_at


def _alphavantage(db: Session):
    provider = registry.build(db, PROVIDER)
    if provider is None:
        raise ProviderError("Alpha Vantage is not enabled or has no API key")
    return provider


# ---------------------------------------------------------------- settings

def sec_user_agent(db: Session) -> str | None:
    row = db.get(SystemSetting, SETTINGS_KEY)
    return ((row.value_json or {}).get("sec_user_agent") if row else None) or os.environ.get("SEC_USER_AGENT") or None


def settings_view(db: Session) -> dict:
    row = db.get(SystemSetting, SETTINGS_KEY)
    stored = (row.value_json or {}).get("sec_user_agent") if row else None
    return {"sec_user_agent": stored, "sec_user_agent_source": "settings" if stored else
            ("env" if os.environ.get("SEC_USER_AGENT") else None)}


def set_sec_user_agent(db: Session, value: str | None) -> dict:
    value = (value or "").strip() or None
    if value and ("@" not in value or not 5 <= len(value) <= 200):
        raise ValueError("SEC requires a name and contact email, e.g. 'Acme Research ops@acme.example'")
    row = db.get(SystemSetting, SETTINGS_KEY) or SystemSetting(key=SETTINGS_KEY, value_json={})
    row.value_json = {**(row.value_json or {}), "sec_user_agent": value}
    db.merge(row)
    db.commit()
    return settings_view(db)


# ---------------------------------------------------------------- fundamentals

def _sec_summary(db: Session, inst: Instrument) -> tuple[dict | None, str, datetime | None, dict | None]:
    """(summary, status, fetched_at, company) from SEC filings; on failure summary is None and status the reason."""
    ua = sec_user_agent(db)
    if not ua:
        return None, "unavailable: set the SEC EDGAR contact in Settings > Reference data", None, None
    tickers, status, _ = _cached(db, "sec_tickers", "all", TICKERS_TTL, "sec_edgar", lambda: sec_edgar.ticker_map(ua))
    if tickers is None:
        return None, status, None, None
    company = tickers.get(inst.symbol.upper())
    if company is None:
        return None, f"unavailable: {inst.symbol} is not an SEC registrant with XBRL filings", None, None

    def fetch():
        summary = sec_edgar.summarize(sec_edgar.company_facts(company["cik"], ua))
        if summary is None:
            raise ProviderError("sec_edgar: no annual revenue reported in XBRL filings")
        return summary

    summary, status, fetched_at = _cached(db, "sec_facts", inst.symbol.upper(), FACTS_TTL, "sec_edgar", fetch)
    return summary, status, fetched_at, company


def fundamentals(db: Session, inst: Instrument, price: float | None = None) -> dict:
    """Latest fiscal-year metrics from SEC filings for US-listed equities; other asset classes do not apply."""
    if inst.asset_class != "equity":
        return {"available": False, "reason": f"company fundamentals do not apply to {inst.asset_class} instruments"}
    summary, status, fetched_at, company = _sec_summary(db, inst)
    if summary is None:
        return {"available": False, "reason": status}
    cik = company["cik"]
    return {"available": True, "provider": "sec_edgar", "status": status, "fetched_at": fetched_at.isoformat(),
            "entity_name": summary.get("entity_name") or company["title"], "cik": cik,
            "fiscal_year": summary.get("fiscal_year"), "period_end": summary["period_end"], "form": summary.get("form"),
            "filed": summary.get("filed"), "accession": summary.get("accession"),
            "shares_as_of": summary.get("shares_as_of"), "price_used": price, "currency": "USD",
            "metrics": {**summary["metrics"], **sec_edgar.valuation(summary, price)},
            "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=10-K",
            "source_id": f"sec:{cik}:{summary.get('accession') or summary['period_end']}"}


def filing_events(db: Session, inst: Instrument) -> dict:
    """Dates of the company's periodic SEC reports (10-Q/10-K), used as events for the event study."""
    if inst.asset_class != "equity":
        return {"available": False, "reason": f"filing events do not apply to {inst.asset_class} instruments"}
    summary, status, _, company = _sec_summary(db, inst)
    if summary is None:
        return {"available": False, "reason": status}
    if not summary.get("filings"):
        return {"available": False, "reason": "unavailable: no filing dates in the cached SEC data yet "
                                              "(they are added when the weekly SEC refresh runs)"}
    return {"available": True, "status": status, "cik": company["cik"], "filings": summary["filings"]}


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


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
        raw, status, _ = _cached(db, "macro", sid, MACRO_TTL, PROVIDER,
                                 lambda params=params: _alphavantage(db).query(params))
        summary = _summarize(sid, raw.get("data", [])) if raw else None
        if summary:
            series.append({**summary, "source_id": f"{PROVIDER}:macro:{sid}:{summary['date']}", "status": status})
        else:
            missing.setdefault(status if raw is None else "no usable data", []).append(MACRO_SERIES[sid][0])
    return {"available": bool(series), "provider": PROVIDER, "series": series,
            "missing": [f"{', '.join(labels)} ({reason})" for reason, labels in missing.items()],
            "region_note": "Macro series are for the United States." if series else None}
