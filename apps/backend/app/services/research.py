"""Research runs: create, execute in the background, resume after restart, and read back."""

import logging
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.graphs.checkpoint import open_checkpointer
from app.graphs.research import EDGES, GRAPH_VERSION, LABELS, STEPS, build_graph
from app.models import AgentRun, EvidenceItem, Instrument, NewsArticle, ResearchRun, SystemSetting
from app.services import alerts

log = logging.getLogger(__name__)

HORIZONS = ("1d", "5d", "10d", "30d", "90d", "6m")
MODES = ("quick", "standard")


class ResearchError(ValueError):
    pass


def create_run(db: Session, instrument_id: str, mode: str, horizons: list[str], idempotency_key: str | None,
               created_by: str | None = None) -> tuple[ResearchRun, bool]:
    """Returns (run, created). An existing run is returned for a repeated idempotency key."""
    if idempotency_key:
        existing = db.scalar(select(ResearchRun).where(ResearchRun.idempotency_key == idempotency_key))
        if existing:
            return existing, False
    inst = db.get(Instrument, instrument_id)
    if inst is None or not inst.active:
        raise ResearchError("instrument not found")
    if mode not in MODES:
        raise ResearchError(f"mode must be one of {MODES}")
    if bad := [h for h in horizons if h not in HORIZONS]:
        raise ResearchError(f"unsupported horizons {bad}; allowed: {HORIZONS}")
    run = ResearchRun(instrument_id=inst.id, mode=mode, horizons=list(dict.fromkeys(horizons)), status="queued",
                      graph_version=GRAPH_VERSION, idempotency_key=idempotency_key, warnings=[], created_by=created_by)
    db.add(run)
    db.flush()
    for name, _, _ in STEPS:
        db.add(AgentRun(research_run_id=run.id, agent_name=name, status="pending"))
    db.commit()
    return run, True


def execute_run(run_id: str) -> None:
    """Run (or resume) the research graph. Safe to call from a background thread."""
    factory = get_session_factory()
    with factory() as db:
        run = db.get(ResearchRun, run_id)
        if run is None or run.status in ("completed", "partial", "failed"):
            return
        run.status = "running"
        db.commit()
        initial = {"run_id": run.id, "instrument_id": run.instrument_id, "mode": run.mode, "horizons": run.horizons,
                   "agent_results": {}, "warnings": [], "missing_data": []}
    config = {"configurable": {"thread_id": run_id}}
    try:
        with open_checkpointer() as saver:
            graph = build_graph(saver)
            snapshot = graph.get_state(config)
            graph.invoke(None if snapshot.next else initial, config)
    except Exception as e:
        log.exception("research run crashed", extra={"extra_fields": {"run": run_id}})
        with factory() as db:
            run = db.get(ResearchRun, run_id)
            run.status, run.completed_at = "failed", datetime.now(timezone.utc)
            run.warnings = [*(run.warnings or []), f"Run crashed: {type(e).__name__}: {e}"]
            db.commit()
        _notify(run_id)
        return
    with factory() as db:  # graph ended without writing a report (e.g. report step failed)
        run = db.get(ResearchRun, run_id)
        if run.status == "running":
            run.status, run.completed_at = "failed", datetime.now(timezone.utc)
            db.commit()
    _notify(run_id)


def _notify(run_id: str) -> None:
    try:
        with get_session_factory()() as db:
            alerts.research_finished(db, db.get(ResearchRun, run_id))
    except Exception:
        log.exception("research notifications failed", extra={"extra_fields": {"run": run_id}})


def runs_inline() -> bool:
    """True when the API executes research itself; False when a separate worker claims queued runs."""
    return get_settings().research_executor == "inline"


def claim_next(db: Session) -> str | None:
    """Atomically move the oldest queued run to 'running' and return its id (safe with several workers)."""
    while True:
        rid = db.scalar(select(ResearchRun.id).where(ResearchRun.status == "queued")
                        .order_by(ResearchRun.started_at).limit(1))
        if rid is None:
            return None
        claimed = db.execute(update(ResearchRun).where(ResearchRun.id == rid, ResearchRun.status == "queued")
                             .values(status="running")).rowcount
        db.commit()
        if claimed == 1:
            return rid


WORKER_HEARTBEAT_KEY = "worker.heartbeat"
WORKER_STALE_S = 60


def worker_status(db: Session) -> dict:
    """Executor mode, queue length and (worker mode) whether a worker has reported in recently."""
    queued = db.scalar(select(func.count()).select_from(ResearchRun).where(ResearchRun.status == "queued"))
    out = {"executor": get_settings().research_executor, "queued_runs": queued}
    if not runs_inline():
        row = db.get(SystemSetting, WORKER_HEARTBEAT_KEY)
        beat = (row.value_json if row else None) or {}
        at = datetime.fromisoformat(beat["at"]) if beat.get("at") else None
        out.update(heartbeat_at=at, active_runs=beat.get("active_runs"),
                   alive=bool(at and (datetime.now(timezone.utc) - at).total_seconds() < WORKER_STALE_S))
    return out


