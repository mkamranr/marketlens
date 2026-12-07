"""Market-data ingestion and read services. Route handlers call these; no business logic in routes."""

import logging
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.cache import get_cache
from app.core.config import get_settings
from app.models import DataProvider, Instrument, MarketBar, MarketQuote
from app.providers.mock import EPOCH
from app.providers.registry import provider_for
from app.quantitative import indicators as ind
from app.schemas import (BarOut, DataStatusOut, HistoryOut, InstrumentOut, ProviderStatus, QuoteOut,
                         SnapshotItem, TechnicalPoint, TechnicalsOut)
from app.services.normalization import normalize_bars

log = logging.getLogger(__name__)

TIMEFRAMES = {"1d": None, "1w": "W", "1mo": "MS"}
DEMO_PROVIDERS = {"mock"}
STALE_AFTER = timedelta(days=4)  # daily data older than this (covers long weekends) is stale


def _as_provider_dict(inst: Instrument) -> dict:
    return {"symbol": inst.provider_symbol, "asset_class": inst.asset_class, "timezone": inst.timezone,
            "currency": inst.currency, "meta": inst.meta or {}}


def freshness(provider_id: str, latest: datetime | None, now: datetime | None = None) -> str:
    if provider_id in DEMO_PROVIDERS:
        return "demo"
    if latest is None:
        return "unavailable"
    return "stale" if (now or datetime.now(timezone.utc)) - latest > STALE_AFTER else "ok"


def market_status(asset_class: str, tz: str, now: datetime | None = None) -> str:
    """Session state from a simple calendar. Exchange holidays are not modelled yet."""
    now = now or datetime.now(timezone.utc)
    if asset_class == "crypto":
        return "open"
    local = now.astimezone(ZoneInfo(tz))
    if asset_class == "forex":
        return "closed" if local.weekday() == 5 or (local.weekday() == 6 and local.hour < 17) else "open"
    if local.weekday() >= 5:
        return "closed"
    return "open" if time(9, 30) <= local.time() < time(16, 0) else "closed"


# ---------------------------------------------------------------- ingestion

def ingest(db: Session, inst: Instrument, start: date, end: date) -> int:
    """Fetch daily bars from the routed provider, normalize, and insert any not already stored."""
    provider = provider_for(inst.asset_class)
    report = normalize_bars(provider.get_ohlcv(_as_provider_dict(inst), "1d", start, end), inst.timezone)
    if report.duplicates or report.out_of_order or report.invalid:
        log.warning("normalization issues", extra={"extra_fields": {
            "instrument": inst.symbol, "provider": provider.provider_id, "duplicates": report.duplicates,
            "out_of_order": report.out_of_order, "invalid": report.invalid}})
    if not report.bars:
        return 0
    existing = set(db.scalars(select(MarketBar.timestamp).where(
        MarketBar.instrument_id == inst.id, MarketBar.timeframe == "1d",
        MarketBar.timestamp >= report.bars[0].timestamp, MarketBar.timestamp <= report.bars[-1].timestamp)))
    new = [MarketBar(instrument_id=inst.id, timeframe="1d", timestamp=b.timestamp, open=b.open, high=b.high,
                     low=b.low, close=b.close, adjusted_close=b.adjusted_close, volume=b.volume,
                     provider_id=provider.provider_id) for b in report.bars if b.timestamp not in existing]
    db.add_all(new)
    db.commit()
    return len(new)


def ensure_history(db: Session, inst: Instrument) -> None:
    """Backfill on first access, then top up anything newer than the latest stored bar."""
    latest = db.scalar(select(func.max(MarketBar.timestamp)).where(
        MarketBar.instrument_id == inst.id, MarketBar.timeframe == "1d"))
    today = datetime.now(timezone.utc).date()
    start = EPOCH if latest is None else latest.date() + timedelta(days=1)
    if start <= today:
        ingest(db, inst, start, today)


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
    provider_id = df["provider_id"].iloc[-1] if not df.empty else provider_for(inst.asset_class).provider_id
    latest = df["time"].iloc[-1] if not df.empty else None
    bars = [BarOut(time=r.time, open=r.open, high=r.high, low=r.low, close=r.close, volume=r.volume)
            for r in df.itertuples()]
    return HistoryOut(instrument_id=inst.id, timeframe=timeframe, provider_id=provider_id,
                      freshness_status=freshness(provider_id, latest), bars=bars)


