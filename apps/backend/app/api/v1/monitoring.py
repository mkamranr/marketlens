"""Watchlists, alert rules and in-app notifications. Every user sees and changes only their own."""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require
from app.db.session import get_db
from app.models import AlertRule, Instrument, Notification, ResearchRun, User, Watchlist, WatchlistItem
from app.services import alerts, market_data
from app.services.market_data import DataUnavailable

router = APIRouter(prefix="/api/v1")
Reader, Writer = Depends(require("readonly")), Depends(require("standard"))


def _instrument(db: Session, instrument_id: str) -> Instrument:
    inst = db.get(Instrument, instrument_id)
    if inst is None or not inst.active:
        raise HTTPException(404, "instrument not found")
    return inst


# ---------------------------------------------------------------- watchlists

class WatchlistIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ItemIn(BaseModel):
    instrument_id: str


def _own_watchlist(db: Session, user: User, watchlist_id: str) -> Watchlist:
    wl = db.get(Watchlist, watchlist_id)
    if wl is None or wl.user_id != user.id:
        raise HTTPException(404, "watchlist not found")
    return wl


def _latest_outlook(db: Session, instrument_id: str) -> dict | None:
    run = db.scalar(select(ResearchRun).where(ResearchRun.instrument_id == instrument_id,
                                              ResearchRun.final_report_json.is_not(None))
                    .order_by(ResearchRun.started_at.desc()).limit(1))
    if run is None:
        return None
    outlooks = run.final_report_json.get("outlooks", [])
    return {"run_id": run.id, "generated_at": run.final_report_json.get("generated_at"), "status": run.status,
            "outlooks": [{"horizon": o["horizon"], "label": o["label"], "label_text": o["label_text"]} for o in outlooks]}


def _watchlist_view(db: Session, wl: Watchlist) -> dict:
    rows = db.execute(select(WatchlistItem, Instrument).join(Instrument, Instrument.id == WatchlistItem.instrument_id)
                      .where(WatchlistItem.watchlist_id == wl.id).order_by(Instrument.symbol)).all()
    items = []
    for item, inst in rows:
        try:
            quote = market_data.get_quote(db, inst, commit=False).model_dump(mode="json")
        except DataUnavailable:
            quote = None
        items.append({"instrument": {"id": inst.id, "symbol": inst.symbol, "name": inst.name,
                                     "asset_class": inst.asset_class, "currency": inst.currency},
                      "added_at": item.added_at, "quote": quote, "latest_research": _latest_outlook(db, inst.id)})
    db.commit()
    return {"id": wl.id, "name": wl.name, "created_at": wl.created_at, "items": items}


@router.get("/watchlists")
def list_watchlists(db: Session = Depends(get_db), user: User = Writer):
    return [_watchlist_view(db, wl) for wl in
            db.scalars(select(Watchlist).where(Watchlist.user_id == user.id).order_by(Watchlist.created_at))]


@router.post("/watchlists", status_code=201)
def create_watchlist(body: WatchlistIn, db: Session = Depends(get_db), user: User = Writer):
    wl = Watchlist(user_id=user.id, name=body.name.strip())
    db.add(wl)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(422, "you already have a watchlist with this name") from None
    return _watchlist_view(db, wl)


@router.patch("/watchlists/{watchlist_id}")
def rename_watchlist(watchlist_id: str, body: WatchlistIn, db: Session = Depends(get_db), user: User = Writer):
    wl = _own_watchlist(db, user, watchlist_id)
    wl.name = body.name.strip()
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(422, "you already have a watchlist with this name") from None
    return _watchlist_view(db, wl)


@router.delete("/watchlists/{watchlist_id}", status_code=204)
def delete_watchlist(watchlist_id: str, db: Session = Depends(get_db), user: User = Writer):
    wl = _own_watchlist(db, user, watchlist_id)
    db.execute(delete(WatchlistItem).where(WatchlistItem.watchlist_id == wl.id))
    db.delete(wl)
    db.commit()


@router.post("/watchlists/{watchlist_id}/items", status_code=201)
def add_item(watchlist_id: str, body: ItemIn, db: Session = Depends(get_db), user: User = Writer):
    wl = _own_watchlist(db, user, watchlist_id)
    inst = _instrument(db, body.instrument_id)
    if not db.get(WatchlistItem, (wl.id, inst.id)):
        db.add(WatchlistItem(watchlist_id=wl.id, instrument_id=inst.id))
        db.commit()
    return _watchlist_view(db, wl)


