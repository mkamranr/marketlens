"""Crypto on-chain metrics from free, keyless public APIs, cached for 6 hours.

Bitcoin: mempool.space (hashrate, next difficulty adjustment, fees, mempool backlog).
Ethereum and Solana: DefiLlama (DeFi total value locked, stablecoin supply on the chain, DEX volume).
Each metric is fetched and cached on its own, so one unreachable source only removes that metric. Changes are
computed in code; the stance rules are fixed and simple (a 30-day change of at least ±10% in usage or security
metrics). On-chain activity is context: its link to price is not established, so it is reported but not scored.
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session

from app.providers import http as phttp
from app.providers.http import ProviderError
from app.services.reference_data import _cached

TTL = timedelta(hours=6)
LIMITS = {"mempool": {"per_minute": 30}, "defillama": {"per_minute": 30}}
MEMPOOL = "https://mempool.space/api"
LLAMA, STABLES = "https://api.llama.fi", "https://stablecoins.llama.fi"
CHAINS = {"BTC-USD": ("Bitcoin", "mempool"), "ETH-USD": ("Ethereum", "defillama"), "SOL-USD": ("Solana", "defillama")}
CHANGE_THRESHOLD = 0.10
METHODOLOGY = ("On-chain metrics from mempool.space (Bitcoin) and DefiLlama (Ethereum, Solana), cached for 6 hours. "
               "30-day changes compare the latest value with the last value at least 30 days earlier (DEX volume: "
               "last 30 days vs the 30 days before). Usage and security metrics rising or falling by 10% or more are "
               "marked supportive or adverse; fees and mempool size are context only. Reported, not scored.")


def _get(provider_id: str, url: str):
    call = phttp.acquire(provider_id, LIMITS[provider_id], url.split("//", 1)[-1].split("?")[0], wait_up_to=10)
    try:
        with phttp.client_factory(timeout=30.0) as client:
            r = client.get(url, headers={"User-Agent": "MarketLens", "Accept": "application/json"})
    except httpx.TransportError as e:
        phttp.finish(call, "error")
        raise ProviderError(f"{provider_id}: connection failed ({type(e).__name__})") from e
    if r.status_code >= 400:
        phttp.finish(call, f"http_{r.status_code}")
        raise ProviderError(f"{provider_id}: HTTP {r.status_code}")
    phttp.finish(call, "ok")
    try:
        return r.json()
    except ValueError as e:
        raise ProviderError(f"{provider_id}: invalid JSON") from e


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def change_30d(points: list[tuple[float, float]]) -> tuple[float, float | None, float]:
    """(latest value, change vs the last value at least 30 days earlier, latest timestamp) from (unix, value)."""
    points = sorted((t, v) for t, v in points if v is not None)
    if not points:
        raise ProviderError("empty series")
    t_last, v_last = points[-1]
    prior = [v for t, v in points if t <= t_last - 30 * 86400]
    prev = prior[-1] if prior else None
    return v_last, (v_last / prev - 1) if prev else None, t_last


def _trend_stance(change: float | None) -> str:
    if change is None:
        return "neutral"
    return "bullish" if change >= CHANGE_THRESHOLD else "bearish" if change <= -CHANGE_THRESHOLD else "neutral"


def _metric(id_: str, label: str, value: float, unit: str, as_of: str, provider: str, url: str, chain: str,
            statement: str, change: float | None = None, stance: str = "neutral") -> dict:
    return {"id": id_, "label": label, "value": value, "unit": unit, "change_30d": change, "as_of": as_of,
            "provider": provider, "url": url, "source_id": f"{provider}:{id_}:{chain}:{as_of}", "stance": stance,
            "statement": statement}


def _pct(change: float | None) -> str:
    return "n/a" if change is None else f"{change:+.1%}"


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


# ---------------------------------------------------------------- Bitcoin (mempool.space)

def _btc_hashrate() -> dict:
    url = f"{MEMPOOL}/v1/mining/hashrate/3m"
    d = _get("mempool", url)
    value, chg, ts = change_30d([(p["timestamp"], p["avgHashrate"]) for p in d.get("hashrates", [])])
    eh = value / 1e18
    return _metric("hashrate", "Hashrate", eh, "EH/s", _day(ts), "mempool", url, "Bitcoin",
                   f"Bitcoin hashrate {eh:,.0f} EH/s, {_pct(chg)} over 30 days (network security and miner "
                   f"commitment).", chg, _trend_stance(chg))


def _btc_difficulty() -> dict:
    url = f"{MEMPOOL}/v1/difficulty-adjustment"
    d = _get("mempool", url)
    change = d["difficultyChange"] / 100
    return _metric("difficulty_adjustment", "Next difficulty adjustment (estimate)", change, "fraction", _today(),
                   "mempool", url, "Bitcoin",
                   f"Next Bitcoin difficulty adjustment estimated at {change:+.1%} in {d['remainingBlocks']} blocks.")


def _btc_fees() -> dict:
    url = f"{MEMPOOL}/v1/fees/recommended"
    d = _get("mempool", url)
    return _metric("fee_half_hour", "Fee for confirmation within ~30 minutes", float(d["halfHourFee"]), "sat/vB",
                   _today(), "mempool", url, "Bitcoin",
                   f"Bitcoin fee for ~30-minute confirmation {d['halfHourFee']} sat/vB (block-space demand).")


def _btc_mempool() -> dict:
    url = f"{MEMPOOL}/mempool"
    d = _get("mempool", url)
    vmb = d["vsize"] / 1e6
    return _metric("mempool_vsize", "Unconfirmed transactions (mempool)", vmb, "vMB", _today(), "mempool", url,
                   "Bitcoin", f"Bitcoin mempool holds {d['count']:,} unconfirmed transactions ({vmb:,.1f} vMB).")


# ---------------------------------------------------------------- Ethereum and Solana (DefiLlama)

def _tvl(chain: str) -> dict:
    url = f"{LLAMA}/v2/historicalChainTvl/{chain}"
    value, chg, ts = change_30d([(p["date"], p["tvl"]) for p in _get("defillama", url)])
    return _metric("defi_tvl", "DeFi total value locked", value, "USD", _day(ts), "defillama", url, chain,
                   f"{chain} DeFi total value locked ${value / 1e9:,.1f}B, {_pct(chg)} over 30 days.",
                   chg, _trend_stance(chg))


def _stablecoins(chain: str) -> dict:
    url = f"{STABLES}/stablecoincharts/{chain}"
    pts = [(float(p["date"]), (p.get("totalCirculatingUSD") or {}).get("peggedUSD")) for p in _get("defillama", url)]
    value, chg, ts = change_30d(pts)
    return _metric("stablecoin_supply", "Stablecoin supply on the chain", value, "USD", _day(ts), "defillama", url,
                   chain, f"Stablecoins on {chain} ${value / 1e9:,.1f}B, {_pct(chg)} over 30 days (liquidity "
                          f"available on-chain).", chg, _trend_stance(chg))


def _dex_volume(chain: str) -> dict:
    url = f"{LLAMA}/overview/dexs/{chain}?excludeTotalDataChartBreakdown=true"
    d = _get("defillama", url)
    last, prev = d.get("total30d"), d.get("total60dto30d")
    if not last:
        raise ProviderError("defillama: no DEX volume reported")
    chg = (last / prev - 1) if prev else None
    as_of = _day(d["totalDataChart"][-1][0]) if d.get("totalDataChart") else _today()
    return _metric("dex_volume_30d", "DEX volume (30 days)", float(last), "USD", as_of, "defillama", url, chain,
                   f"{chain} DEX volume ${last / 1e9:,.1f}B over 30 days, {_pct(chg)} vs the prior 30 days.",
                   chg, _trend_stance(chg))


def _fetchers(symbol: str) -> list[tuple[str, Callable[[], dict]]]:
    chain = CHAINS[symbol][0]
    if symbol == "BTC-USD":
        return [("hashrate", _btc_hashrate), ("difficulty", _btc_difficulty), ("fees", _btc_fees),
                ("mempool", _btc_mempool)]
    return [("tvl", lambda: _tvl(chain)), ("stablecoins", lambda: _stablecoins(chain)),
            ("dex_volume", lambda: _dex_volume(chain))]


def metrics(db: Session, symbol: str) -> dict:
    """On-chain metrics for a mapped crypto symbol: {"available", "chain", "metrics", "missing", "methodology"}."""
    if symbol not in CHAINS:
        return {"available": False, "reason": f"no on-chain source is mapped for {symbol}"}
    chain, provider = CHAINS[symbol]
    out, missing = [], []
    for key, fetch in _fetchers(symbol):
        payload, status, fetched_at = _cached(db, "onchain", f"{symbol}:{key}", TTL, provider, fetch)
        if payload is None:
            missing.append(f"{key.replace('_', ' ')} {status}")
        else:
            out.append({**payload, "status": status, "fetched_at": fetched_at.isoformat()})
    result = {"available": bool(out), "chain": chain, "metrics": out, "missing": missing, "methodology": METHODOLOGY}
    if not out:
        result["reason"] = "unavailable: no on-chain source could be reached (" + "; ".join(missing) + ")"
    return result
