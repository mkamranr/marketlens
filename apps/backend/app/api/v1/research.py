from datetime import datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require
from app.db.session import get_db
from app.models import Instrument, ResearchRun, User
from app.services import news as news_service
from app.services import research as research_service

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require("readonly"))])


class ResearchRequest(BaseModel):
    instrument_id: str
    mode: Literal["quick", "standard"] = "standard"
    horizons: list[str] = Field(default_factory=lambda: ["5d", "30d"], max_length=6)


class RunOut(BaseModel):
    id: str
    instrument_id: str
    symbol: str | None = None
    mode: str
    horizons: list[str]
    status: str
    started_at: datetime
    completed_at: datetime | None
    graph_version: str
    warnings: list[str]


def _out(run: ResearchRun, inst: Instrument | None = None) -> RunOut:
    return RunOut(id=run.id, instrument_id=run.instrument_id, symbol=inst.symbol if inst else None, mode=run.mode,
                  horizons=run.horizons, status=run.status, started_at=run.started_at, completed_at=run.completed_at,
                  graph_version=run.graph_version, warnings=run.warnings or [])


def _run(run_id: str, db: Session = Depends(get_db)) -> ResearchRun:
    run = db.get(ResearchRun, run_id)
    if run is None:
        raise HTTPException(404, "research run not found")
    return run


@router.post("/research", status_code=202, response_model=RunOut)
def start_research(body: ResearchRequest, background: BackgroundTasks, db: Session = Depends(get_db),
                   idempotency_key: str | None = Header(None, max_length=100), user: User = Depends(require("analyst"))):
    try:
        run, created = research_service.create_run(db, body.instrument_id, body.mode, body.horizons, idempotency_key,
                                                    created_by=user.id)
    except research_service.ResearchError as e:
        raise HTTPException(422, str(e)) from e
    if created and research_service.runs_inline():
        background.add_task(research_service.execute_run, run.id)
    return JSONResponse(status_code=202 if created else 200,
                        content=_out(run, db.get(Instrument, run.instrument_id)).model_dump(mode="json"))


@router.get("/research", response_model=list[RunOut])
def list_research(instrument_id: str | None = None, limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    return [_out(r, i) for r, i in research_service.list_runs(db, instrument_id, limit)]


@router.get("/reports")
def list_reports(instrument_id: str | None = None, asset_class: str | None = None,
                 limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db)):
    return research_service.list_reports(db, instrument_id, asset_class, limit)


@router.get("/research/{run_id}", response_model=RunOut)
def get_research(run: ResearchRun = Depends(_run), db: Session = Depends(get_db)):
    return _out(run, db.get(Instrument, run.instrument_id))


@router.get("/research/{run_id}/progress")
def get_progress(run: ResearchRun = Depends(_run), db: Session = Depends(get_db)):
    return research_service.progress(db, run)


@router.get("/research/{run_id}/report")
def get_report(run: ResearchRun = Depends(_run)):
    if run.final_report_json is None:
        raise HTTPException(409, f"report not available (run status: {run.status})")
    return run.final_report_json


@router.get("/research/{run_id}/agents")
def get_agents(run: ResearchRun = Depends(_run), db: Session = Depends(get_db)):
    return [{"agent_name": a.agent_name, "status": a.status, "started_at": a.started_at, "completed_at": a.completed_at,
             "provider_id": a.provider_id, "model_id": a.model_id, "token_usage": a.token_usage,
             "warnings": a.warnings or [], "error_details": a.error_details, "output": a.output_json}
            for a in research_service.agents(db, run.id)]


@router.get("/research/{run_id}/evidence")
def get_evidence(run: ResearchRun = Depends(_run), db: Session = Depends(get_db)):
    return research_service.evidence(db, run.id)


@router.post("/research/{run_id}/retry", status_code=202, response_model=RunOut)
def retry_research(background: BackgroundTasks, run: ResearchRun = Depends(_run), db: Session = Depends(get_db),
                   user: User = Depends(require("analyst"))):
    try:
        new = research_service.retry(db, run.id, created_by=user.id)
    except research_service.ResearchError as e:
        raise HTTPException(409, str(e)) from e
    if research_service.runs_inline():
        background.add_task(research_service.execute_run, new.id)
    return _out(new, db.get(Instrument, new.instrument_id))


@router.get("/instruments/{instrument_id}/news")
def instrument_news(instrument_id: str, days: int = Query(30, ge=1, le=365), limit: int = Query(30, ge=1, le=100),
                    db: Session = Depends(get_db)):
    if db.get(Instrument, instrument_id) is None:
        raise HTTPException(404, "instrument not found")
    return [{"id": a.id, "title": a.title, "url": a.url, "publisher": a.publisher, "published_at": a.published_at,
             "retrieved_at": a.retrieved_at, "summary": a.summary, "trust_tier": a.trust_tier, "source_id": a.source_id,
             "language": a.language, "relevance_score": link.relevance_score, "relation_type": link.relation_type}
            for a, link in news_service.articles_for(db, instrument_id, days, limit)]