def get_quote(db: Session, inst: Instrument, commit: bool = True) -> QuoteOut:
    cache = get_cache()
    key = f"quote:{inst.id}"
    if cached := cache.get(key):
        return QuoteOut.model_validate(cached)

    provider = provider_for(inst.asset_class)
    pq = provider.get_quote(_as_provider_dict(inst))
    prev = pq.previous_close
    now = datetime.now(timezone.utc)
    db.add(MarketQuote(instrument_id=inst.id, price=pq.price, bid=pq.bid, ask=pq.ask, volume=pq.volume,
                       currency=pq.currency, market_timestamp=pq.market_timestamp, retrieved_at=now,
                       provider_id=provider.provider_id, freshness_status=pq.freshness_status))
    if commit:
        db.commit()
    quote = QuoteOut(
        instrument_id=inst.id, price=pq.price, previous_close=prev,
        change=None if prev is None else pq.price - prev,
        change_pct=None if prev is None else pq.price / prev - 1,
        currency=pq.currency, market_timestamp=pq.market_timestamp, retrieved_at=now,
        provider_id=provider.provider_id, freshness_status=pq.freshness_status,
        market_status=market_status(inst.asset_class, inst.timezone, now))
    cache.set(key, quote.model_dump(mode="json"), get_settings().quote_cache_seconds)
    return quote


def _periods_per_year(asset_class: str, timeframe: str) -> int:
    daily = 365 if asset_class == "crypto" else 252
    return {"1d": daily, "1w": 52, "1mo": 12}[timeframe]


def _f(v) -> float | None:
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)


def get_technicals(db: Session, inst: Instrument, timeframe: str = "1d") -> TechnicalsOut:
    df = _resample(_daily_frame(db, inst), timeframe)
    provider_id = df["provider_id"].iloc[-1] if not df.empty else provider_for(inst.asset_class).provider_id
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
                         freshness_status=freshness(provider_id, as_of), series=series)


def snapshot(db: Session, asset_classes: list[str] | None = None, spark_points: int = 30) -> list[SnapshotItem]:
    stmt = select(Instrument).where(Instrument.active.is_(True))
    if asset_classes:
        stmt = stmt.where(Instrument.asset_class.in_(asset_classes))
    items = []
    for inst in db.scalars(stmt.order_by(Instrument.asset_class, Instrument.symbol)):
        quote = get_quote(db, inst, commit=False)
        ensure_history(db, inst)
        closes = db.scalars(select(MarketBar.close).where(
            MarketBar.instrument_id == inst.id, MarketBar.timeframe == "1d")
            .order_by(MarketBar.timestamp.desc()).limit(spark_points)).all()
        items.append(SnapshotItem(instrument=InstrumentOut.model_validate(inst), quote=quote,
                                  sparkline=list(reversed(closes))))
    db.commit()  # one commit for all persisted quotes
    return items


def data_status(db: Session) -> DataStatusOut:
    providers = []
    for p in db.scalars(select(DataProvider).order_by(DataProvider.id)):
        latest, count = db.execute(select(func.max(MarketBar.timestamp), func.count()).where(
            MarketBar.provider_id == p.id)).one()
        providers.append(ProviderStatus(id=p.id, provider_type=p.provider_type, enabled=p.enabled,
                                        description=p.description, license_metadata=p.license_metadata or {},
                                        latest_bar=latest, bar_count=count))
    demo = any(p.enabled and p.id in DEMO_PROVIDERS for p in providers)
    return DataStatusOut(demo_mode=demo, checked_at=datetime.now(timezone.utc), providers=providers)
