"""SAMPLE DATA ONLY: deterministic fake numbers so the UI can be built before
the real pipeline exists. Never present these as results. The UI shows a SAMPLE
badge whenever any panel is served from here.

Story: 60 minutes of a support agent. Minutes 0-19 run prompt v1 (concise);
from minute 20 the verbose v2 is rolled in progressively and cost per minute climbs.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

from contracts import (
    Action, Approval, Backtest, Forecast, MinuteSummary, PromptEval, Recommendation,
)

_RNG = random.Random(42)
NOW = datetime.now(timezone.utc).replace(second=0, microsecond=0)
START = NOW - timedelta(minutes=59)
HORIZON = 10

LANGFUSE_URL = "https://cloud.langfuse.com"


def _cost_for(i: int) -> tuple[str, float, int, float]:
    """version, cost, tokens, duration for minute i."""
    runs = 2
    if i < 20:
        version, tok_per_run = "v1", 900
    else:
        version = "v2"
        ramp = min(1.0, (i - 20) / 25)  # progressively more redundant context
        tok_per_run = 900 + int(2600 * ramp)
    tokens = int(runs * tok_per_run * (1 + _RNG.uniform(-0.08, 0.08)))
    cost = tokens * 2.4e-6  # illustrative blended $/token
    duration = 1100 + tok_per_run * 0.35 + _RNG.uniform(-120, 120)
    return version, cost, tokens, duration


_MINUTES: list[MinuteSummary] = []
for _i in range(60):
    _v, _c, _t, _d = _cost_for(_i)
    _MINUTES.append(MinuteSummary(
        minute=START + timedelta(minutes=_i), runs=2, tokens=_t,
        cost_usd=round(_c, 6), avg_duration_ms=round(_d, 1), prompt_version=_v,
    ))


def minute_summaries() -> list[MinuteSummary]:
    return list(_MINUTES)


def latest_forecast() -> Forecast:
    last = _MINUTES[-1].cost_usd
    ts = [NOW + timedelta(minutes=k) for k in range(1, HORIZON + 1)]
    p50 = [last * (1 + 0.012 * k) for k in range(1, HORIZON + 1)]
    spread = [last * (0.08 + 0.02 * k) for k in range(1, HORIZON + 1)]
    return Forecast(
        id="fc-sample-001", created_at=NOW, cutoff=NOW, metric="cost_usd_per_min",
        model="timestral (sample)", timestamps=ts, p50=p50,
        p10=[max(0.0, a - s) for a, s in zip(p50, spread)],
        p90=[a + s for a, s in zip(p50, spread)],
    )


PROMPT_EVALS = [
    PromptEval("v1", tickets=10, correct=10, avg_tokens=905, avg_cost_usd=0.00217,
               median_latency_ms=1420),
    PromptEval("v2", tickets=10, correct=9, avg_tokens=3480, avg_cost_usd=0.00835,
               median_latency_ms=2310),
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
        forecast_id="fc-sample-001", evidence=prompt_evals(),
        trace_url=f"{LANGFUSE_URL}/trace/sample-supervisor",
    )


def backtest() -> Backtest:
    rng = random.Random(7)
    base = START - timedelta(minutes=60)
    hist_ts = [base + timedelta(minutes=k) for k in range(50)]
    hist = [0.004 + 0.00012 * k + rng.uniform(-0.0004, 0.0004) for k in range(50)]
    ts = [base + timedelta(minutes=50 + k) for k in range(10)]
    actual = [0.004 + 0.00012 * (50 + k) + 0.0006 * math.sin(k) for k in range(10)]
    predicted = [0.004 + 0.000115 * (50 + k) for k in range(10)]
    b = sum(hist[-5:]) / 5
    return Backtest(
        forecast_id="fc-sample-backtest", cutoff=hist_ts[-1], timestamps=ts,
        actual=actual, predicted=predicted, baseline=[b] * 10,
        predicted_p10=[p * 0.88 for p in predicted], predicted_p90=[p * 1.12 for p in predicted],
        history_timestamps=hist_ts, history=hist,
    )


# --- mutable control state (stand-in for B's controls.py) -------------------
_state = {"active_version": "v2", "paused": False, "history": []}


def active_prompt_version() -> str:
    return _state["active_version"]


def action_history() -> list[Approval]:
    return list(_state["history"])


def decide(rec: Recommendation, approved: bool) -> Approval:
    """Idempotent: a second decision on the same recommendation changes nothing."""
    for a in _state["history"]:
        if a.recommendation_id == rec.id:
            return Approval(rec.id, a.approved, datetime.now(timezone.utc),
                            "already decided: no change")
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
    appr = Approval(rec.id, approved, datetime.now(timezone.utc), result)
    _state["history"].append(appr)
    return appr


def recent_traces() -> list[dict]:
    return [
        {"time": m.minute, "role": "worker", "prompt": m.prompt_version,
         "tokens": m.tokens // 2, "cost_usd": m.cost_usd / 2,
         "url": f"{LANGFUSE_URL}/trace/sample-{k}"}
        for k, m in enumerate(_MINUTES[-8:])
    ]
