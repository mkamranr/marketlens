"""Market-data ingestion and read services. Route handlers call these; no business logic in routes."""

import logging
import threading
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.cache import get_cache
from app.core.config import get_settings
from app.models import DataProvider, Forecast, Instrument, MarketBar, MarketQuote, ModelEvaluation
from app.providers import registry
from app.providers.base import ProviderQuote
from app.providers.http import ProviderError, RateLimited
from app.providers.mock import EPOCH, UTC_SESSION, _session_close_utc
from app.quantitative import calendars
from app.quantitative import indicators as ind
from app.schemas import (BarOut, DataStatusOut, HistoryOut, InstrumentOut, ProviderStatus, QuoteOut,
                         SnapshotItem, TechnicalPoint, TechnicalsOut)
from app.services.normalization import normalize_bars

log = logging.getLogger(__name__)

TIMEFRAMES = {"1d": None, "1w": "W", "1mo": "MS"}
DEMO_PROVIDERS = {registry.DEMO_ID}
RETRY_AFTER = timedelta(minutes=60)  # min gap between fetch attempts for one instrument on a real provider
STALE_AFTER = timedelta(days=4)  # daily data older than this, with 2+ missed trading days, is stale


def _as_provider_dict(inst: Instrument) -> dict:
    return {"symbol": inst.provider_symbol, "asset_class": inst.asset_class, "timezone": inst.timezone,
            "currency": inst.currency, "exchange": inst.exchange, "meta": inst.meta or {}}


def freshness(provider_id: str, latest: datetime | None, now: datetime | None = None,
              inst: Instrument | None = None) -> str:
    """demo | unavailable | stale | ok. With the instrument, exchange holidays (Eid, Golden Week) don't count."""
    if provider_id in DEMO_PROVIDERS:
        return "demo"
    if latest is None:
        return "unavailable"
    now = now or datetime.now(timezone.utc)
    if now - latest <= STALE_AFTER:
        return "ok"
    if inst is not None and calendars.trading_days_between(latest.date(), now.date(), inst.exchange,
                                                           inst.asset_class) < 2:
        return "ok"
    return "stale"


def market_status(asset_class: str, tz: str, now: datetime | None = None, exchange: str | None = None) -> str:
    """Session state from the exchange calendar (weekends and exchange holidays; early closes not modelled)."""
    now = now or datetime.now(timezone.utc)
    if asset_class == "crypto":
        return "open"
    local = now.astimezone(ZoneInfo(tz))
    if asset_class == "forex":
        return "closed" if local.weekday() == 5 or (local.weekday() == 6 and local.hour < 17) else "open"
    if not calendars.is_trading_day(local.date(), exchange, asset_class):
        return "closed"
    start, end = calendars.session_hours(exchange)
    return "open" if start <= local.time() < end else "closed"


# ---------------------------------------------------------------- ingestion

class DataUnavailable(LookupError):
    pass


_attempts: dict[str, datetime] = {}
_attempts_lock = threading.Lock()
_fetch_locks: dict[str, threading.Lock] = {}


def _latest_bar(db: Session, inst: Instrument) -> MarketBar | None:
    return db.scalar(select(MarketBar).where(MarketBar.instrument_id == inst.id, MarketBar.timeframe == "1d")
                     .order_by(MarketBar.timestamp.desc()).limit(1))


def _session_date(ts: datetime, inst: Instrument) -> date:
    tz = timezone.utc if inst.asset_class in UTC_SESSION else ZoneInfo(inst.timezone)
    return ts.astimezone(tz).date()


def last_completed_session(inst: Instrument, now: datetime) -> date:
    """Most recent session whose close has passed (weekends and exchange holidays skipped)."""
    info = _as_provider_dict(inst)
    d = now.date() + timedelta(days=1)
    while True:
        d -= timedelta(days=1)
        if not calendars.is_trading_day(d, inst.exchange, inst.asset_class):
            continue
        if _session_close_utc(d, info) <= now:
            return d


def _purge(db: Session, inst: Instrument, reason: str) -> None:
    """Drop stored bars, quotes and evaluations so real and synthetic data are never mixed in one series."""
    log.warning("purging stored market data", extra={"extra_fields": {"instrument": inst.symbol, "reason": reason}})
    ev_ids = select(ModelEvaluation.id).where(ModelEvaluation.instrument_id == inst.id)
    db.execute(update(Forecast).where(Forecast.evaluation_id.in_(ev_ids)).values(evaluation_id=None))
    db.execute(delete(ModelEvaluation).where(ModelEvaluation.instrument_id == inst.id))
    db.execute(delete(MarketBar).where(MarketBar.instrument_id == inst.id))
    db.execute(delete(MarketQuote).where(MarketQuote.instrument_id == inst.id))
    db.commit()
    get_cache().delete(f"quote:{inst.id}")


