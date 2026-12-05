"""SAMPLE DATA ONLY: deterministic fake numbers so the UI can be built and
rehearsed without ClickHouse. Never present these as results. The UI shows a
SAMPLE badge on every panel served from here.

Scenarios
- "current": mirrors the team's real state right now. Traces exist but have
             agent_role=unknown and no provider cost, so every cost is unavailable
             and no forecast can be made yet.
- "demo":    the target story. v1 runs for 20 min, then the verbose v2 rolls in and
             worker cost per minute climbs.
"""
from __future__ import annotations

import math
import os
import random
from datetime import datetime, timedelta, timezone
from typing import Optional

from src.common.contracts import (
    HORIZON, Backtest, Forecast, HistoryPoint, PromptEval, WorkerMetrics,
)

SCENARIOS = ("current", "demo")
_scenario = os.getenv("AGENTWATCH_SAMPLE_SCENARIO", "current")
LANGFUSE_URL = "https://cloud.langfuse.com"
DEMO_MIN_QUALITY_SAMPLES = 10  # demo-only threshold (B leaves it unset until the team agrees)
UNPRICED_MINUTES: set[int] = set()  # demo: all priced; "current" shows the unavailable case


def set_scenario(name: str) -> None:
    global _scenario
    if name not in SCENARIOS:
        raise ValueError(f"unknown scenario {name!r}")
    _scenario = name


def scenario() -> str:
    return _scenario


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- 2. history
def history(minutes: int = 60) -> list[HistoryPoint]:
    rng = random.Random(42)
    end = _now()
    start = end - timedelta(minutes=minutes)
    out = []
    for i in range(minutes):
        t = start + timedelta(minutes=i)
        if _scenario == "current":
            n = 1 + (i % 3 == 0)
            out.append(HistoryPoint(minute_utc=t, cost_usd=None, requests=0, unattributed=n))
            continue
        version = "v1" if i < 20 else "v2"
        tok = 900 if i < 20 else 900 + int(2600 * min(1.0, (i - 20) / 25))
        tin = int(2 * tok * 0.85 * (1 + rng.uniform(-0.08, 0.08)))
        tout = int(2 * tok * 0.15 * (1 + rng.uniform(-0.08, 0.08)))
        cost = None if i in UNPRICED_MINUTES else round(tin * 2e-6 + tout * 6e-6, 6)
        out.append(HistoryPoint(
            minute_utc=t, cost_usd=cost, requests=2, input_tokens=tin, output_tokens=tout,
            avg_latency_ms=round(1100 + tok * 0.35 + rng.uniform(-120, 120), 1),
            prompt_version=version))
    return out


