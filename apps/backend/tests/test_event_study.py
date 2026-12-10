from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy import delete

from app.models import ReferenceSnapshot
from app.quantitative import analysis
from app.services import reference_data


def _frame(close, time):
    return pd.DataFrame({"time": time, "close": close})


def test_event_study_recovers_abnormal_returns_and_ignores_unfinished_events():
    rng = np.random.default_rng(5)
    n = 1200
    time = pd.bdate_range("2021-01-04", periods=n, tz="UTC")
    rm = 0.01 * rng.standard_normal(n)
    ra = 0.0002 + 1.2 * rm + 0.004 * rng.standard_normal(n)
    event_idx = list(range(300, n - 30, 63))
    for i in event_idx:
        ra[i] += 0.03  # +3% abnormal return on each event day
    events = [{"filed": str(time[i].date()), "form": "10-Q", "accession": f"A{i}"} for i in event_idx]
    events.append({"filed": str(time[n - 5].date()), "form": "10-Q", "accession": "late"})  # window not finished

    res = analysis.event_study(_frame(100 * np.cumprod(1 + ra), time), _frame(100 * np.cumprod(1 + rm), time), events)
    assert res["available"] and len(res["events"]) == analysis.MAX_EVENTS
    assert all(e["accession"] != "late" for e in res["events"])
    w = res["windows"]["[-1,+1]"]
    assert abs(w["mean"] - 0.03) < 0.01 and w["t_stat"] > 5
    assert all(abs(e["beta"] - 1.2) < 0.15 for e in res["events"])


def test_event_study_needs_enough_events():
    time = pd.bdate_range("2021-01-04", periods=600, tz="UTC")
    close = pd.Series(np.linspace(100, 120, 600))
    res = analysis.event_study(_frame(close, time), _frame(close * 2, time), [{"filed": str(time[400].date())}])
    assert not res["available"] and "at least 4" in res["reason"]


def test_research_run_includes_event_study(client, db, instrument_id):
    filed = pd.bdate_range("2022-02-01", "2026-08-01", freq="91D")
    summary = {"metrics": {"revenue_fy": 1.0}, "period_end": "2026-06-30", "fiscal_year": 2026,
               "filings": [{"accession": f"0000-{i}", "form": "10-Q", "filed": str(d.date())} for i, d in enumerate(filed)]}
    now = datetime.now(timezone.utc)
    reference_data.set_sec_user_agent(db, "MarketLens tests ops@example.test")
    db.merge(ReferenceSnapshot(kind="sec_tickers", key="all", provider_id="sec_edgar", fetched_at=now,
                               payload={"AAPL": {"cik": 320193, "title": "Apple Inc."}}))
    db.merge(ReferenceSnapshot(kind="sec_facts", key="AAPL", provider_id="sec_edgar", fetched_at=now, payload=summary))
    db.commit()
    try:
        run_id = client.post("/api/v1/research", json={"instrument_id": instrument_id("AAPL"),
                                                       "horizons": ["5d"]}).json()["id"]
        report = client.get(f"/api/v1/research/{run_id}/report").json()
        es = report["event_study"]
        assert es["status"] == "completed" and es["benchmark"] == "SPY" and es["study"]["available"]
        assert set(es["study"]["windows"]) == set(analysis.EVENT_WINDOWS)
        assert any(f["source"] == "event_study" for f in report["findings"])

        btc = client.post("/api/v1/research", json={"instrument_id": instrument_id("BTC-USD"),
                                                    "horizons": ["5d"]}).json()["id"]
        assert client.get(f"/api/v1/research/{btc}/report").json()["agents"]["event_study"] == "skipped"
    finally:
        db.execute(delete(ReferenceSnapshot))
        db.commit()
        reference_data.set_sec_user_agent(db, None)
