"""Alert rules and in-app notifications.

Price and data-staleness rules are checked against the latest stored daily bar by the scheduler; they fire once
when the condition becomes true and re-arm when it clears. Outlook-change and material-news rules are checked
when a research run finishes (materiality is assessed by the news agent during research). Every notification
records its trigger condition, timestamp and a link; a dedupe key stops the same event notifying twice.
"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import AlertRule, EvidenceItem, Instrument, Notification, ResearchRun
from app.services import market_data

PRICE_KINDS = ("price_above", "price_below")
KINDS = (*PRICE_KINDS, "data_stale", "outlook_change", "material_news")


class AlertError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clean_params(kind: str, params: dict) -> dict:
    if kind not in KINDS:
        raise AlertError(f"kind must be one of {KINDS}")
    if kind in PRICE_KINDS:
        try:
            threshold = float(params.get("threshold"))
        except (TypeError, ValueError):
            raise AlertError("price alerts need a numeric threshold") from None
        if threshold <= 0:
            raise AlertError("threshold must be positive")
        return {"threshold": threshold}
    return {}


def describe(rule: AlertRule, symbol: str) -> str:
    return {"price_above": f"{symbol} closes at or above {rule.params.get('threshold')}",
            "price_below": f"{symbol} closes at or below {rule.params.get('threshold')}",
            "data_stale": f"{symbol} market data becomes stale",
            "outlook_change": f"a new {symbol} research report changes the outlook label",
            "material_news": f"a new {symbol} research report cites high-materiality news"}[rule.kind]


def notify(db: Session, user_id: str, kind: str, title: str, body: str, condition: str, link: str | None,
           dedupe_key: str, alert_id: str | None = None, instrument_id: str | None = None) -> bool:
    """Insert a notification unless this user already has one with the same dedupe key."""
    if db.scalar(select(Notification.id).where(Notification.user_id == user_id, Notification.dedupe_key == dedupe_key)):
        return False
    try:
        with db.begin_nested():
            db.add(Notification(user_id=user_id, kind=kind, title=title[:300], body=body[:2000],
                                trigger_condition=condition[:500], link=link, dedupe_key=dedupe_key[:200],
                                alert_id=alert_id, instrument_id=instrument_id))
    except IntegrityError:  # a concurrent writer got there first
        return False
    return True


def _rules(db: Session, kinds, instrument_id: str | None = None) -> list[tuple[AlertRule, Instrument]]:
    stmt = (select(AlertRule, Instrument).join(Instrument, Instrument.id == AlertRule.instrument_id)
            .where(AlertRule.active.is_(True), AlertRule.kind.in_(kinds)))
    if instrument_id:
        stmt = stmt.where(AlertRule.instrument_id == instrument_id)
    return list(db.execute(stmt).all())


def evaluate(db: Session) -> dict:
    """Check price and staleness rules against the latest stored bars."""
    fired = checked = 0
    now = _now()
    for rule, inst in _rules(db, (*PRICE_KINDS, "data_stale")):
        bar = market_data._latest_bar(db, inst)
        checked += 1
        if rule.kind == "data_stale":
            status = market_data.freshness(market_data.current_provider_id(db, inst), bar.timestamp if bar else None, now,
                                           inst=inst)
            condition = status in ("stale", "unavailable")
            detail = f"Freshness is {status}" + (f"; latest bar {bar.timestamp:%Y-%m-%d %H:%M} UTC." if bar else ".")
            event = bar.timestamp.isoformat() if bar else "none"
        else:
            if bar is None:
                continue
            threshold = rule.params["threshold"]
            condition = bar.close >= threshold if rule.kind == "price_above" else bar.close <= threshold
            detail = f"Close {bar.close:.4g} {inst.currency} on {bar.timestamp:%Y-%m-%d} (threshold {threshold:g})."
            event = bar.timestamp.isoformat()
        if condition and rule.armed:
            cond = describe(rule, inst.symbol)
            if notify(db, rule.user_id, rule.kind, f"{inst.symbol}: {cond.removeprefix(inst.symbol + ' ')}", detail,
                      cond, f"/instruments/{inst.id}", f"alert:{rule.id}:{event}", rule.id, inst.id):
                fired += 1
            rule.armed, rule.last_triggered_at = False, now
        elif not condition and not rule.armed:
            rule.armed = True
    db.commit()
    return {"checked": checked, "fired": fired}


def _labels(report: dict | None) -> dict[str, str]:
    return {o["horizon"]: o["label_text"] for o in (report or {}).get("outlooks", [])}


def research_finished(db: Session, run: ResearchRun) -> int:
    """Notify the run's creator, and owners of outlook-change / material-news rules for the instrument."""
    inst = db.get(Instrument, run.instrument_id)
    link = f"/research/{run.id}"
    sent = 0
    if run.created_by:
        sent += notify(db, run.created_by, "research_finished", f"{inst.symbol} research {run.status}",
                       f"{run.mode.capitalize()} research for {inst.symbol} finished with status '{run.status}'.",
                       f"a research run you started finishes", link, f"run:{run.id}", None, inst.id)
    if run.status in ("completed", "partial") and run.final_report_json:
        prev = db.scalar(select(ResearchRun).where(
            ResearchRun.instrument_id == run.instrument_id, ResearchRun.id != run.id,
            ResearchRun.final_report_json.is_not(None), ResearchRun.started_at < run.started_at)
            .order_by(ResearchRun.started_at.desc()).limit(1))
        new, old = _labels(run.final_report_json), _labels(prev.final_report_json if prev else None)
        changes = [f"{h}: {old[h]} → {new[h]}" for h in new if h in old and old[h] != new[h]]
        news = list(db.scalars(select(EvidenceItem).where(EvidenceItem.research_run_id == run.id,
                                                          EvidenceItem.source_type == "news",
                                                          EvidenceItem.materiality == "high")))
        for rule, _ in _rules(db, ("outlook_change", "material_news"), inst.id):
            cond = describe(rule, inst.symbol)
            if rule.kind == "outlook_change" and changes:
                sent += notify(db, rule.user_id, rule.kind, f"{inst.symbol}: outlook changed",
                               "; ".join(changes), cond, link, f"alert:{rule.id}:{run.id}", rule.id, inst.id)
            elif rule.kind == "material_news" and news:
                sent += notify(db, rule.user_id, rule.kind, f"{inst.symbol}: high-materiality news",
                               " | ".join(e.claim[:300] for e in news[:3]), cond, link,
                               f"alert:{rule.id}:{run.id}", rule.id, inst.id)
            else:
                continue
            rule.last_triggered_at = _now()
    db.commit()
    return sent
