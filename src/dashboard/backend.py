"""Data-access layer between the dashboard and the teammates' code.

Rules
- If a teammate's module/function or the ClickHouse config does not exist yet,
  the panel is served from sample_data and marked SAMPLE, with the reason.
- If real code or a real query raises, the error is passed on to the UI.
  We never silently swap in fake numbers.
- Unknown cost stays None. It is never summed as 0.

Where things come from
  A  ClickHouse tables `agentwatch_observations`, `agentwatch_forecasts` (read here with SQL)
     forecast.backtest(ch, forecast, as_of_utc=...)      -> metrics
     ingest.get_minute_series(ch, cutoff_utc=..., ...)   -> [(minute, cost|None)]
     agentwatch_connections.open_clickhouse()            -> client from env
  B  supervisor.get_recommendation() -> Recommendation | None
     controls.decide(rec, approved) -> Approval  (idempotent)
     controls.get_action_history() -> list[Approval]
     controls.get_active_prompt_version() -> str
  D  evaluate.get_prompt_evals() -> list[PromptEval]

Each module is looked up under src/ first (e.g. src.forecasting.forecast), then at the
repo root (forecast), so it works before and after A's files move into src/.
"""
from __future__ import annotations

import importlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Generic, Optional, TypeVar

from src.common.contracts import HORIZON, Backtest, Forecast, MinuteSummary
from src.dashboard import sample_data

T = TypeVar("T")
LIVE, SAMPLE = "LIVE", "SAMPLE"

MODULES = {
    "connections": ("src.forecasting.agentwatch_connections", "agentwatch_connections"),
    "ingest": ("src.forecasting.ingest", "ingest"),
    "forecast": ("src.forecasting.forecast", "forecast"),
    "supervisor": ("src.supervisor.supervisor", "supervisor"),
    "controls": ("src.supervisor.controls", "controls"),
    "evaluate": ("src.worker.evaluate", "evaluate"),
}
OBS_TABLE = "agentwatch_observations"
FC_TABLE = "agentwatch_forecasts"


@dataclass
class Result(Generic[T]):
    value: T
    source: str            # LIVE | SAMPLE
    note: str = ""         # why SAMPLE, or a not-ready message


# --------------------------------------------------------------------------- lookup
def _resolve(key: str, func: str) -> Optional[Callable[..., Any]]:
    for name in MODULES[key]:
        try:
            mod = importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name and (name == e.name or name.startswith(e.name + ".")):
                continue  # this candidate doesn't exist; try the next one
            raise         # module exists but one of ITS deps is missing: surface it
        fn = getattr(mod, func, None)
        if fn is not None:
            return fn
    return None


def _call(key: str, func: str, fallback: Callable[..., T], *args: Any) -> Result[T]:
    real = _resolve(key, func)
    if real is None:
        return Result(fallback(*args), SAMPLE, f"{func}() not implemented yet ({key})")
    return Result(real(*args), LIVE)


_CH: Any = None
_CH_REASON = ""


def clickhouse():
    """Return a cached ClickHouse client, or None if it isn't configured (reason in _CH_REASON)."""
    global _CH, _CH_REASON
    if _CH is not None:
        return _CH
    opener = _resolve("connections", "open_clickhouse")
    if opener is None:
        _CH_REASON = "agentwatch_connections.py (Part A) not on this branch"
        return None
    try:
        _CH = opener()
    except RuntimeError as e:
        if "Missing environment variables" in str(e):
            _CH_REASON = str(e)
            return None
        raise
    return _CH


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utc(t: datetime) -> datetime:
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def _fmt(t: datetime) -> str:
    return _utc(t).strftime("%Y-%m-%d %H:%M:%S.%f")


# --------------------------------------------------------------------------- A: data
MINUTE_SUMMARY_SQL = f"""
WITH latest AS (
    SELECT observation_id,
           argMax(tuple(timestamp_utc, agent_role, cost_usd, billable_candidate,
                        input_tokens, output_tokens, duration_ms, prompt_version),
                  tuple(ingested_at, snapshot_hash)) AS s
    FROM {OBS_TABLE}
    WHERE timestamp_utc >= parseDateTime64BestEffort({{start:String}}, 6, 'UTC')
      AND timestamp_utc <  parseDateTime64BestEffort({{end:String}}, 6, 'UTC')
    GROUP BY observation_id
)
SELECT toStartOfMinute(s.1)                                         AS minute,
       countIf(s.2 = 'worker')                                      AS runs,
       countIf(s.2 = 'unknown' OR (s.2 = 'worker' AND isNull(s.3))) AS unknown_count,
       sumIf(ifNull(s.3, 0), s.2 = 'worker')                        AS cost_usd,
       sumIf(ifNull(s.5, 0) + ifNull(s.6, 0), s.2 = 'worker')       AS tokens,
       avgIf(s.7, s.2 = 'worker' AND isNotNull(s.7))                AS avg_duration_ms,
       topKIf(1)(s.8, s.2 = 'worker')                               AS versions
FROM latest
WHERE s.4 = 1                                   -- billable generations only
GROUP BY minute
ORDER BY minute
""".strip()


