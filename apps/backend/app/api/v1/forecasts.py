from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require
from app.api.v1.routes import AssetClass, _instrument
from app.db.session import get_db
from app.models import Forecast, ForecastOutcome, Instrument, ModelEvaluation
from app.quantitative.horizons import HORIZONS
from app.services import forecasting

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require("readonly"))])
DISCLAIMER = ("Forecasts are probabilistic estimates from statistical models, not predictions or investment advice. "
              "Check the calibration status: only 'validated' models beat the random-walk baseline out of sample.")


class OutcomeOut(BaseModel):
    evaluation_timestamp: datetime
    outcome_bar_time: datetime
    realized_return: float
    forecast_error: float
    direction_correct: bool | None
    inside_interval: bool


class ForecastOut(BaseModel):
    id: str
    instrument_id: str
    research_run_id: str | None
    horizon: str
    horizon_label: str
    as_of: datetime
    target_date: date
    expected_return: float
    median_return: float
    probability_positive: float
    lower_interval: float
    upper_interval: float
    interval_level: float = 0.8
    expected_volatility: float
    model_id: str
    model_version: str
    is_primary: bool
    training_cutoff: datetime | None
    calibration_status: str
    calibration_reason: str | None = None
    evaluation: dict | None = None
    data_provider: str
    inputs_hash: str
    created_at: datetime
    outcome: OutcomeOut | None = None


class GenerateRequest(BaseModel):
    horizons: list[str] = Field(default_factory=lambda: ["5d", "30d"], min_length=1, max_length=6)


def _out(db: Session, f: Forecast) -> ForecastOut:
    ev = db.get(ModelEvaluation, f.evaluation_id) if f.evaluation_id else None
    outcome = db.scalar(select(ForecastOutcome).where(ForecastOutcome.forecast_id == f.id))
    return ForecastOut(
        **{k: getattr(f, k) for k in ForecastOut.model_fields if hasattr(f, k) and k not in ("outcome", "evaluation")},
        horizon_label=HORIZONS[f.horizon].label,
        calibration_reason=ev.status_reason if ev else None,
        evaluation=({"evaluated_at": ev.evaluated_at.isoformat(), "data_cutoff": ev.data_cutoff.isoformat(),
                     "method": ev.method, **forecasting.bt.summarize(ev.scores)} if ev else None),
        outcome=OutcomeOut.model_validate(outcome, from_attributes=True) if outcome else None)


def _response(db: Session, forecasts: list[Forecast]) -> dict:
    return {"disclaimer": DISCLAIMER, "horizons": {k: h.label for k, h in HORIZONS.items()},
            "forecasts": [_out(db, f) for f in forecasts]}


@router.get("/instruments/{instrument_id}/forecasts")
def list_forecasts(inst: Instrument = Depends(_instrument), db: Session = Depends(get_db)):
    return _response(db, forecasting.latest(db, inst.id))


@router.post("/instruments/{instrument_id}/forecasts", status_code=201, dependencies=[Depends(require("analyst"))])
def generate_forecasts(body: GenerateRequest, inst: Instrument = Depends(_instrument), db: Session = Depends(get_db)):
    try:
        forecasts = forecasting.generate(db, inst, body.horizons)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return _response(db, forecasts)


@router.get("/forecasts/performance")
def forecast_performance(horizon: str | None = Query(None), asset_class: AssetClass | None = None,
                         db: Session = Depends(get_db)):
    if horizon and horizon not in HORIZONS:
        raise HTTPException(422, f"unsupported horizon; allowed: {list(HORIZONS)}")
    return forecasting.performance(db, horizon, asset_class)


@router.get("/forecasts/{forecast_id}", response_model=ForecastOut)
def get_forecast(forecast_id: str, db: Session = Depends(get_db)):
    f = db.get(Forecast, forecast_id)
    if f is None:
        raise HTTPException(404, "forecast not found")
    return _out(db, f)
