"""Research worker: queued runs are claimed atomically and executed outside the API."""

from concurrent.futures import ThreadPoolExecutor, wait

import pytest

from tests.conftest import ADMIN


@pytest.fixture
def worker_mode(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "research_executor", "worker")


def test_worker_mode_queues_and_worker_executes(worker_mode, client, instrument_id, db):
    from app import worker
    from app.models import ResearchRun
    from app.services import research

    run_id = client.post("/api/v1/research", json={"instrument_id": instrument_id("MSFT"), "mode": "quick",
                                                   "horizons": ["5d"]}).json()["id"]
    assert client.get(f"/api/v1/research/{run_id}").json()["status"] == "queued"  # API did not execute it

    health = client.get("/api/v1/admin/system/health", headers=ADMIN).json()["research_executor"]
    assert health["executor"] == "worker" and health["queued_runs"] >= 1 and health["alive"] is False

    running: set = set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert worker.fill(pool, running, capacity=1) == 1
        assert worker.fill(pool, running, capacity=1) == 0  # pool full: nothing more claimed
        wait(list(running))
    worker.heartbeat(0)
    db.expire_all()
    assert db.get(ResearchRun, run_id).status == "completed"
    assert research.claim_next(db) is None
    health = client.get("/api/v1/admin/system/health", headers=ADMIN).json()["research_executor"]
    assert health["alive"] is True and health["active_runs"] == 0


def test_claim_is_exclusive_and_interrupted_runs_requeue(worker_mode, client, instrument_id, db):
    from app.models import ResearchRun
    from app.services import research

    run_id = client.post("/api/v1/research", json={"instrument_id": instrument_id("AMZN"), "mode": "quick",
                                                   "horizons": ["5d"]}).json()["id"]
    assert research.claim_next(db) == run_id
    assert research.claim_next(db) is None  # a second worker cannot take the same run
    assert research.requeue_interrupted(db) >= 1  # worker stopped mid-run
    db.expire_all()
    assert db.get(ResearchRun, run_id).status == "queued"
    research.claim_next(db)
    research.execute_run(run_id)  # resumes and finishes
    db.expire_all()
    assert db.get(ResearchRun, run_id).status == "completed"