def get_minute_summaries(lookback_minutes: int = 60) -> Result[list[MinuteSummary]]:
    ch = clickhouse()
    if ch is None:
        return Result(sample_data.minute_summaries(), SAMPLE, _CH_REASON)
    end = _utcnow().replace(second=0, microsecond=0)
    start = end - timedelta(minutes=lookback_minutes)
    rows = ch.query(MINUTE_SUMMARY_SQL,
                    parameters={"start": _fmt(start), "end": _fmt(end)}).result_rows
    by_min = {_utc(r[0]): r for r in rows}
    out = []
    for i in range(lookback_minutes):
        t = start + timedelta(minutes=i)
        r = by_min.get(t)
        if r is None:  # no captured calls: unknown, not $0 (coverage isn't certified)
            out.append(MinuteSummary(minute=t, runs=0))
            continue
        _, runs, unknown, cost, tokens, dur, versions = r
        out.append(MinuteSummary(
            minute=t, runs=int(runs),
            cost_usd=None if (unknown or not runs) else float(cost),
            tokens=int(tokens) if runs else None,
            avg_duration_ms=None if dur is None or dur != dur else float(dur),
            prompt_version=versions[0] if versions else None,
        ))
    return Result(out, LIVE)


def get_recent_traces(limit: int = 8) -> Result[list[dict]]:
    ch = clickhouse()
    if ch is None:
        return Result(sample_data.recent_traces(), SAMPLE, _CH_REASON)
    rows = ch.query(
        f"""
        SELECT trace_id, argMax(tuple(timestamp_utc, agent_role, prompt_version,
               ifNull(input_tokens,0)+ifNull(output_tokens,0), cost_usd), ingested_at) AS s
        FROM {OBS_TABLE} WHERE billable_candidate = 1
        GROUP BY observation_id, trace_id ORDER BY s.1 DESC LIMIT {{n:UInt32}}
        """, parameters={"n": int(limit)}).result_rows
    base = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com").rstrip("/")
    project = os.getenv("LANGFUSE_PROJECT_ID")
    url = (lambda tid: f"{base}/project/{project}/traces/{tid}") if project \
        else (lambda tid: f"{base}/trace/{tid}")
    return Result([{"time": _utc(s[0]), "role": s[1], "prompt": s[2], "tokens": int(s[3]),
                    "cost_usd": s[4], "url": url(tid)} for tid, s in rows], LIVE)


# --------------------------------------------------------------------------- A: forecast
def _load_forecast_row(where: str = "", params: Optional[dict] = None) -> Optional[Forecast]:
    rows = clickhouse().query(
        f"SELECT payload_json FROM {FC_TABLE} {where} "
        f"ORDER BY source = 'langfuse' DESC, created_at_utc DESC LIMIT 1",
        parameters=params or {}).result_rows
    return Forecast.model_validate(json.loads(rows[0][0])) if rows else None


def get_latest_forecast() -> Result[Optional[Forecast]]:
    if clickhouse() is None:
        return Result(sample_data.latest_forecast(), SAMPLE, _CH_REASON)
    fc = _load_forecast_row()
    return Result(fc, LIVE, "" if fc else "no forecast saved in ClickHouse yet")


def get_backtest() -> Result[Optional[Backtest]]:
    ch = clickhouse()
    a_backtest = _resolve("forecast", "backtest")
    a_series = _resolve("ingest", "get_minute_series")
    if ch is None or a_backtest is None or a_series is None:
        why = _CH_REASON or "forecast.backtest / ingest.get_minute_series (Part A) not on this branch"
        return Result(sample_data.backtest(), SAMPLE, why)
    now = _utcnow()
    fc = _load_forecast_row(
        "WHERE cutoff_utc <= parseDateTime64BestEffort({mature:String}, 3, 'UTC')",
        {"mature": _fmt(now - timedelta(minutes=HORIZON))})
    if fc is None:
        return Result(None, LIVE, "no forecast whose 10-minute holdout has finished yet")
    payload = fc.model_dump(mode="json")
    try:
        metrics = a_backtest(ch, payload, as_of_utc=now)
    except Exception as e:  # A's structured "not ready" is information, not a failure
        if type(e).__name__ == "ForecastNotReady":
            return Result(None, LIVE, f"backtest not ready: {e}")
        raise
    cutoff = _utc(fc.cutoff_utc)
    actual = a_series(ch, cutoff_utc=cutoff + timedelta(minutes=HORIZON),
                      lookback_minutes=HORIZON, as_of_utc=now)
    hist = a_series(ch, cutoff_utc=cutoff, lookback_minutes=fc.input_window.minutes,
                    as_of_utc=cutoff)
    b = fc.input_window.baseline.value
    bt = Backtest.model_validate({
        **metrics, "cutoff_utc": cutoff,
        "timestamps": [t for t, _ in actual], "actual": [v for _, v in actual],
        "predicted": fc.p50, "predicted_p10": fc.p10, "predicted_p90": fc.p90,
        "baseline": [b] * HORIZON,
        "history_timestamps": [t for t, _ in hist], "history": [v for _, v in hist],
    })
    return Result(bt, LIVE)


# --------------------------------------------------------------------------- B, D
def get_recommendation():
    return _call("supervisor", "get_recommendation", sample_data.recommendation)


def get_action_history():
    return _call("controls", "get_action_history", sample_data.action_history)


def get_active_prompt_version():
    return _call("controls", "get_active_prompt_version", sample_data.active_prompt_version)


def decide(rec, approved: bool):
    return _call("controls", "decide", sample_data.decide, rec, approved)


def get_prompt_evals():
    return _call("evaluate", "get_prompt_evals", sample_data.prompt_evals)
