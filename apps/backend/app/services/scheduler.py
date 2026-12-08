"""In-process job scheduler: one background thread runs due jobs one after another and records every run.

Job settings (enabled, interval) live in system_settings and are edited from the admin console; defaults are
below. A job is due when it is enabled and its last run started at least `interval_minutes` ago. Manual runs
use the same lock, so a job never runs twice at the same time.
"""

import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models import JobRun, Notification, ResearchRun, SystemSetting, UserSession, WatchlistItem

log = logging.getLogger("marketlens.scheduler")
SETTINGS_KEY = "scheduler.jobs"
TICK_S = 30
_locks: dict[str, threading.Lock] = {}


def _market_sync(db: Session) -> dict:
    from app.services import market_data
    return {"bars_added": sum(market_data.sync_all(db).values())}


def _news_sync(db: Session) -> dict:
    from app.services import news
    res = news.sync_all(db)
    return {"sources": len(res), "added": sum(r.get("added", 0) or 0 for r in res.values())}


def _forecast_outcomes(db: Session) -> dict:
    from app.services import forecasting
    return {"scored": forecasting.evaluate_outcomes(db)}


def _alerts(db: Session) -> dict:
    from app.services import alerts
    return alerts.evaluate(db)


def _watchlist_research(db: Session) -> dict:
    """Quick research for watched instruments without a run in the last day (sequential, capped per run)."""
    from app.services import research
    cap = int(job_settings(db)["watchlist_research"].get("max_runs", 3))
    since = datetime.now(timezone.utc) - timedelta(days=1)
    recent = set(db.scalars(select(ResearchRun.instrument_id).where(ResearchRun.started_at >= since)))
    ids = [i for i in dict.fromkeys(db.scalars(select(WatchlistItem.instrument_id))) if i not in recent][:cap]
    runs = []
    for iid in ids:
        run, _ = research.create_run(db, iid, "quick", ["5d", "30d"], None)
        runs.append(run.id)
    for rid in runs:
        research.execute_run(rid)
    return {"runs": len(runs)}


def _cleanup(db: Session) -> dict:
    now = datetime.now(timezone.utc)
    out = {
        "sessions": db.execute(delete(UserSession).where(UserSession.expires_at < now)).rowcount,
        "notifications": db.execute(delete(Notification).where(Notification.read_at.is_not(None),
                                                               Notification.created_at < now - timedelta(days=90))).rowcount,
        "job_runs": db.execute(delete(JobRun).where(JobRun.started_at < now - timedelta(days=30))).rowcount,
    }
    db.commit()
    return out


# name: (function, default interval minutes, enabled by default, description)
JOBS = {
    "market_sync": (_market_sync, 30, True, "Top up daily bars from real market-data providers"),
    "news_sync": (_news_sync, 60, True, "Collect news from the enabled sources"),
    "alerts_evaluate": (_alerts, 15, True, "Check price and data-staleness alerts"),
    "forecast_outcomes": (_forecast_outcomes, 360, True, "Score forecasts whose horizon has elapsed"),
    "watchlist_research": (_watchlist_research, 1440, False,
                           "Quick research for watched instruments not researched in the last day (uses the LLM)"),
    "cleanup": (_cleanup, 1440, True, "Remove expired sessions, old read notifications and old job history"),
}


def job_settings(db: Session) -> dict[str, dict]:
    row = db.get(SystemSetting, SETTINGS_KEY)
    stored = (row.value_json if row else None) or {}
    out = {}
    for name, (_, interval, enabled, _) in JOBS.items():
        if name == "market_sync":
            minutes = get_settings().market_sync_interval_minutes
            interval, enabled = (minutes, True) if minutes > 0 else (interval, False)
        out[name] = {"enabled": enabled, "interval_minutes": interval, **stored.get(name, {})}
    return out


def update(db: Session, name: str, changes: dict) -> dict:
    if name not in JOBS:
        raise LookupError("unknown job")
    row = db.get(SystemSetting, SETTINGS_KEY) or SystemSetting(key=SETTINGS_KEY, value_json={})
    stored = dict(row.value_json or {})
    stored[name] = {**stored.get(name, {}), **changes}
    row.value_json = stored
    db.add(row)
    return job_settings(db)[name]


def _last_run(db: Session, name: str) -> JobRun | None:
    return db.scalar(select(JobRun).where(JobRun.job == name).order_by(JobRun.started_at.desc()).limit(1))


def overview(db: Session) -> list[dict]:
    settings = job_settings(db)
    out = []
    for name, (_, _, _, description) in JOBS.items():
        cfg, last = settings[name], _last_run(db, name)
        next_due = None
        if cfg["enabled"]:
            next_due = last.started_at + timedelta(minutes=cfg["interval_minutes"]) if last else datetime.now(timezone.utc)
        out.append({"job": name, "description": description, **cfg, "next_due": next_due,
                    "running": _locks.get(name, threading.Lock()).locked(),
                    "last_run": _view(last) if last else None})
    return out


def _view(r: JobRun) -> dict:
    return {"id": r.id, "job": r.job, "trigger": r.trigger, "status": r.status, "started_at": r.started_at,
            "finished_at": r.finished_at, "detail": r.detail}


def history(db: Session, job: str | None, limit: int) -> list[dict]:
    stmt = select(JobRun).order_by(JobRun.started_at.desc()).limit(limit)
    if job:
        stmt = stmt.where(JobRun.job == job)
    return [_view(r) for r in db.scalars(stmt)]


def run_job(name: str, trigger: str = "manual") -> str:
    """Run one job now in the calling thread. Returns its status (ok | failed | busy)."""
    lock = _locks.setdefault(name, threading.Lock())
    if not lock.acquire(blocking=False):
        return "busy"
    factory = get_session_factory()
    try:
        with factory() as db:
            rec = JobRun(job=name, trigger=trigger, status="running", detail={})
            db.add(rec)
            db.commit()
            rec_id = rec.id
        try:
            with factory() as db:
                detail, status = JOBS[name][0](db), "ok"
        except Exception as e:
            log.exception("job failed", extra={"extra_fields": {"job": name}})
            detail, status = {"error": f"{type(e).__name__}: {e}"[:500]}, "failed"
        with factory() as db:
            rec = db.get(JobRun, rec_id)
            rec.status, rec.detail, rec.finished_at = status, detail, datetime.now(timezone.utc)
            db.commit()
        return status
    finally:
        lock.release()


def due_jobs(db: Session, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    due = []
    for name, cfg in job_settings(db).items():
        last = _last_run(db, name)
        if cfg["enabled"] and (last is None or now - last.started_at >= timedelta(minutes=cfg["interval_minutes"])):
            due.append(name)
    return due


def loop(stop: threading.Event) -> None:
    if stop.wait(5):  # let startup finish first
        return
    while True:
        try:
            with get_session_factory()() as db:
                names = due_jobs(db)
            for name in names:
                if stop.is_set():
                    return
                run_job(name, "schedule")
        except Exception:
            log.exception("scheduler tick failed")
        if stop.wait(TICK_S):
            return


def start() -> threading.Event:
    stop = threading.Event()
    with get_session_factory()() as db:  # runs left 'running' by a restart can never finish
        for r in db.scalars(select(JobRun).where(JobRun.status == "running")):
            r.status, r.finished_at, r.detail = "failed", datetime.now(timezone.utc), {"error": "interrupted by restart"}
        db.commit()
    threading.Thread(target=loop, args=(stop,), name="scheduler", daemon=True).start()
    return stop
