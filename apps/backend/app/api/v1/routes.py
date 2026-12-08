from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import require
from app.core.cache import get_cache
from app.db.session import get_db
from app.models import Instrument
from app.schemas import DataStatusOut, HistoryOut, InstrumentOut, QuoteOut, SnapshotItem, TechnicalsOut
from app.services import instruments as instrument_service
from app.services import market_data

public_router = APIRouter(prefix="/api/v1")  # no sign-in: health checks
router = APIRouter(prefix="/api/v1", dependencies=[Depends(require("readonly"))])
Timeframe = Literal["1d", "1w", "1mo"]
AssetClass = Literal["equity", "etf", "index", "crypto", "forex", "commodity"]


def _instrument(instrument_id: str, db: Session = Depends(get_db)) -> Instrument:
    inst = instrument_service.get(db, instrument_id)
    if inst is None:
        raise HTTPException(404, "instrument not found")
    return inst


@public_router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    cache = get_cache()
    redis_ok = cache.ping()
    return {"status": "ok" if db_ok and redis_ok else "degraded", "database": db_ok,
            "cache": {"backend": cache.backend, "ok": redis_ok}, "time": datetime.now(timezone.utc)}


@router.get("/instruments/search", response_model=list[InstrumentOut])
def search_instruments(q: str = Query("", max_length=64), asset_class: AssetClass | None = None,
                       limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    return instrument_service.search(db, q, asset_class, limit)


@router.get("/instruments/{instrument_id}", response_model=InstrumentOut)
def get_instrument(inst: Instrument = Depends(_instrument)):
    return inst


@router.get("/instruments/{instrument_id}/quote", response_model=QuoteOut)
def get_quote(inst: Instrument = Depends(_instrument), db: Session = Depends(get_db)):
    return market_data.get_quote(db, inst)


@router.get("/instruments/{instrument_id}/history", response_model=HistoryOut)
def get_history(timeframe: Timeframe = "1d", start: datetime | None = None, end: datetime | None = None,
                inst: Instrument = Depends(_instrument), db: Session = Depends(get_db)):
    for name, value in (("start", start), ("end", end)):
        if value is not None and value.tzinfo is None:
            raise HTTPException(422, f"'{name}' must include a timezone, e.g. 2026-01-01T00:00:00Z")
    if start and end and start > end:
        raise HTTPException(422, "'start' must be before 'end'")
    return market_data.get_history(db, inst, timeframe, start, end)


@router.get("/instruments/{instrument_id}/technicals", response_model=TechnicalsOut)
def get_technicals(timeframe: Timeframe = "1d", inst: Instrument = Depends(_instrument),
                   db: Session = Depends(get_db)):
    return market_data.get_technicals(db, inst, timeframe)


@router.get("/market/snapshot", response_model=list[SnapshotItem])
def market_snapshot(asset_class: list[AssetClass] = Query(default=[]), db: Session = Depends(get_db)):
    return market_data.snapshot(db, list(asset_class) or None)


@router.get("/system/data-status", response_model=DataStatusOut)
def data_status(db: Session = Depends(get_db)):
    return market_data.data_status(db)
