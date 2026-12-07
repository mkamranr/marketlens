from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from app.models import Instrument


def search(db: Session, q: str, asset_class: str | None = None, limit: int = 20) -> list[Instrument]:
    stmt = select(Instrument).where(Instrument.active.is_(True))
    if asset_class:
        stmt = stmt.where(Instrument.asset_class == asset_class)
    q = q.strip()
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Instrument.symbol.ilike(like), Instrument.name.ilike(like)))
        rank = case(
            (Instrument.symbol.ilike(q), 0),
            (Instrument.symbol.ilike(f"{q}%"), 1),
            (Instrument.name.ilike(f"{q}%"), 2),
            else_=3,
        )
        stmt = stmt.order_by(rank, Instrument.symbol)
    else:
        stmt = stmt.order_by(Instrument.asset_class, Instrument.symbol)
    return list(db.scalars(stmt.limit(limit)))


def get(db: Session, instrument_id: str) -> Instrument | None:
    return db.get(Instrument, instrument_id)