def requeue_interrupted(db: Session) -> int:
    """Runs left 'running' by a stopped worker go back to the queue; they resume from their checkpoints."""
    n = db.execute(update(ResearchRun).where(ResearchRun.status == "running").values(status="queued")).rowcount
    db.commit()
    return n


def resume_interrupted() -> list[str]:
    """Re-run any research left queued/running by a restart; completed steps are reused from checkpoints."""
    with get_session_factory()() as db:
        ids = list(db.scalars(select(ResearchRun.id).where(ResearchRun.status.in_(("queued", "running")))))
        for rid in ids:
            db.get(ResearchRun, rid).status = "queued"
        db.commit()
    for rid in ids:
        execute_run(rid)
    return ids


def retry(db: Session, run_id: str, created_by: str | None = None) -> ResearchRun:
    old = db.get(ResearchRun, run_id)
    if old is None:
        raise ResearchError("run not found")
    if old.status not in ("failed", "partial"):
        raise ResearchError("only failed or partial runs can be retried")
    run, _ = create_run(db, old.instrument_id, old.mode, old.horizons, None, created_by=created_by)
    return run


def progress(db: Session, run: ResearchRun) -> dict:
    rows = {r.agent_name: r for r in db.scalars(select(AgentRun).where(AgentRun.research_run_id == run.id))}
    steps = []
    for name, label, _ in STEPS:
        r = rows.get(name)
        duration = None
        if r and r.started_at:
            end = r.completed_at or datetime.now(timezone.utc)
            duration = round((end - r.started_at).total_seconds(), 2)
        steps.append({"name": name, "label": label, "status": r.status if r else "pending",
                      "started_at": r.started_at if r else None, "completed_at": r.completed_at if r else None,
                      "duration_s": duration, "warnings": (r.warnings if r else []) or [],
                      "error": r.error_details if r else None,
                      "provider_id": r.provider_id if r else None, "model": r.model_id if r else None})
    return {"run_id": run.id, "status": run.status, "steps": steps, "edges": [list(e) for e in EDGES]}


def agents(db: Session, run_id: str) -> list[AgentRun]:
    rows = db.scalars(select(AgentRun).where(AgentRun.research_run_id == run_id)).all()
    order = {name: i for i, (name, _, _) in enumerate(STEPS)}
    return sorted(rows, key=lambda r: order.get(r.agent_name, 99))


def evidence(db: Session, run_id: str) -> list[dict]:
    rows = db.execute(select(EvidenceItem, NewsArticle)
                      .outerjoin(NewsArticle, NewsArticle.id == EvidenceItem.source_id)
                      .where(EvidenceItem.research_run_id == run_id)
                      .order_by(EvidenceItem.created_at)).all()
    return [{"id": e.id, "agent": e.agent_name, "agent_label": LABELS.get(e.agent_name, e.agent_name),
             "source_type": e.source_type, "source_id": e.source_id, "claim": e.claim, "sentiment": e.sentiment,
             "materiality": e.materiality, "impact_horizon": e.impact_horizon, "confidence": e.confidence,
             "supporting_excerpt": e.supporting_excerpt,
             "source": None if a is None else {"title": a.title, "publisher": a.publisher, "url": a.url,
                                               "published_at": a.published_at, "retrieved_at": a.retrieved_at,
                                               "trust_tier": a.trust_tier}}
            for e, a in rows]


def list_runs(db: Session, instrument_id: str | None, limit: int) -> list[tuple[ResearchRun, Instrument]]:
    stmt = select(ResearchRun, Instrument).join(Instrument, Instrument.id == ResearchRun.instrument_id)
    if instrument_id:
        stmt = stmt.where(ResearchRun.instrument_id == instrument_id)
    return list(db.execute(stmt.order_by(ResearchRun.started_at.desc()).limit(limit)).all())


def list_reports(db: Session, instrument_id: str | None, asset_class: str | None, limit: int) -> list[dict]:
    """Finished runs with a stored report, newest first, summarized for the Reports page."""
    stmt = (select(ResearchRun, Instrument).join(Instrument, Instrument.id == ResearchRun.instrument_id)
            .where(ResearchRun.final_report_json.is_not(None)))
    if instrument_id:
        stmt = stmt.where(ResearchRun.instrument_id == instrument_id)
    if asset_class:
        stmt = stmt.where(Instrument.asset_class == asset_class)
    out = []
    for run, inst in db.execute(stmt.order_by(ResearchRun.started_at.desc()).limit(limit)).all():
        rep = run.final_report_json
        out.append({"run_id": run.id, "instrument_id": inst.id, "symbol": inst.symbol, "name": inst.name,
                    "asset_class": inst.asset_class, "mode": run.mode, "status": run.status,
                    "generated_at": rep.get("generated_at"), "schema_version": rep.get("schema_version", 1),
                    "outlooks": [{"horizon": o["horizon"], "label": o["label"], "label_text": o["label_text"],
                                  "evidence_quality": o["evidence_quality"]["level"]} for o in rep.get("outlooks", [])],
                    "validation_passed": (rep.get("validation") or {}).get("passed", False),
                    "freshness_status": (rep.get("snapshot") or {}).get("freshness_status"),
                    "warnings": len(rep.get("warnings", []))})
    return out
