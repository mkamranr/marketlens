"""Quantitative forecasting service (spec §8): evaluation, model selection, forecast generation and outcomes.

Each instrument/horizon is evaluated walk-forward for every registered model. A model becomes the primary
forecast only when it is 'validated' (beats the random-walk baseline out of sample and is calibrated);
otherwise the baseline is primary and the reason is recorded.
"""

import hashlib
import math
from dataclasses import astuple
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Forecast, ForecastModel, ForecastOutcome, Instrument, ModelEvaluation
from app.quantitative import backtest as bt
from app.quantitative.horizons import HORIZONS, Horizon, target_date, target_indices
from app.quantitative.models import BASELINE, MODELS, Context, Distribution, eligible_training
from app.services import market_data

STEP, START = 5, 512


def model_id(m) -> str:
    return f"{m.name}@{m.version}"


def sync_models(db: Session) -> None:
    for m in MODELS.values():
        if db.get(ForecastModel, model_id(m)) is None:
            db.add(ForecastModel(id=model_id(m), name=m.name, version=m.version, description=m.description,
                                 is_baseline=m.name == BASELINE))
    db.flush()


def _bars(db: Session, inst: Instrument) -> pd.DataFrame:
    df = market_data._daily_frame(db, inst)
    if df.empty:
        raise ValueError("no price history")
    return df


def _horizon(key: str) -> Horizon:
    if key not in HORIZONS:
        raise ValueError(f"unsupported horizon {key}; allowed: {list(HORIZONS)}")
    return HORIZONS[key]


# ---------------------------------------------------------------- evaluation

def _latest_evaluations(db: Session, instrument_id: str, horizon: str) -> dict[str, ModelEvaluation]:
    out: dict[str, ModelEvaluation] = {}
    for m in MODELS.values():
        ev = db.scalar(select(ModelEvaluation).where(
            ModelEvaluation.instrument_id == instrument_id, ModelEvaluation.horizon == horizon,
            ModelEvaluation.model_id == model_id(m)).order_by(ModelEvaluation.evaluated_at.desc()).limit(1))
        if ev:
            out[m.name] = ev
    return out


def evaluate(db: Session, inst: Instrument, horizon: str, bars: pd.DataFrame | None = None,
             force: bool = False) -> dict[str, ModelEvaluation]:
    """Walk-forward evaluation of all models; reuses stored results when no new bar has arrived."""
    h = _horizon(horizon)
    bars = _bars(db, inst) if bars is None else bars
    cutoff = bars["time"].iloc[-1].to_pydatetime()
    existing = _latest_evaluations(db, inst.id, horizon)
    if not force and len(existing) == len(MODELS) and all(e.data_cutoff >= cutoff for e in existing.values()):
        return existing
    sync_models(db)
    ctx = bt.build_context(bars, h, inst.asset_class)
    scores = {name: bt.score(bt.walk_forward(ctx, m, STEP, START), STEP, ctx.horizon_bars) for name, m in MODELS.items()}
    base = bt.summarize(scores[BASELINE])
    out = {}
    for name, m in MODELS.items():
        label, reason = bt.status(bt.summarize(scores[name]), base, name == BASELINE)
        ev = ModelEvaluation(model_id=model_id(m), instrument_id=inst.id, asset_class=inst.asset_class, horizon=horizon,
                             data_cutoff=cutoff, scores=scores[name], status=label, status_reason=reason,
                             method={"type": "walk_forward", "step": STEP, "start_bar": START,
                                     "purged": "training targets end on or before the forecast origin"})
        db.add(ev)
        out[name] = ev
    db.flush()
    return out


def select_primary(evals: dict[str, ModelEvaluation]) -> tuple[str, str]:
    validated = [(e.scores["sum_brier"] / e.scores["n"], name) for name, e in evals.items()
                 if e.status == "validated" and name != BASELINE]
    if validated:
        name = min(validated)[1]
        return name, f"{name} is validated: {evals[name].status_reason}"
    return BASELINE, "No model beat the random-walk baseline out of sample; the baseline is shown."


# ---------------------------------------------------------------- generation

def _inputs_hash(m, horizon: str, bars: pd.DataFrame) -> str:
    h = hashlib.sha256(f"{model_id(m)}|{horizon}|{bars['time'].iloc[-1].isoformat()}|{len(bars)}".encode())
    h.update(bars["close"].to_numpy(float).tobytes())
    return h.hexdigest()


def _training_cutoff(ctx: Context, t: int, train: np.ndarray, times: pd.Series, m) -> datetime | None:
    if m.name == "ridge_features" and len(train):
        return times.iloc[int(ctx.target[train[-1]])].to_pydatetime()
    return times.iloc[t].to_pydatetime()  # statistical models use data up to the origin only


