"""SAMPLE DATA ONLY: deterministic fake numbers so the UI can be built before
the real pipeline exists. Never present these as results. The UI shows a SAMPLE
badge whenever any panel is served from here.

Story: 60 minutes of a support agent. Minutes 0-19 run prompt v1 (concise);
from minute 20 the verbose v2 is rolled in progressively and cost per minute climbs.
Two minutes have an unpriced call, so their cost is unknown (None), as it can be live.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

from src.common.contracts import (
    HORIZON, Action, Approval, Backtest, Forecast, MinuteSummary, PromptEval, Recommendation,
)

_RNG = random.Random(42)
NOW = datetime.now(timezone.utc).replace(second=0, microsecond=0)
START = NOW - timedelta(minutes=60)          # history covers [START, NOW)
UNKNOWN_MINUTES = {33, 47}
LANGFUSE_URL = "https://cloud.langfuse.com"


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _minute(i: int) -> MinuteSummary:
    if i < 20:
        version, tok_per_run = "v1", 900
    else:
        version = "v2"
        tok_per_run = 900 + int(2600 * min(1.0, (i - 20) / 25))  # more redundant context
    tokens = int(2 * tok_per_run * (1 + _RNG.uniform(-0.08, 0.08)))
    cost = None if i in UNKNOWN_MINUTES else round(tokens * 2.4e-6, 6)  # illustrative $/token
    duration = 1100 + tok_per_run * 0.35 + _RNG.uniform(-120, 120)
    return MinuteSummary(minute=START + timedelta(minutes=i), runs=2, tokens=tokens,
                         cost_usd=cost, avg_duration_ms=round(duration, 1), prompt_version=version)


_MINUTES = [_minute(i) for i in range(60)]


def minute_summaries() -> list[MinuteSummary]:
    return list(_MINUTES)


def latest_forecast() -> Forecast:
    known = [m.cost_usd for m in _MINUTES if m.cost_usd is not None]
    last = known[-1]
    p50 = [last * (1 + 0.012 * k) for k in range(1, HORIZON + 1)]
    spread = [last * (0.08 + 0.02 * k) for k in range(1, HORIZON + 1)]
    return Forecast.model_validate({
        "forecast_id": "sample-forecast-001",
        "cutoff_utc": _iso(NOW), "metric": "worker_cost_usd_per_minute", "unit": "USD/min",
        "future_timestamps_utc": [_iso(NOW + timedelta(minutes=k)) for k in range(HORIZON)],
        "quantiles": {"p10": [max(0.0, a - s) for a, s in zip(p50, spread)], "p50": p50,
                      "p90": [a + s for a, s in zip(p50, spread)]},
        "model_name": "SAMPLE (not Timestral)", "model_revision": "sample",
        "created_at_utc": _iso(NOW),
        "input_window": {"start_utc": _iso(START), "end_exclusive_utc": _iso(NOW), "minutes": 60,
                         "observed_minutes": len(known), "missing_minutes": 60 - len(known),
                         "baseline": {"name": "last_five_minute_average",
                                      "value": sum(known[-5:]) / 5, "n": 5}},
        "source": "fixture",
    })


PROMPT_EVALS = [
    PromptEval(prompt_version="v1", tickets=10, correct=10, avg_tokens=905,
               avg_cost_usd=0.00217, median_latency_ms=1420),
    PromptEval(prompt_version="v2", tickets=10, correct=9, avg_tokens=3480,
               avg_cost_usd=0.00835, median_latency_ms=2310),
]


def prompt_evals() -> list[PromptEval]:
    return list(PROMPT_EVALS)


def recommendation() -> Recommendation:
    return Recommendation(
        id="rec-sample-001", created_at=NOW, action=Action.ROLLBACK_PROMPT,
        current_prompt_version="v2", proposed_prompt_version="v1",
        explanation=(
            "Cost per minute has risen about 3.8x since v2 rolled out, and the forecast p90 "
            "puts total spend above the demo budget within 10 minutes. On the same 10 "
            "tickets v1 scored 10/10 against 9/10 for v2, using 74% fewer tokens. Rolling back to v1 "
            "is the lowest-risk tested option."
        ),
        forecast_id="sample-forecast-001", evidence=prompt_evals(),
        trace_url=f"{LANGFUSE_URL}/trace/sample-supervisor",
    )


def backtest() -> Backtest:
    rng = random.Random(7)
    base = START - timedelta(minutes=60)
    hist_ts = [base + timedelta(minutes=k) for k in range(50)]
    hist = [0.004 + 0.00012 * k + rng.uniform(-0.0004, 0.0004) for k in range(50)]
    cutoff = base + timedelta(minutes=50)
    ts = [cutoff + timedelta(minutes=k) for k in range(HORIZON)]
    actual = [0.004 + 0.00012 * (50 + k) + 0.0006 * math.sin(k) for k in range(HORIZON)]
    pred = [0.004 + 0.000115 * (50 + k) for k in range(HORIZON)]
    b = sum(hist[-5:]) / 5
    mae = sum(abs(p - a) for p, a in zip(pred, actual)) / HORIZON
    bmae = sum(abs(b - a) for a in actual) / HORIZON
    p10, p90 = [p * 0.88 for p in pred], [p * 1.12 for p in pred]
    return Backtest(
        forecast_id="sample-backtest", source="fixture", protocol="fixture",
        as_of_utc=cutoff + timedelta(minutes=HORIZON), n_observed=HORIZON, n_targets=HORIZON,
        mae_usd_per_min=mae, baseline_mae_usd_per_min=bmae,
        actual_total_usd_observed_minutes=sum(actual),
        predicted_total_usd_observed_minutes=sum(pred),
        baseline_total_usd_observed_minutes=b * HORIZON,
        p10_p90_coverage=sum(lo <= a <= hi for lo, a, hi in zip(p10, actual, p90)) / HORIZON,
        cutoff_utc=cutoff, timestamps=ts, actual=actual, predicted=pred,
        predicted_p10=p10, predicted_p90=p90, baseline=[b] * HORIZON,
        history_timestamps=hist_ts, history=hist,
    )


# --- mutable control state (stand-in for B's controls) ----------------------
_state = {"active_version": "v2", "paused": False, "history": []}


def active_prompt_version() -> str:
    return _state["active_version"]


def action_history() -> list[Approval]:
    return list(_state["history"])


def reset() -> None:
    _state.update(active_version="v2", paused=False, history=[])


def decide(rec: Recommendation, approved: bool) -> Approval:
    """Idempotent: a second decision on the same recommendation changes nothing."""
    now = datetime.now(timezone.utc)
    for a in _state["history"]:
        if a.recommendation_id == rec.id:
            return Approval(recommendation_id=rec.id, approved=a.approved, timestamp=now,
                            execution_result="already decided: no change")
    if not approved:
        result = "rejected: no change"
    elif rec.action == Action.ROLLBACK_PROMPT:
        _state["active_version"] = rec.proposed_prompt_version
        result = f"applied: prompt {rec.current_prompt_version} -> {rec.proposed_prompt_version}"
    elif rec.action == Action.PAUSE:
        _state["paused"] = True
        result = "applied: workload paused"
    else:
        result = "applied: keep current configuration"
    appr = Approval(recommendation_id=rec.id, approved=approved, timestamp=now,
                    execution_result=result)
    _state["history"].append(appr)
    return appr


def recent_traces() -> list[dict]:
    return [
        {"time": m.minute, "role": "worker", "prompt": m.prompt_version,
         "tokens": (m.tokens or 0) // 2,
         "cost_usd": None if m.cost_usd is None else m.cost_usd / 2,
         "url": f"{LANGFUSE_URL}/trace/sample-{k}"}
        for k, m in enumerate(_MINUTES[-8:])
    ]