@router.delete("/watchlists/{watchlist_id}/items/{instrument_id}", status_code=204)
def remove_item(watchlist_id: str, instrument_id: str, db: Session = Depends(get_db), user: User = Writer):
    wl = _own_watchlist(db, user, watchlist_id)
    db.execute(delete(WatchlistItem).where(WatchlistItem.watchlist_id == wl.id,
                                           WatchlistItem.instrument_id == instrument_id))
    db.commit()


# ---------------------------------------------------------------- alerts

class AlertIn(BaseModel):
    instrument_id: str
    kind: Literal[alerts.KINDS]  # type: ignore[valid-type]
    params: dict = Field(default_factory=dict)


class AlertUpdate(BaseModel):
    active: bool | None = None
    params: dict | None = None


def _alert_view(rule: AlertRule, inst: Instrument) -> dict:
    return {"id": rule.id, "instrument": {"id": inst.id, "symbol": inst.symbol, "name": inst.name},
            "kind": rule.kind, "params": rule.params, "condition": alerts.describe(rule, inst.symbol),
            "active": rule.active, "armed": rule.armed, "last_triggered_at": rule.last_triggered_at,
            "created_at": rule.created_at}


def _own_alert(db: Session, user: User, alert_id: str) -> AlertRule:
    rule = db.get(AlertRule, alert_id)
    if rule is None or rule.user_id != user.id:
        raise HTTPException(404, "alert not found")
    return rule


@router.get("/alerts")
def list_alerts(instrument_id: str | None = None, db: Session = Depends(get_db), user: User = Writer):
    stmt = (select(AlertRule, Instrument).join(Instrument, Instrument.id == AlertRule.instrument_id)
            .where(AlertRule.user_id == user.id))
    if instrument_id:
        stmt = stmt.where(AlertRule.instrument_id == instrument_id)
    return [_alert_view(r, i) for r, i in db.execute(stmt.order_by(Instrument.symbol, AlertRule.created_at))]


@router.post("/alerts", status_code=201)
def create_alert(body: AlertIn, db: Session = Depends(get_db), user: User = Writer):
    inst = _instrument(db, body.instrument_id)
    try:
        params = alerts.clean_params(body.kind, body.params)
    except alerts.AlertError as e:
        raise HTTPException(422, str(e)) from e
    if db.scalar(select(func.count()).select_from(AlertRule).where(AlertRule.user_id == user.id)) >= 200:
        raise HTTPException(422, "alert limit reached (200)")
    rule = AlertRule(user_id=user.id, instrument_id=inst.id, kind=body.kind, params=params)
    db.add(rule)
    db.commit()
    return _alert_view(rule, inst)


@router.patch("/alerts/{alert_id}")
def update_alert(alert_id: str, body: AlertUpdate, db: Session = Depends(get_db), user: User = Writer):
    rule = _own_alert(db, user, alert_id)
    if body.params is not None:
        try:
            rule.params = alerts.clean_params(rule.kind, body.params)
        except alerts.AlertError as e:
            raise HTTPException(422, str(e)) from e
        rule.armed = True
    if body.active is not None:
        rule.active = body.active
        rule.armed = rule.armed or body.active
    db.commit()
    return _alert_view(rule, db.get(Instrument, rule.instrument_id))


@router.delete("/alerts/{alert_id}", status_code=204)
def delete_alert(alert_id: str, db: Session = Depends(get_db), user: User = Writer):
    db.delete(_own_alert(db, user, alert_id))
    db.commit()


# ---------------------------------------------------------------- notifications

def _note_view(n: Notification) -> dict:
    return {"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "trigger_condition": n.trigger_condition,
            "link": n.link, "instrument_id": n.instrument_id, "alert_id": n.alert_id, "created_at": n.created_at,
            "read_at": n.read_at}


@router.get("/notifications")
def list_notifications(unread: bool = False, limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db),
                       user: User = Reader):
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    unread_count = db.scalar(select(func.count()).select_from(Notification)
                             .where(Notification.user_id == user.id, Notification.read_at.is_(None)))
    return {"unread": unread_count,
            "items": [_note_view(n) for n in db.scalars(stmt.order_by(Notification.created_at.desc()).limit(limit))]}


@router.post("/notifications/{notification_id}/read", status_code=204)
def mark_read(notification_id: str, db: Session = Depends(get_db), user: User = Reader):
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != user.id:
        raise HTTPException(404, "notification not found")
    n.read_at = n.read_at or datetime.now(timezone.utc)
    db.commit()


@router.post("/notifications/read-all", status_code=204)
def mark_all_read(db: Session = Depends(get_db), user: User = Reader):
    db.execute(update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
               .values(read_at=datetime.now(timezone.utc)))
    db.commit()
