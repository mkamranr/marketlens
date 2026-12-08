"""Research worker: executes queued research runs outside the API process.

Run with `python -m app.worker` and set RESEARCH_EXECUTOR=worker for both the API and the worker. Runs are claimed
atomically, so several workers can share one database. On SIGTERM the worker stops claiming and exits; runs it was
executing are requeued at the next start and resume from their LangGraph checkpoints. The worker also hosts the
job scheduler when SCHEDULER_ENABLED is true (set it false on the API then).
"""

import logging
import signal
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.models import SystemSetting
from app.services import research, scheduler

log = logging.getLogger("marketlens.worker")
POLL_S = 2.0


def heartbeat(active: int) -> None:
    with get_session_factory()() as db:
        key = research.WORKER_HEARTBEAT_KEY
        row = db.get(SystemSetting, key) or SystemSetting(key=key, value_json={})
        row.value_json = {"at": datetime.now(timezone.utc).isoformat(), "active_runs": active,
                          "concurrency": get_settings().worker_concurrency}
        db.merge(row)
        db.commit()


def fill(pool: ThreadPoolExecutor, running: set[Future], capacity: int) -> int:
    """Claim queued runs until the pool is full; returns how many were started."""
    started = 0
    while len(running) < capacity:
        with get_session_factory()() as db:
            rid = research.claim_next(db)
        if rid is None:
            break
        log.info("research run claimed", extra={"extra_fields": {"run": rid}})
        fut = pool.submit(research.execute_run, rid)
        running.add(fut)
        fut.add_done_callback(running.discard)
        started += 1
    return started


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    with get_session_factory()() as db:
        if n := research.requeue_interrupted(db):
            log.info("requeued interrupted research runs", extra={"extra_fields": {"runs": n}})
    sched_stop = scheduler.start() if settings.scheduler_enabled else None
    capacity = max(1, settings.worker_concurrency)
    pool = ThreadPoolExecutor(max_workers=capacity, thread_name_prefix="research")
    running: set[Future] = set()
    log.info("worker started", extra={"extra_fields": {"concurrency": capacity, "scheduler": bool(sched_stop)}})
    while not stop.is_set():
        try:
            fill(pool, running, capacity)
            heartbeat(len(running))
        except Exception:
            log.exception("worker loop failed")
        stop.wait(POLL_S)
    log.info("worker stopping", extra={"extra_fields": {"active_runs": len(running)}})
    if sched_stop:
        sched_stop.set()
    pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
