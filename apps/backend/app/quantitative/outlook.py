"""Transparent outlook rules (spec §8.2-8.4). Code decides the label; the LLM only explains it.

Each component gets an integer score in [-2, 2] or is unavailable. The label follows the total, is moved one
step toward neutral when strong evidence points both ways, and is withheld ("insufficient_evidence") when
evidence quality is low. Probability, interval, evidence quality, calibration and completeness are reported
separately and never merged into one confidence number.
"""

LABELS = {
    "strong_bullish": "Strong bullish outlook", "bullish": "Bullish outlook", "neutral": "Neutral / wait",
    "bearish": "Bearish outlook", "strong_bearish": "Strong bearish outlook",
    "insufficient_evidence": "Insufficient evidence",
}
TREND_SCORES = {"strong_uptrend": 2, "uptrend": 1, "mixed": 0, "range_bound": 0, "downtrend": -1, "strong_downtrend": -2}
STEP_TO_NEUTRAL = {"strong_bullish": "bullish", "bullish": "neutral", "strong_bearish": "bearish", "bearish": "neutral",
                   "neutral": "neutral"}
RULES = [
    "Trend: strong uptrend +2, uptrend +1, mixed/range 0, downtrend -1, strong downtrend -2.",
    "Forecast: only a validated model counts. P(up) >= 60% +2, >= 55% +1, <= 45% -1, <= 40% -2, otherwise 0.",
    "Historical analogues: only with >= 20 analogues; share of positive outcomes 10+ points above/below all windows: +1/-1.",
    "News: confirmed, relevant, medium/high-materiality items: +1 positive, -1 negative, capped at ±2.",
    "Downside risk: high volatility regime or a drawdown over 25% from the 1-year high: -1.",
    "Valuation, macro and sector context are reported but not scored (no peer or model-based thresholds).",
    "Total >= 4 strong bullish, >= 2 bullish, <= -2 bearish, <= -4 strong bearish, otherwise neutral / wait.",
    "Conflict: when positive and negative components each add up to 2 or more, the label moves one step toward neutral.",
    "The label is withheld when evidence quality is low (synthetic or stale data, failed validation, or fewer "
    "than 2 scored components).",
]


def _forecast_score(f: dict | None) -> tuple[int | None, str]:
    if not f:
        return None, "no forecast for this horizon"
    if f["calibration_status"] != "validated":
        return None, f"primary model is the baseline or not validated ({f['calibration_status']}); not scored"
    p = f["probability_positive"]
    score = 2 if p >= 0.60 else 1 if p >= 0.55 else -2 if p <= 0.40 else -1 if p <= 0.45 else 0
    return score, f"validated {f['model_id']}: P(up) {p:.0%}"


def _news_score(items: list[dict]) -> tuple[int | None, str]:
    material = [i for i in items if i.get("relevant") and i.get("confirmed_fact")
                and i.get("materiality") in ("medium", "high") and i.get("impact") in ("positive", "negative")]
    if not material:
        return None, "no confirmed, material news"
    pos = sum(i["impact"] == "positive" for i in material)
    neg = len(material) - pos
    return max(-2, min(2, pos - neg)), f"{pos} positive / {neg} negative material item(s)"


def evaluate(*, horizon: str, trend: str | None, forecast: dict | None, analogue: dict | None,
             news_items: list[dict], risk_flags: list[dict], freshness: str, validation_passed: bool,
             contrarian_challenges: int = 0) -> dict:
    components = []

    def add(name: str, score: int | None, detail: str):
        components.append({"component": name, "score": score, "available": score is not None, "detail": detail})

    add("trend", TREND_SCORES.get(trend) if trend in TREND_SCORES else None,
        f"trend regime: {trend}" if trend else "no technical data")
    add("forecast", *_forecast_score(forecast))
    if analogue and analogue.get("available") and analogue.get("sufficient") and "pct_positive_diff" in analogue:
        d = analogue["pct_positive_diff"]
        add("historical_analogues", 1 if d >= 0.10 else -1 if d <= -0.10 else 0,
            f"{analogue['analogues']['n']} analogues, positive share {d:+.0%} vs all windows")
    else:
        add("historical_analogues", None, "too few analogues" if analogue and analogue.get("available") else "unavailable")
    add("news", *_news_score(news_items))
    add("downside_risk", -1 if any(f["flag"] in ("high_volatility_regime", "deep_drawdown") for f in risk_flags) else 0,
        ", ".join(f["detail"] for f in risk_flags) or "no elevated volatility or drawdown")

    scored = [c for c in components if c["available"]]
    total = sum(c["score"] for c in scored)
    positive = sum(c["score"] for c in scored if c["score"] > 0)
    negative = sum(c["score"] for c in scored if c["score"] < 0)
    label = ("strong_bullish" if total >= 4 else "bullish" if total >= 2 else "strong_bearish" if total <= -4
             else "bearish" if total <= -2 else "neutral")
    conflict = positive >= 2 and negative <= -2
    if conflict:
        label = STEP_TO_NEUTRAL[label]

    reasons = []
    if freshness in ("demo", "stale", "unavailable"):
        reasons.append(f"market data is {'synthetic demo data' if freshness == 'demo' else freshness}")
    if not validation_passed:
        reasons.append("validation found critical problems")
    directional = [c for c in scored if c["component"] != "downside_risk"]
    if len(directional) < 2:
        reasons.append("fewer than 2 directional components could be scored")
    validated = forecast is not None and forecast.get("calibration_status") == "validated"
    quality = "low" if reasons else ("high" if validated and len(directional) >= 3 else "medium")
    final = "insufficient_evidence" if quality == "low" else label

    return {
        "label": final, "label_text": LABELS[final], "rule_label": label, "horizon": horizon,
        "score_total": total, "components": components, "conflicting_evidence": conflict,
        "contrarian_challenges": contrarian_challenges,
        "evidence_quality": {"level": quality, "reasons": reasons or
                             [f"{len(directional)} directional component(s) scored"
                              + ("" if validated else "; the forecast is not from a validated model")]},
        "withheld_reason": "; ".join(reasons) if final == "insufficient_evidence" else None,
        "rules": RULES,
    }