def generate(db: Session, inst: Instrument, horizons: list[str], research_run_id: str | None = None) -> list[Forecast]:
    """Forecast every model for each horizon from the latest completed bar; one is marked primary."""
    bars = _bars(db, inst)
    times = bars["time"]
    as_of = times.iloc[-1].to_pydatetime()
    ppy = 365 if inst.asset_class == "crypto" else 252
    created: list[Forecast] = []
    for key in dict.fromkeys(horizons):
        h = _horizon(key)
        evals = evaluate(db, inst, key, bars)
        primary, _ = select_primary(evals)
        ctx = bt.build_context(bars, h, inst.asset_class)
        t = len(bars) - 1
        train = eligible_training(ctx, t)
        for name, m in MODELS.items():
            ihash = _inputs_hash(m, key, bars)
            if research_run_id is None:
                reuse = db.scalar(select(Forecast).where(Forecast.inputs_hash == ihash, Forecast.research_run_id.is_(None)))
                if reuse:
                    created.append(reuse)
                    continue
            d = m.predict(ctx, t, train)
            if d is None:
                continue
            d = Distribution(*(float(v) for v in astuple(d)))  # plain floats for JSON/checkpoint serialization
            f = Forecast(
                research_run_id=research_run_id, instrument_id=inst.id, horizon=key, as_of=as_of,
                target_date=target_date(as_of.date(), h, inst.asset_class, inst.exchange),
                expected_return=math.exp(d.mu + d.sigma ** 2 / 2) - 1,
                probability_positive=min(1.0, max(0.0, d.p_pos)),
                lower_interval=math.exp(d.q10) - 1, upper_interval=math.exp(d.q90) - 1, median_return=math.exp(d.q50) - 1,
                expected_volatility=d.sigma / math.sqrt(ctx.horizon_bars) * math.sqrt(ppy),
                model_id=model_id(m), model_version=m.version, is_primary=name == primary,
                training_cutoff=_training_cutoff(ctx, t, train, times, m),
                calibration_status=evals[name].status, evaluation_id=evals[name].id,
                data_provider=str(bars["provider_id"].iloc[-1]), inputs_hash=ihash)
            db.add(f)
            created.append(f)
    db.commit()
    return created


def latest(db: Session, instrument_id: str) -> list[Forecast]:
    """Most recent forecast per horizon and model (standalone or from research runs)."""
    sub = (select(Forecast.horizon, Forecast.model_id, func.max(Forecast.created_at).label("c"))
           .where(Forecast.instrument_id == instrument_id).group_by(Forecast.horizon, Forecast.model_id).subquery())
    rows = db.scalars(select(Forecast).join(sub, (Forecast.horizon == sub.c.horizon) & (Forecast.model_id == sub.c.model_id)
                                            & (Forecast.created_at == sub.c.c))
                      .where(Forecast.instrument_id == instrument_id)).all()
    order = list(HORIZONS)
    seen, out = set(), []
    for f in sorted(rows, key=lambda f: (order.index(f.horizon), not f.is_primary, f.model_id)):
        if (f.horizon, f.model_id) not in seen:
            seen.add((f.horizon, f.model_id))
            out.append(f)
    return out


# ---------------------------------------------------------------- outcomes

def evaluate_outcomes(db: Session) -> int:
    """Score forecasts whose horizon has fully elapsed in the stored data."""
    pending = db.scalars(select(Forecast).outerjoin(ForecastOutcome, ForecastOutcome.forecast_id == Forecast.id)
                         .where(ForecastOutcome.id.is_(None))).all()
    done = 0
    frames: dict[str, pd.DataFrame] = {}
    for f in pending:
        if f.instrument_id not in frames:
            inst = db.get(Instrument, f.instrument_id)
            frames[f.instrument_id] = market_data._daily_frame(db, inst)
        bars = frames[f.instrument_id]
        if bars.empty:
            continue
        times = pd.to_datetime(bars["time"], utc=True)
        matches = np.flatnonzero(times == pd.Timestamp(f.as_of))
        if not len(matches):
            continue
        i = int(matches[0])
        dates = times.dt.tz_localize(None).to_numpy().astype("datetime64[D]")
        j = int(target_indices(dates, HORIZONS[f.horizon])[i])
        if j < 0:
            continue
        close = bars["close"].to_numpy(float)
        realized = close[j] / close[i] - 1
        direction = None if abs(f.probability_positive - 0.5) < 1e-9 else (realized > 0) == (f.probability_positive > 0.5)
        db.add(ForecastOutcome(forecast_id=f.id, outcome_bar_time=times.iloc[j].to_pydatetime(), realized_return=realized,
                               forecast_error=f.expected_return - realized, direction_correct=direction,
                               inside_interval=f.lower_interval <= realized <= f.upper_interval, evaluation_status="evaluated"))
        done += 1
    db.commit()
    return done


