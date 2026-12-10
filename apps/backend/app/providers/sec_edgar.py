"""SEC EDGAR XBRL data (free, official, no API key).

SEC requires every automated client to identify itself with a User-Agent containing a contact
(e.g. "Acme Research ops@acme.example"); it is configured by the admin in Settings. Fair-access limit is
10 requests/second; MarketLens makes at most two requests per company per week (cached).
"""

from datetime import date

import httpx

from app.providers import http as phttp
from app.providers.http import ProviderError

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# First tag with a recent annual value wins (companies use different revenue tags).
REVENUE_TAGS = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                "RevenueFromContractWithCustomerIncludingAssessedTax"]


def _get(url: str, user_agent: str) -> dict:
    try:
        with phttp.client_factory(timeout=30.0) as client:
            r = client.get(url, headers={"User-Agent": user_agent, "Accept": "application/json"})
    except httpx.TransportError as e:
        raise ProviderError(f"sec_edgar: connection failed ({type(e).__name__})") from e
    if r.status_code == 404:
        raise ProviderError("sec_edgar: no XBRL data for this company")
    if r.status_code in (403, 429):
        raise ProviderError(f"sec_edgar: request refused (HTTP {r.status_code}); check the SEC contact in Settings")
    if r.status_code >= 400:
        raise ProviderError(f"sec_edgar: HTTP {r.status_code}")
    return r.json()


def ticker_map(user_agent: str) -> dict:
    """{TICKER: {"cik": int, "title": str}} for every SEC registrant with a ticker."""
    raw = _get(TICKERS_URL, user_agent)
    return {v["ticker"].upper(): {"cik": int(v["cik_str"]), "title": v["title"]} for v in raw.values()}


def company_facts(cik: int, user_agent: str) -> dict:
    return _get(FACTS_URL.format(cik=cik), user_agent)


FILING_TAGS = [*REVENUE_TAGS, "NetIncomeLoss", "EarningsPerShareDiluted"]


def filings(facts: dict, limit: int = 40) -> list[dict]:
    """Distinct periodic reports (10-Q and 10-K, originals only) with their filing dates, oldest first."""
    seen: dict[str, dict] = {}
    for tag in FILING_TAGS:
        for rows in facts.get("us-gaap", {}).get(tag, {}).get("units", {}).values():
            for r in rows:
                if r.get("form") in ("10-Q", "10-K") and r.get("accn") and r.get("filed"):
                    seen.setdefault(r["accn"], {"accession": r["accn"], "form": r["form"], "filed": r["filed"]})
    return sorted(seen.values(), key=lambda f: f["filed"])[-limit:]


def _days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _annual(facts: dict, tag: str, unit: str = "USD") -> list[dict]:
    """Fiscal-year values from 10-K filings, one per period end (latest filing wins for restatements)."""
    rows = facts.get("us-gaap", {}).get(tag, {}).get("units", {}).get(unit, [])
    by_end: dict[str, dict] = {}
    for r in rows:
        if r.get("form") in ("10-K", "10-K/A") and r.get("start") and 350 <= _days(r["start"], r["end"]) <= 380:
            if r["end"] not in by_end or r["filed"] > by_end[r["end"]]["filed"]:
                by_end[r["end"]] = r
    return [by_end[k] for k in sorted(by_end)]


def _instant(facts: dict, ns: str, tag: str, unit: str, on: str | None = None) -> dict | None:
    rows = [r for r in facts.get(ns, {}).get(tag, {}).get("units", {}).get(unit, []) if "start" not in r]
    if on:
        rows = [r for r in rows if r["end"] == on]
    return max(rows, key=lambda r: (r["end"], r["filed"])) if rows else None


def summarize(company: dict) -> dict | None:
    """Latest fiscal-year metrics from a companyfacts response (ratios as fractions). Price ratios: `valuation`."""
    facts = company.get("facts", {})
    revenue = max((_annual(facts, t) for t in REVENUE_TAGS), key=lambda rows: rows[-1]["end"] if rows else "")
    if not revenue:
        return None
    cur = revenue[-1]
    fy_end = cur["end"]
    prev = next((r for r in reversed(revenue[:-1]) if 350 <= _days(r["end"], fy_end) <= 380), None)

    def at(tag: str, end: str, unit: str = "USD") -> float | None:
        return next((r["val"] for r in _annual(facts, tag, unit) if r["end"] == end), None)

    m: dict[str, float | None] = {"revenue_fy": cur["val"]}
    ni, op = at("NetIncomeLoss", fy_end), at("OperatingIncomeLoss", fy_end)
    eps = at("EarningsPerShareDiluted", fy_end, "USD/shares")
    if ni is not None:
        m["net_income_fy"] = ni
        m["profit_margin"] = ni / cur["val"] if cur["val"] else None
    if op is not None and cur["val"]:
        m["operating_margin"] = op / cur["val"]
    if eps is not None:
        m["eps_fy"] = eps
    if prev and prev["val"]:
        m["revenue_growth_yoy"] = cur["val"] / prev["val"] - 1
        ni_prev = at("NetIncomeLoss", prev["end"])
        if ni is not None and ni_prev and ni_prev > 0:
            m["earnings_growth_yoy"] = ni / ni_prev - 1
    equity = _instant(facts, "us-gaap", "StockholdersEquity", "USD", fy_end)
    if ni is not None and equity and equity["val"] > 0:
        m["return_on_equity"] = ni / equity["val"]
    shares = _instant(facts, "dei", "EntityCommonStockSharesOutstanding", "shares")
    return {"metrics": {k: round(float(v), 6) for k, v in m.items() if v is not None},
            "fiscal_year": cur.get("fy"), "period_end": fy_end, "form": cur.get("form"), "filed": cur.get("filed"),
            "accession": cur.get("accn"), "entity_name": company.get("entityName"),
            "shares_outstanding": shares["val"] if shares else None, "shares_as_of": shares["end"] if shares else None,
            "filings": filings(facts)}


def valuation(summary: dict, price: float | None) -> dict:
    """Market cap, P/E and price/sales from the latest close and the filed shares, EPS and revenue."""
    m, shares = summary["metrics"], summary.get("shares_outstanding")
    out = {}
    if price and shares:
        out["market_cap"] = price * shares
        if m.get("revenue_fy"):
            out["price_to_sales"] = out["market_cap"] / m["revenue_fy"]
    if price and m.get("eps_fy", 0) > 0:
        out["pe_ratio"] = price / m["eps_fy"]
    return {k: round(v, 6) for k, v in out.items()}
