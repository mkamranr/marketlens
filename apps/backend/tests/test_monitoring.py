"""Watchlists, alerts, notifications, the scheduler and usage reporting."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ADMIN, PASSWORD


@pytest.fixture
def as_user(client):
    from app.main import app

    def make(email: str) -> TestClient:
        c = TestClient(app)
        assert c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
        return c
    return make


def _latest_close(db, iid):
    from app.models import Instrument
    from app.services import market_data

    inst = db.get(Instrument, iid)
    market_data.ensure_history(db, inst)
    return market_data._latest_bar(db, inst).close


def test_watchlists_are_private(as_user, client, instrument_id):
    std = as_user("standard@test.local")
    assert as_user("readonly@test.local").get("/api/v1/watchlists").status_code == 403
    r = std.post("/api/v1/watchlists", json={"name": "Tech"})
    assert r.status_code == 201
    wl = r.json()["id"]
    assert std.post("/api/v1/watchlists", json={"name": "Tech"}).status_code == 422
    r = std.post(f"/api/v1/watchlists/{wl}/items", json={"instrument_id": instrument_id("MSFT")})
    item = r.json()["items"][0]
    assert item["instrument"]["symbol"] == "MSFT" and item["quote"]["price"] > 0
    assert std.post(f"/api/v1/watchlists/{wl}/items", json={"instrument_id": "nope"}).status_code == 404
    std.post(f"/api/v1/watchlists/{wl}/items", json={"instrument_id": instrument_id("MSFT")})  # idempotent
    assert len(std.get("/api/v1/watchlists").json()[0]["items"]) == 1

    # Another user can neither see nor change it.
    assert all(w["id"] != wl for w in client.get("/api/v1/watchlists").json())
    assert client.post(f"/api/v1/watchlists/{wl}/items", json={"instrument_id": instrument_id("SPY")}).status_code == 404
    assert client.delete(f"/api/v1/watchlists/{wl}").status_code == 404

    assert std.patch(f"/api/v1/watchlists/{wl}", json={"name": "Megacaps"}).json()["name"] == "Megacaps"
    assert std.delete(f"/api/v1/watchlists/{wl}/items/{instrument_id('MSFT')}").status_code == 204
    assert std.delete(f"/api/v1/watchlists/{wl}").status_code == 204
    assert std.get("/api/v1/watchlists").json() == []


def test_price_alert_fires_once_and_rearms(as_user, instrument_id, db):
    from app.services import alerts

    std = as_user("standard@test.local")
    iid = instrument_id("NVDA")
    close = _latest_close(db, iid)
    assert std.post("/api/v1/alerts", json={"instrument_id": iid, "kind": "price_above", "params": {}}).status_code == 422
    assert std.post("/api/v1/alerts", json={"instrument_id": iid, "kind": "nonsense"}).status_code == 422
    rule = std.post("/api/v1/alerts", json={"instrument_id": iid, "kind": "price_above",
                                            "params": {"threshold": round(close * 0.9, 2)}}).json()
    assert rule["condition"].startswith("NVDA closes at or above") and rule["armed"]

    assert alerts.evaluate(db)["fired"] >= 1
    alerts.evaluate(db)  # still above: no repeat
    notes = std.get("/api/v1/notifications").json()
    mine = [n for n in notes["items"] if n["alert_id"] == rule["id"]]
    assert len(mine) == 1 and notes["unread"] >= 1
    n = mine[0]
    assert n["trigger_condition"] == rule["condition"] and n["link"] == f"/instruments/{iid}" and n["created_at"]
    assert "Close" in n["body"] and "threshold" in n["body"]
    assert std.get("/api/v1/alerts").json()[0]["armed"] is False

    # Condition clears -> re-arms; changing the threshold also re-arms.
    std.patch(f"/api/v1/alerts/{rule['id']}", json={"params": {"threshold": round(close * 2, 2)}})
    alerts.evaluate(db)
    assert std.get("/api/v1/alerts").json()[0]["armed"] is True

    # Notifications are private; read and read-all.
    assert as_user("analyst@test.local").post(f"/api/v1/notifications/{n['id']}/read").status_code == 404
    assert std.post(f"/api/v1/notifications/{n['id']}/read").status_code == 204
    assert std.post("/api/v1/notifications/read-all").status_code == 204
    assert std.get("/api/v1/notifications", params={"unread": True}).json() == {"unread": 0, "items": []}
    assert std.delete(f"/api/v1/alerts/{rule['id']}").status_code == 204
    assert as_user("readonly@test.local").get("/api/v1/notifications").status_code == 200


def test_stale_data_alert(as_user, instrument_id, db, monkeypatch):
    from app.services import alerts, market_data

    std = as_user("standard@test.local")
    rule = std.post("/api/v1/alerts", json={"instrument_id": instrument_id("SPY"), "kind": "data_stale"}).json()
    alerts.evaluate(db)  # demo data is never stale
    assert not [n for n in std.get("/api/v1/notifications").json()["items"] if n["alert_id"] == rule["id"]]
    monkeypatch.setattr(market_data, "freshness", lambda *a, **k: "stale")
    alerts.evaluate(db)
    note = next(n for n in std.get("/api/v1/notifications").json()["items"] if n["alert_id"] == rule["id"])
    assert note["title"] == "SPY: market data becomes stale" and "Freshness is stale" in note["body"]
    std.delete(f"/api/v1/alerts/{rule['id']}")


def _report(label_text: str) -> dict:
    return {"generated_at": datetime.now(timezone.utc).isoformat(),
            "outlooks": [{"horizon": "5d", "label": label_text.lower(), "label_text": label_text,
                          "evidence_quality": {"level": "moderate"}}]}


def test_research_completion_notifications(as_user, instrument_id, db):
    from app.models import EvidenceItem, ResearchRun, User
    from app.services import alerts

    std = as_user("standard@test.local")
    iid = instrument_id("AMZN")
    outlook = std.post("/api/v1/alerts", json={"instrument_id": iid, "kind": "outlook_change"}).json()
    news = std.post("/api/v1/alerts", json={"instrument_id": iid, "kind": "material_news"}).json()
    creator = db.query(User).filter(User.email == "analyst@test.local").one()
    t0 = datetime.now(timezone.utc) - timedelta(hours=2)
    first = ResearchRun(instrument_id=iid, mode="quick", horizons=["5d"], status="completed", graph_version="t",
                        started_at=t0, final_report_json=_report("Neutral"), warnings=[])
    second = ResearchRun(instrument_id=iid, mode="quick", horizons=["5d"], status="completed", graph_version="t",
                         started_at=t0 + timedelta(hours=1), final_report_json=_report("Bullish"), warnings=[],
                         created_by=creator.id)
    db.add_all([first, second])
    db.flush()
    db.add(EvidenceItem(research_run_id=second.id, agent_name="news_analysis", source_type="news",
                        claim="Regulator opens probe into the company", materiality="high"))
    db.commit()

    assert alerts.research_finished(db, first) == 0  # nothing to compare against, no creator
    alerts.research_finished(db, second)
    alerts.research_finished(db, second)  # deduplicated
    items = std.get("/api/v1/notifications").json()["items"]
    changed = [n for n in items if n["alert_id"] == outlook["id"]]
    material = [n for n in items if n["alert_id"] == news["id"]]
    assert len(changed) == 1 and changed[0]["body"] == "5d: Neutral → Bullish"
    assert changed[0]["link"] == f"/research/{second.id}"
    assert len(material) == 1 and "Regulator opens probe" in material[0]["body"]
    done = [n for n in as_user("analyst@test.local").get("/api/v1/notifications").json()["items"]
            if n["kind"] == "research_finished" and n["link"] == f"/research/{second.id}"]
    assert len(done) == 1 and done[0]["title"] == "AMZN research completed"


def test_scheduler_jobs_and_admin(client, db, monkeypatch):
    from app.models import JobRun
    from app.services import scheduler

    jobs = {j["job"]: j for j in client.get("/api/v1/admin/schedules", headers=ADMIN).json()}
    assert set(jobs) == set(scheduler.JOBS)
    assert jobs["watchlist_research"]["enabled"] is False and jobs["market_sync"]["enabled"] is False  # interval 0
    assert client.get("/api/v1/admin/schedules").status_code == 403  # analyst session

    assert scheduler.run_job("alerts_evaluate") == "ok"
    monkeypatch.setitem(scheduler.JOBS, "cleanup", (lambda db: 1 / 0, 1440, True, "boom"))
    assert scheduler.run_job("cleanup") == "failed"
    runs = client.get("/api/v1/admin/schedules/runs", headers=ADMIN).json()
    assert runs[0]["job"] == "cleanup" and runs[0]["status"] == "failed" and "ZeroDivisionError" in runs[0]["detail"]["error"]
    assert any(r["job"] == "alerts_evaluate" and r["status"] == "ok" and "checked" in r["detail"] for r in runs)

    # Due-ness follows the interval since the last run.
    now = datetime.now(timezone.utc)
    assert "alerts_evaluate" not in scheduler.due_jobs(db, now)
    assert "alerts_evaluate" in scheduler.due_jobs(db, now + timedelta(minutes=16))
    assert "watchlist_research" not in scheduler.due_jobs(db, now + timedelta(days=2))

    r = client.patch("/api/v1/admin/schedules/alerts_evaluate", headers=ADMIN, json={"interval_minutes": 60, "enabled": False})
    assert r.json() == {"enabled": False, "interval_minutes": 60}
    assert "alerts_evaluate" not in scheduler.due_jobs(db, now + timedelta(days=1))
    assert client.patch("/api/v1/admin/schedules/alerts_evaluate", headers=ADMIN, json={"interval_minutes": 1}).status_code == 422
    assert client.patch("/api/v1/admin/schedules/cleanup", headers=ADMIN, json={"max_runs": 2}).status_code == 422
    assert client.patch("/api/v1/admin/schedules/nope", headers=ADMIN, json={"enabled": True}).status_code == 404
    assert client.post("/api/v1/admin/schedules/nope/run", headers=ADMIN).status_code == 404
    assert client.post("/api/v1/admin/schedules/forecast_outcomes/run", headers=ADMIN).status_code == 202
    assert db.query(JobRun).filter(JobRun.job == "forecast_outcomes", JobRun.trigger == "manual").count() == 1
    client.patch("/api/v1/admin/schedules/alerts_evaluate", headers=ADMIN, json={"interval_minutes": 15, "enabled": True})


def test_scheduler_marks_interrupted_runs(db, monkeypatch):
    from app.models import JobRun
    from app.services import scheduler

    db.add(JobRun(job="news_sync", trigger="schedule", status="running", detail={}))
    db.commit()
    monkeypatch.setattr(scheduler.threading, "Thread", lambda **k: type("T", (), {"start": lambda self: None})())
    scheduler.start()
    db.expire_all()
    assert db.query(JobRun).filter(JobRun.status == "running").count() == 0


def test_usage_and_model_prices(client, db):
    from app.models import AgentRun, LLMModel, LLMProvider, ResearchRun

    if not db.get(LLMProvider, "priced"):
        db.add(LLMProvider(id="priced", name="Priced", provider_type="openai_compatible", enabled=False))
        db.flush()
    model = LLMModel(provider_id="priced", model_name="big-model")
    db.add(model)
    run = ResearchRun(instrument_id=client.get("/api/v1/instruments/search", params={"q": "SPY"}).json()[0]["id"],
                      mode="quick", horizons=["5d"], status="completed", graph_version="t", warnings=[])
    db.add(run)
    db.flush()
    db.add(AgentRun(research_run_id=run.id, agent_name="technical_analysis", status="completed", provider_id="priced",
                    model_id="big-model", started_at=datetime.now(timezone.utc),
                    token_usage={"prompt_tokens": 1_000_000, "completion_tokens": 500_000}))
    db.commit()

    r = client.patch(f"/api/v1/admin/models/{model.id}", headers=ADMIN,
                     json={"input_cost_per_mtok": 2.0, "output_cost_per_mtok": 8.0})
    assert r.status_code == 200
    assert client.patch(f"/api/v1/admin/models/{model.id}", headers=ADMIN, json={"input_cost_per_mtok": -1}).status_code == 422
    rep = client.get("/api/v1/admin/usage", headers=ADMIN, params={"days": 7}).json()
    m = next(x for x in rep["llm"]["models"] if x["model"] == "big-model")
    assert m["calls"] == 1 and m["cost_usd"] == pytest.approx(6.0)  # 1M x $2 + 0.5M x $8
    assert rep["llm"]["total_cost_usd"] >= 6.0 and rep["llm"]["daily"]
    assert any(u["user"] == "(scheduler / API)" for u in rep["research_runs"])
    assert client.get("/api/v1/admin/usage").status_code == 403