# ---------------------------------------------------------------- performance

def performance(db: Session, horizon: str | None = None, asset_class: str | None = None) -> dict:
    """Pooled out-of-sample backtest metrics per horizon and model (active instruments), plus live outcomes."""
    stmt = (select(ModelEvaluation).join(Instrument, Instrument.id == ModelEvaluation.instrument_id)
            .where(Instrument.active.is_(True)))  # retired instruments no longer count
    if horizon:
        stmt = stmt.where(ModelEvaluation.horizon == horizon)
    if asset_class:
        stmt = stmt.where(ModelEvaluation.asset_class == asset_class)
    latest_ev: dict[tuple, ModelEvaluation] = {}
    for ev in db.scalars(stmt.order_by(ModelEvaluation.evaluated_at)).all():
        latest_ev[(ev.instrument_id, ev.horizon, ev.model_id)] = ev
    groups: dict[tuple[str, str], list[ModelEvaluation]] = {}
    for (_, hz, mid), ev in latest_ev.items():
        groups.setdefault((hz, mid), []).append(ev)

    models = {m.id: m for m in db.scalars(select(ForecastModel)).all()}
    baseline_id = model_id(MODELS[BASELINE])
    rows = []
    for hz in HORIZONS:
        base = bt.summarize(bt.pool([e.scores for e in groups.get((hz, baseline_id), [])]))
        for mid in sorted({m for h_, m in groups if h_ == hz}, key=lambda m: (m != baseline_id, m)):
            evs = groups[(hz, mid)]
            summary = bt.summarize(bt.pool([e.scores for e in evs]))
            label, reason = bt.status(summary, base, mid == baseline_id)
            per_status: dict[str, int] = {}
            for e in evs:
                per_status[e.status] = per_status.get(e.status, 0) + 1
            rows.append({"horizon": hz, "model_id": mid, "model": models[mid].name if mid in models else mid,
                         "instruments": len(evs), "status": label, "status_reason": reason,
                         "instrument_statuses": per_status, **summary})

    out_stmt = select(Forecast, ForecastOutcome).join(ForecastOutcome, ForecastOutcome.forecast_id == Forecast.id)
    if horizon:
        out_stmt = out_stmt.where(Forecast.horizon == horizon)
    if asset_class:
        out_stmt = out_stmt.join(Instrument, Instrument.id == Forecast.instrument_id).where(Instrument.asset_class == asset_class)
    live: dict[tuple[str, str], dict] = {}
    for f, o in db.execute(out_stmt).all():
        s = live.setdefault((f.horizon, f.model_id), {"horizon": f.horizon, "model_id": f.model_id, "n": 0, "abs_err": 0.0,
                                                      "inside": 0, "dir_n": 0, "dir_hits": 0, "brier": 0.0})
        s["n"] += 1
        s["abs_err"] += abs(o.forecast_error)
        s["inside"] += o.inside_interval
        s["brier"] += (f.probability_positive - (o.realized_return > 0)) ** 2
        if o.direction_correct is not None:
            s["dir_n"] += 1
            s["dir_hits"] += o.direction_correct
    live_rows = [{"horizon": s["horizon"], "model_id": s["model_id"], "n": s["n"], "mae": s["abs_err"] / s["n"],
                  "coverage_80": s["inside"] / s["n"], "brier": s["brier"] / s["n"],
                  "directional_accuracy": s["dir_hits"] / s["dir_n"] if s["dir_n"] else None} for s in live.values()]
    pending = db.scalar(select(func.count(Forecast.id)).outerjoin(ForecastOutcome, ForecastOutcome.forecast_id == Forecast.id)
                        .where(ForecastOutcome.id.is_(None)))
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "backtest": rows, "live": live_rows,
            "pending_outcomes": pending or 0,
            "thresholds": {"min_samples": bt.MIN_SAMPLES, "min_effective": bt.MIN_EFFECTIVE,
                           "brier_margin": bt.BRIER_MARGIN, "coverage_tolerance": 0.10},
            "models": [{"id": m.id, "name": m.name, "version": m.version, "description": m.description,
                        "is_baseline": m.is_baseline} for m in models.values()]}


def backtest_all(db: Session, horizons: list[str] | None = None, force: bool = False) -> int:
    """Evaluate every active instrument; returns the number of instrument/horizon pairs evaluated."""
    n = 0
    for inst in db.scalars(select(Instrument).where(Instrument.active.is_(True))).all():
        try:
            bars = _bars(db, inst)
        except ValueError:
            continue  # no stored history yet (e.g. first download rate-limited); evaluated on a later run
        for key in horizons or list(HORIZONS):
            evaluate(db, inst, key, bars, force=force)
            n += 1
        db.commit()
    return n