# --------------------------------------------------------------------------- 1. worker metrics
def worker_metrics(minutes: int = 60) -> WorkerMetrics:
    h = history(minutes)
    end = _now()
    reqs = sum(p.requests for p in h)
    unattributed = sum(p.unattributed for p in h)
    priced = [p for p in h if p.requests and p.cost_usd is not None]
    lat = sorted(p.avg_latency_ms for p in h if p.avg_latency_ms is not None)
    all_priced = reqs > 0 and len(priced) == sum(1 for p in h if p.requests)
    return WorkerMetrics(
        window_start_utc=end - timedelta(minutes=minutes), window_end_utc=end,
        request_count=reqs, unattributed_count=unattributed,
        cost_usd=sum(p.cost_usd for p in priced) if all_priced else None,
        cost_known_requests=sum(p.requests for p in priced),
        input_tokens=sum(p.input_tokens for p in h if p.input_tokens) if reqs else None,
        output_tokens=sum(p.output_tokens for p in h if p.output_tokens) if reqs else None,
        latency_p50_ms=lat[len(lat) // 2] if lat else None,
        latency_p95_ms=lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else None,
    )


# --------------------------------------------------------------------------- 3. forecast
def latest_forecast() -> Optional[Forecast]:
    if _scenario == "current":
        return None
    h = history()
    known = [p.cost_usd for p in h if p.cost_usd is not None]
    now, start = _now(), h[0].minute_utc
    last = known[-1]
    p50 = [last * (1 + 0.012 * k) for k in range(1, HORIZON + 1)]
    spread = [last * (0.08 + 0.02 * k) for k in range(1, HORIZON + 1)]
    return Forecast.model_validate({
        "forecast_id": "sample-forecast-001",
        "cutoff_utc": _iso(now), "metric": "worker_cost_usd_per_minute", "unit": "USD/min",
        "future_timestamps_utc": [_iso(now + timedelta(minutes=k)) for k in range(HORIZON)],
        "quantiles": {"p10": [max(0.0, a - s) for a, s in zip(p50, spread)], "p50": p50,
                      "p90": [a + s for a, s in zip(p50, spread)]},
        "model_name": "SAMPLE (not Timestral)", "model_revision": "sample",
        "created_at_utc": _iso(now),
        "input_window": {"start_utc": _iso(start), "end_exclusive_utc": _iso(now), "minutes": 60,
                         "observed_minutes": len(known), "missing_minutes": 60 - len(known),
                         "baseline": {"name": "last_five_minute_average",
                                      "value": sum(known[-5:]) / 5, "n": 5}},
        "source": "fixture",
    })


def forecast_note() -> str:
    return ("not ready: insufficient_observations (no priced worker minutes yet)"
            if _scenario == "current" else "")


def backtest() -> Optional[Backtest]:
    if _scenario == "current":
        return None
    rng = random.Random(7)
    base = _now() - timedelta(minutes=120)
    hist_ts = [base + timedelta(minutes=k) for k in range(50)]
    hist = [0.004 + 0.00012 * k + rng.uniform(-0.0004, 0.0004) for k in range(50)]
    cutoff = base + timedelta(minutes=50)
    ts = [cutoff + timedelta(minutes=k) for k in range(HORIZON)]
    actual = [0.004 + 0.00012 * (50 + k) + 0.0006 * math.sin(k) for k in range(HORIZON)]
    pred = [0.004 + 0.000115 * (50 + k) for k in range(HORIZON)]
    b = sum(hist[-5:]) / 5
    p10, p90 = [p * 0.88 for p in pred], [p * 1.12 for p in pred]
    return Backtest(
        forecast_id="sample-backtest", source="fixture", protocol="fixture",
        as_of_utc=cutoff + timedelta(minutes=HORIZON), n_observed=HORIZON, n_targets=HORIZON,
        mae_usd_per_min=sum(abs(p - a) for p, a in zip(pred, actual)) / HORIZON,
        baseline_mae_usd_per_min=sum(abs(b - a) for a in actual) / HORIZON,
        actual_total_usd_observed_minutes=sum(actual),
        predicted_total_usd_observed_minutes=sum(pred),
        baseline_total_usd_observed_minutes=b * HORIZON,
        p10_p90_coverage=sum(lo <= a <= hi for lo, a, hi in zip(p10, actual, p90)) / HORIZON,
        cutoff_utc=cutoff, timestamps=ts, actual=actual, predicted=pred,
        predicted_p10=p10, predicted_p90=p90, baseline=[b] * HORIZON,
        history_timestamps=hist_ts, history=hist,
    )


# --------------------------------------------------------------------------- 4. impact (D)
def prompt_evals() -> list[PromptEval]:
    if _scenario == "current":
        return []
    return [
        PromptEval(prompt_version="v1", tickets=10, correct=10, avg_tokens=905,
                   avg_cost_usd=0.00217, median_latency_ms=1420),
        PromptEval(prompt_version="v2", tickets=10, correct=10, avg_tokens=3480,
                   avg_cost_usd=0.00835, median_latency_ms=2310),
    ]


def sample_decider(ctx: dict) -> dict:
    """Stands in for the Mistral call in SAMPLE mode only. Runs through B's validation."""
    if ctx["rollback_allowed"]:
        return {"action": "ROLLBACK_PROMPT",
                "reason": "SAMPLE decision (no Mistral call): the P50 forecast for the next 10 minutes "
                          "exceeds the budget; V1 matched V2 accuracy on the same tickets at a lower "
                          "average cost."}
    if ctx["budget_at_risk"] or ctx["quality_below_minimum"] or ctx["latency_at_risk"]:
        return {"action": "PAUSE", "reason": "SAMPLE decision (no Mistral call): at risk and rollback "
                                             "is not supported by the evidence."}
    return {"action": "KEEP", "reason": "SAMPLE decision (no Mistral call): forecast within budget."}


def recent_traces() -> list[dict]:
    role = "unknown" if _scenario == "current" else "worker"
    return [{"time": p.minute_utc, "role": role, "prompt": p.prompt_version,
             "input_tokens": p.input_tokens, "output_tokens": p.output_tokens,
             "cost_usd": p.cost_usd, "url": f"{LANGFUSE_URL}/trace/sample-{k}"}
            for k, p in enumerate(history()[-8:])]