def _store(db: Session, inst: Instrument, provider_id: str, raw) -> int:
    """Normalize and insert bars not already stored."""
    report = normalize_bars(raw, inst.timezone)
    if report.duplicates or report.out_of_order or report.invalid:
        log.warning("normalization issues", extra={"extra_fields": {
            "instrument": inst.symbol, "provider": provider_id, "duplicates": report.duplicates,
            "out_of_order": report.out_of_order, "invalid": report.invalid}})
    if not report.bars:
        return 0
    existing = set(db.scalars(select(MarketBar.timestamp).where(
        MarketBar.instrument_id == inst.id, MarketBar.timeframe == "1d",
        MarketBar.timestamp >= report.bars[0].timestamp, MarketBar.timestamp <= report.bars[-1].timestamp)))
    new = [MarketBar(instrument_id=inst.id, timeframe="1d", timestamp=b.timestamp, open=b.open, high=b.high,
                     low=b.low, close=b.close, adjusted_close=b.adjusted_close, volume=b.volume,
                     provider_id=provider_id) for b in report.bars if b.timestamp not in existing]
    db.add_all(new)
    db.commit()
    if new:
        get_cache().delete(f"quote:{inst.id}")
    return len(new)


def _record(db: Session, provider_id: str, error: str | None) -> None:
    row = db.get(DataProvider, provider_id)
    if row is None:
        return
    if error:
        row.last_error = error[:500]
    else:
        row.last_error, row.last_success_at = None, datetime.now(timezone.utc)
    db.commit()


def ensure_history(db: Session, inst: Instrument, force: bool = False, wait_up_to: float = 0.0) -> int:
    """Backfill on first access, then top up sessions newer than the latest stored bar. Returns bars added.

    Real providers are called only when a newer completed session should exist, and at most once per
    RETRY_AFTER per instrument unless forced. A fallback provider is tried only when a provider errors,
    never because a rate budget is exhausted."""
    info = _as_provider_dict(inst)
    providers = registry.chain(db, info, wait_up_to)
    now = datetime.now(timezone.utc)
    today = now.date()
    latest = _latest_bar(db, inst)
    switch = None  # real and synthetic bars are never mixed in one series
    if latest is not None and registry.is_demo(latest.provider_id) != registry.is_demo(providers[0].provider_id):
        switch = f"source changed from {latest.provider_id} to {providers[0].provider_id}"
        latest = None
        if registry.is_demo(providers[0].provider_id):  # back to demo: generated locally, replace right away
            _purge(db, inst, switch)
            switch = None

    if registry.is_demo(providers[0].provider_id):  # synthetic data: cheap and deterministic, no gating
        start = EPOCH if latest is None else latest.timestamp.date() + timedelta(days=1)
        if start > today:
            return 0
        return _store(db, inst, providers[0].provider_id, providers[0].get_ohlcv(info, "1d", start, today))

    if latest is not None and _session_date(latest.timestamp, inst) >= last_completed_session(inst, now):
        return 0
    with _attempts_lock:
        last_try = _attempts.get(inst.id)
        if not force and last_try and now - last_try < RETRY_AFTER:
            return 0
        _attempts[inst.id] = now
        fetch_lock = _fetch_locks.setdefault(inst.id, threading.Lock())
    if not fetch_lock.acquire(blocking=False):
        return 0  # another thread (e.g. the background sync) is already fetching this instrument
    try:
        return _fetch(db, inst, info, providers, latest, today, switch)
    finally:
        fetch_lock.release()


def _fetch(db: Session, inst: Instrument, info: dict, providers: list, latest: MarketBar | None, today: date,
           switch: str | None = None) -> int:
    """`switch` set: stored bars are demo data, replaced only once the real provider has returned history, so a
    rate-limited or failed first download never leaves the instrument without data."""
    for p in providers:
        start = p.history_start(today) if latest is None else _session_date(latest.timestamp, inst) + timedelta(days=1)
        try:
            raw = p.get_ohlcv(info, "1d", start, today)
            if switch and not raw:
                return 0
            if switch:
                _purge(db, inst, switch)
            added = _store(db, inst, p.provider_id, raw)
        except RateLimited as e:
            log.info("provider budget exhausted", extra={"extra_fields": {"instrument": inst.symbol, "detail": str(e)}})
            return 0
        except ProviderError as e:
            log.warning("provider failed", extra={"extra_fields": {"instrument": inst.symbol, "detail": str(e)}})
            _record(db, p.provider_id, str(e))
            continue
        _record(db, p.provider_id, None)
        return added
    return 0


def sync_all(db: Session, wait_up_to: float = 65.0) -> dict[str, int]:
    """Top up every active instrument served by a real provider (background scheduler / admin trigger)."""
    out = {}
    for inst in db.scalars(select(Instrument).where(Instrument.active.is_(True)).order_by(Instrument.symbol)).all():
        if registry.is_demo(current_provider_id(db, inst)):
            continue
        out[inst.symbol] = ensure_history(db, inst, force=True, wait_up_to=wait_up_to)
    return out


def current_provider_id(db: Session, inst: Instrument) -> str:
    return registry.chain(db, _as_provider_dict(inst))[0].provider_id


# ---------------------------------------------------------------- reads

def _daily_frame(db: Session, inst: Instrument, start: datetime | None = None,
                 end: datetime | None = None) -> pd.DataFrame:
    ensure_history(db, inst)
    stmt = select(MarketBar).where(MarketBar.instrument_id == inst.id, MarketBar.timeframe == "1d")
    if start:
        stmt = stmt.where(MarketBar.timestamp >= start)
    if end:
        stmt = stmt.where(MarketBar.timestamp <= end)
    rows = db.scalars(stmt.order_by(MarketBar.timestamp)).all()
    df = pd.DataFrame([{"time": r.timestamp, "open": r.open, "high": r.high, "low": r.low,
                        "close": r.close, "volume": r.volume, "provider_id": r.provider_id} for r in rows])
    return df


def _resample(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    rule = TIMEFRAMES[timeframe]
    if rule is None or df.empty:
        return df
    grouped = df.set_index(pd.DatetimeIndex(df["time"])).resample(rule)
    out = grouped.agg({"time": "first", "open": "first", "high": "max", "low": "min", "close": "last",
                       "volume": "sum", "provider_id": "first"})
    return out.dropna(subset=["close"]).reset_index(drop=True)  # bar labelled by its first session


def get_history(db: Session, inst: Instrument, timeframe: str = "1d", start: datetime | None = None,
                end: datetime | None = None) -> HistoryOut:
    df = _resample(_daily_frame(db, inst, start, end), timeframe)
    provider_id = df["provider_id"].iloc[-1] if not df.empty else current_provider_id(db, inst)
    latest = df["time"].iloc[-1] if not df.empty else None
    bars = [BarOut(time=r.time, open=r.open, high=r.high, low=r.low, close=r.close, volume=r.volume)
            for r in df.itertuples()]
    return HistoryOut(instrument_id=inst.id, timeframe=timeframe, provider_id=provider_id,
                      freshness_status=freshness(provider_id, latest, inst=inst), bars=bars)


def _quote_from_bars(db: Session, inst: Instrument) -> tuple[ProviderQuote, str]:
    """End-of-day providers: the quote is the latest stored completed session."""
    last_two = db.scalars(select(MarketBar).where(MarketBar.instrument_id == inst.id, MarketBar.timeframe == "1d")
                          .order_by(MarketBar.timestamp.desc()).limit(2)).all()
    if not last_two:
        raise DataUnavailable(f"no market data stored yet for {inst.symbol}; the provider sync may still be pending")
    last = last_two[0]
    close_ts = _session_close_utc(_session_date(last.timestamp, inst), _as_provider_dict(inst))
    return ProviderQuote(price=last.close, previous_close=last_two[1].close if len(last_two) > 1 else None,
                         market_timestamp=close_ts, currency=inst.currency, volume=last.volume,
                         freshness_status=freshness(last.provider_id, close_ts, inst=inst)), last.provider_id


def get_quote(db: Session, inst: Instrument) -> QuoteOut:
    ensure_history(db, inst)  # cheap when nothing is due; purges and clears the cache if the source changed
    cache = get_cache()
    key = f"quote:{inst.id}"
    if cached := cache.get(key):
        return QuoteOut.model_validate(cached)

    provider = registry.chain(db, _as_provider_dict(inst))[0]
    if registry.is_demo(provider.provider_id):
        pq, provider_id = provider.get_quote(_as_provider_dict(inst)), provider.provider_id
    else:
        pq, provider_id = _quote_from_bars(db, inst)
    prev = pq.previous_close
    now = datetime.now(timezone.utc)
    db.add(MarketQuote(instrument_id=inst.id, price=pq.price, bid=pq.bid, ask=pq.ask, volume=pq.volume,
                       currency=pq.currency, market_timestamp=pq.market_timestamp, retrieved_at=now,
                       provider_id=provider_id, freshness_status=pq.freshness_status))
    # Commit now: a later provider fetch records its call in another session, which SQLite would block
    # behind an open write transaction ("database is locked").
    db.commit()
    quote = QuoteOut(
        instrument_id=inst.id, price=pq.price, previous_close=prev,
        change=None if prev is None else pq.price - prev,
        change_pct=None if prev is None else pq.price / prev - 1,
        currency=pq.currency, market_timestamp=pq.market_timestamp, retrieved_at=now,
        provider_id=provider_id, freshness_status=pq.freshness_status,
        market_status=market_status(inst.asset_class, inst.timezone, now, inst.exchange))
    cache.set(key, quote.model_dump(mode="json"), get_settings().quote_cache_seconds)
    return quote


def _periods_per_year(asset_class: str, timeframe: str) -> int:
    daily = 365 if asset_class == "crypto" else 252
    return {"1d": daily, "1w": 52, "1mo": 12}[timeframe]


def _f(v) -> float | None:
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)


def get_technicals(db: Session, inst: Instrument, timeframe: str = "1d") -> TechnicalsOut:
    df = _resample(_daily_frame(db, inst), timeframe)
    provider_id = df["provider_id"].iloc[-1] if not df.empty else current_provider_id(db, inst)
    if df.empty:
        return TechnicalsOut(instrument_id=inst.id, timeframe=timeframe, as_of=None, latest={},
                             trend="insufficient_data", trend_methodology=ind.TREND_METHODOLOGY,
                             freshness_status=freshness(provider_id, None), series=[])
    c, h, l, v = df["close"], df["high"], df["low"], df["volume"]
    macd = ind.macd(c)
    boll = ind.bollinger(c)
    calc = pd.DataFrame({
        "sma20": ind.sma(c, 20), "sma50": ind.sma(c, 50), "sma200": ind.sma(c, 200), "ema20": ind.ema(c, 20),
        "bb_upper": boll["upper"], "bb_lower": boll["lower"], "rsi14": ind.rsi(c),
        "macd": macd["macd"], "macd_signal": macd["signal"], "macd_hist": macd["histogram"],
    })
    last = len(df) - 1
    adx14 = ind.adx(h, l, c).iloc[last]
    latest = {
        "close": _f(c.iloc[last]),
        **{k: _f(calc[k].iloc[last]) for k in calc.columns},
        "atr14": _f(ind.atr(h, l, c).iloc[last]),
        "adx14": _f(adx14),
        "obv": _f(ind.obv(c, v).iloc[last]),
        "volatility20": _f(ind.realized_volatility(c, 20, _periods_per_year(inst.asset_class, timeframe)).iloc[last]),
        "momentum20": _f(ind.momentum(c, 20).iloc[last]),
    }
    trend = ind.classify_trend(c.iloc[last], calc["sma50"].iloc[last], calc["sma200"].iloc[last], adx14)
    series = [TechnicalPoint(time=t, **{k: _f(row[k]) for k in calc.columns})
              for t, (_, row) in zip(df["time"], calc.iterrows())]
    as_of = df["time"].iloc[last]
    return TechnicalsOut(instrument_id=inst.id, timeframe=timeframe, as_of=as_of, latest=latest, trend=trend,
                         trend_methodology=ind.TREND_METHODOLOGY,
                         freshness_status=freshness(provider_id, as_of, inst=inst), series=series)


def snapshot(db: Session, asset_classes: list[str] | None = None, spark_points: int = 30) -> list[SnapshotItem]:
    stmt = select(Instrument).where(Instrument.active.is_(True))
    if asset_classes:
        stmt = stmt.where(Instrument.asset_class.in_(asset_classes))
    items = []
    for inst in db.scalars(stmt.order_by(Instrument.asset_class, Instrument.symbol)):
        try:
            quote = get_quote(db, inst)
        except DataUnavailable:
            continue  # real provider not synced yet
        closes = db.scalars(select(MarketBar.close).where(
            MarketBar.instrument_id == inst.id, MarketBar.timeframe == "1d")
            .order_by(MarketBar.timestamp.desc()).limit(spark_points)).all()
        items.append(SnapshotItem(instrument=InstrumentOut.model_validate(inst), quote=quote,
                                  sparkline=list(reversed(closes))))
    return items


def data_status(db: Session) -> DataStatusOut:
    providers = []
    for p in db.scalars(select(DataProvider).order_by(DataProvider.id)):
        latest, count = db.execute(select(func.max(MarketBar.timestamp), func.count()).where(
            MarketBar.provider_id == p.id)).one()
        providers.append(ProviderStatus(id=p.id, provider_type=p.provider_type, enabled=p.enabled,
                                        description=p.description, license_metadata=p.license_metadata or {},
                                        latest_bar=latest, bar_count=count))
    active = db.scalars(select(Instrument).where(Instrument.active.is_(True)).order_by(Instrument.symbol)).all()
    demo = [i.symbol for i in active if registry.is_demo(current_provider_id(db, i))]
    return DataStatusOut(demo_mode=bool(demo), demo_instruments=demo, checked_at=datetime.now(timezone.utc),
                         providers=providers)
