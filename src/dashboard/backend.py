"""Data-access layer for the dashboard's 4 data blocks.

See docs/dashboard-data-contract.md for the function signatures Parts A/B/D provide.

Rules
- Live when ClickHouse is configured (Part A's agentwatch_connections + .env); otherwise the
  data blocks come from sample_data and are marked SAMPLE, with the reason.
- If real code or a real query raises, the error goes to the UI. We never swap in fake numbers.
- A missing value stays None (= unavailable). Only agent_role='worker' billable generations count
  as worker spending; agent_role='unknown' is reported separately as unattributed.
- Part A may provide src/forecasting/dashboard_data.py. Until it does, the reference SQL below
  runs against A's `agentwatch_observations` / `agentwatch_forecasts` tables (still live data).
"""
from __future__ import annotations

import importlib
import json
import math
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Generic, Optional, TypeVar

from src.common.contracts import (
    AGENT_ID, HORIZON, Approval, Backtest, Forecast, HistoryPoint, PromptEval, Recommendation,
    SupervisionState, WorkerMetrics, to_b_evaluations,
)
from src.common.measured_evidence import MeasuredEvidence
from src.dashboard import sample_data

T = TypeVar("T")
LIVE, SAMPLE = "LIVE", "SAMPLE"

MODULES = {
    "connections": ("src.forecasting.agentwatch_connections", "agentwatch_connections"),
    "dashboard_data": ("src.forecasting.dashboard_data",),
    "ingest": ("src.forecasting.ingest", "ingest"),
    "forecast": ("src.forecasting.forecast", "forecast"),
    "forecast_adapter": ("src.forecasting.forecast_adapter", "forecast_adapter"),
    "supervisor": ("src.supervisor.supervisor",),
    "controls": ("src.supervisor.controls",),
    "evaluate": ("src.worker.evaluate",),
}
OBS_TABLE = "agentwatch_observations"
FC_TABLE = "agentwatch_forecasts"


@dataclass
class Result(Generic[T]):
    value: T
    source: str            # LIVE | SAMPLE
    note: str = ""         # why SAMPLE, or why a value is unavailable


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


_CH: Any = None
_CH_REASON = ""


def clickhouse():
    """Cached ClickHouse client, or None if not configured (reason in _CH_REASON)."""
    global _CH, _CH_REASON
    if os.getenv("AGENTWATCH_FORCE_SAMPLE") == "1":
        _CH_REASON = "SAMPLE mode explicitly selected; no live services used"
        return None
    if _CH is not None:
        return _CH
    opener = _resolve("connections", "open_clickhouse")
    if opener is None:
        _CH_REASON = "agentwatch_connections (Part A) not found"
        return None
    try:
        _CH = opener()
    except RuntimeError as e:
        if "Missing environment variables" in str(e):
            _CH_REASON = f"ClickHouse not configured ({e})"
            return None
        raise
    return _CH


def is_live() -> bool:
    return clickhouse() is not None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utc(t: datetime) -> datetime:
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def _fmt(t: datetime) -> str:
    return _utc(t).strftime("%Y-%m-%d %H:%M:%S.%f")


def _window(minutes: int) -> tuple[datetime, datetime]:
    end = _utcnow().replace(second=0, microsecond=0)
    return end - timedelta(minutes=minutes), end


def _nan_to_none(x):
    return None if x is None or x != x else x


# --------------------------------------------------------------------------- reference SQL
_LATEST = f"""
WITH latest AS (
    SELECT observation_id,
           argMax(tuple(timestamp_utc, agent_role, cost_usd, billable_candidate,
                        input_tokens, output_tokens, duration_ms, prompt_version),
                  tuple(ingested_at, snapshot_hash)) AS s
    FROM {OBS_TABLE}
    WHERE timestamp_utc >= parseDateTime64BestEffort({{start:String}}, 6, 'UTC')
      AND timestamp_utc <  parseDateTime64BestEffort({{end:String}}, 6, 'UTC')
    GROUP BY observation_id
)"""

WORKER_METRICS_SQL = _LATEST + """
SELECT countIf(s.2 = 'worker')                                       AS requests,
       countIf(s.2 = 'unknown')                                      AS unattributed,
       countIf(s.2 = 'worker' AND isNotNull(s.3))                    AS cost_known,
       sumIf(ifNull(s.3, 0), s.2 = 'worker')                         AS cost_usd,
       countIf(s.2 = 'worker' AND isNotNull(s.5))                    AS in_known,
       sumIf(ifNull(s.5, 0), s.2 = 'worker')                         AS input_tokens,
       countIf(s.2 = 'worker' AND isNotNull(s.6))                    AS out_known,
       sumIf(ifNull(s.6, 0), s.2 = 'worker')                         AS output_tokens,
       quantileIf(0.5)(s.7,  s.2 = 'worker' AND isNotNull(s.7))      AS latency_p50_ms,
       quantileIf(0.95)(s.7, s.2 = 'worker' AND isNotNull(s.7))      AS latency_p95_ms
FROM latest
WHERE s.4 = 1                                     -- billable generations only
"""

HISTORY_SQL = _LATEST + """
SELECT toStartOfMinute(s.1)                                          AS minute,
       countIf(s.2 = 'worker')                                       AS requests,
       countIf(s.2 = 'unknown')                                      AS unattributed,
       countIf(s.2 = 'worker' AND isNull(s.3))                       AS unpriced,
       sumIf(ifNull(s.3, 0), s.2 = 'worker')                         AS cost_usd,
       countIf(s.2 = 'worker' AND isNotNull(s.5))                    AS in_known,
       sumIf(ifNull(s.5, 0), s.2 = 'worker')                         AS input_tokens,
       countIf(s.2 = 'worker' AND isNotNull(s.6))                    AS out_known,
       sumIf(ifNull(s.6, 0), s.2 = 'worker')                         AS output_tokens,
       avgIf(s.7, s.2 = 'worker' AND isNotNull(s.7))                 AS avg_latency_ms,
       topKIf(1)(s.8, s.2 = 'worker')                                AS versions
FROM latest
WHERE s.4 = 1                                     -- billable generations only
GROUP BY minute
ORDER BY minute
"""


def _ref_worker_metrics(ch, *, start_utc: datetime, end_utc: datetime) -> dict:
    row = ch.query(WORKER_METRICS_SQL,
                   parameters={"start": _fmt(start_utc), "end": _fmt(end_utc)}).result_rows[0]
    req, unattr, ck, cost, ik, itok, ok, otok, p50, p95 = row
    req = int(req)
    return {
        "window_start_utc": start_utc, "window_end_utc": end_utc,
        "request_count": req, "unattributed_count": int(unattr),
        "cost_usd": float(cost) if req and ck == req else None,
        "cost_known_requests": int(ck),
        "input_tokens": int(itok) if req and ik == req else None,
        "output_tokens": int(otok) if req and ok == req else None,
        "latency_p50_ms": _nan_to_none(p50) if req else None,
        "latency_p95_ms": _nan_to_none(p95) if req else None,
    }


def _ref_cost_history(ch, *, start_utc: datetime, end_utc: datetime) -> list[dict]:
    rows = ch.query(HISTORY_SQL,
                    parameters={"start": _fmt(start_utc), "end": _fmt(end_utc)}).result_rows
    by_min = {_utc(r[0]): r for r in rows}
    out, t = [], start_utc
    while t < end_utc:
        r = by_min.get(t)
        if r is None:   # no captured calls: unavailable, not $0 (coverage isn't certified)
            out.append({"minute_utc": t})
        else:
            _, req, unattr, unpriced, cost, ik, itok, ok, otok, lat, versions = r
            req = int(req)
            # Same rule as ingest.get_minute_series (the forecast input): a minute with any
            # unattributed or unpriced billable call has unavailable worker cost.
            known = req > 0 and not unattr and not unpriced
            out.append({
                "minute_utc": t, "requests": req, "unattributed": int(unattr),
                "cost_usd": float(cost) if known else None,
                "input_tokens": int(itok) if req and ik == req else None,
                "output_tokens": int(otok) if req and ok == req else None,
                "avg_latency_ms": _nan_to_none(lat) if req else None,
                "prompt_version": versions[0] if versions else None,
            })
        t += timedelta(minutes=1)
    return out


NO_FC_TABLE_NOTE = (f"no forecasts saved yet: Part A's forecast job hasn't created "
                    f"`{FC_TABLE}` in ClickHouse")


def _no_forecast_table(e: Exception) -> bool:
    """ClickHouse UNKNOWN_TABLE (code 60) for the forecast table: nothing forecast yet, not a failure."""
    msg = str(e)
    return FC_TABLE in msg and ("code: 60" in msg or "Unknown table" in msg)


def _ref_latest_forecast(ch, *, include_fixture: bool = False, before_utc: datetime | None = None):
    where = [] if include_fixture else ["source = 'langfuse'"]
    params = {}
    if before_utc is not None:
        where.append("cutoff_utc <= parseDateTime64BestEffort({before:String}, 3, 'UTC')")
        params["before"] = _fmt(before_utc)
    sql = (f"SELECT payload_json FROM {FC_TABLE} "
           + ("WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY created_at_utc DESC LIMIT 1")
    rows = ch.query(sql, parameters=params).result_rows
    return json.loads(rows[0][0]) if rows else None


# --------------------------------------------------------------------------- blocks 1-3
def get_worker_metrics(minutes: int = 60) -> Result[WorkerMetrics]:
    ch = clickhouse()
    if ch is None:
        return Result(sample_data.worker_metrics(minutes), SAMPLE, _CH_REASON)
    start, end = _window(minutes)
    fn = _resolve("dashboard_data", "get_worker_metrics") or _ref_worker_metrics
    return Result(WorkerMetrics.model_validate(fn(ch, start_utc=start, end_utc=end)), LIVE)


def get_cost_history(minutes: int = 60) -> Result[list[HistoryPoint]]:
    ch = clickhouse()
    if ch is None:
        return Result(sample_data.history(minutes), SAMPLE, _CH_REASON)
    start, end = _window(minutes)
    fn = _resolve("dashboard_data", "get_cost_history") or _ref_cost_history
    return Result([HistoryPoint.model_validate(p) for p in fn(ch, start_utc=start, end_utc=end)],
                  LIVE)


def get_latest_forecast() -> Result[Optional[Forecast]]:
    ch = clickhouse()
    if ch is None:
        return Result(sample_data.latest_forecast(), SAMPLE, sample_data.forecast_note() or _CH_REASON)
    fn = _resolve("dashboard_data", "get_latest_forecast") or _ref_latest_forecast
    try:
        payload = fn(ch, include_fixture=False)
    except Exception as e:  # noqa: BLE001
        if _no_forecast_table(e):
            return Result(None, LIVE, NO_FC_TABLE_NOTE)
        raise
    if payload is None:
        return Result(None, LIVE, "no Timestral forecast from real traces saved yet "
                                  "(needs ≥20 priced worker minutes)")
    return Result(Forecast.model_validate(payload), LIVE)


def get_backtest() -> Result[Optional[Backtest]]:
    ch = clickhouse()
    a_backtest = _resolve("forecast", "backtest")
    a_series = _resolve("ingest", "get_minute_series")
    if ch is None or a_backtest is None or a_series is None:
        why = _CH_REASON or "forecast.backtest / ingest.get_minute_series (Part A) not found"
        return Result(sample_data.backtest(), SAMPLE,
                      sample_data.forecast_note() or why)
    now = _utcnow()
    try:
        payload = _ref_latest_forecast(ch, before_utc=now - timedelta(minutes=HORIZON))
    except Exception as e:  # noqa: BLE001
        if _no_forecast_table(e):
            return Result(None, LIVE, NO_FC_TABLE_NOTE)
        raise
    if payload is None:
        return Result(None, LIVE, "no forecast whose 10-minute holdout has finished yet")
    fc = Forecast.model_validate(payload)
    try:
        metrics = a_backtest(ch, fc.model_dump(mode="json"), as_of_utc=now)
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
    return Result(Backtest.model_validate({
        **metrics, "cutoff_utc": cutoff,
        "timestamps": [t for t, _ in actual], "actual": [v for _, v in actual],
        "predicted": fc.p50, "predicted_p10": fc.p10, "predicted_p90": fc.p90,
        "baseline": [b] * HORIZON,
        "history_timestamps": [t for t, _ in hist], "history": [v for _, v in hist],
    }), LIVE)


def get_recent_traces(limit: int = 8) -> Result[list[dict]]:
    ch = clickhouse()
    if ch is None:
        return Result(sample_data.recent_traces(), SAMPLE, _CH_REASON)
    rows = ch.query(
        f"""
        SELECT trace_id, argMax(tuple(timestamp_utc, agent_role, prompt_version,
               input_tokens, output_tokens, cost_usd), tuple(ingested_at, snapshot_hash)) AS s
        FROM {OBS_TABLE} WHERE billable_candidate = 1
        GROUP BY observation_id, trace_id ORDER BY s.1 DESC LIMIT {{n:UInt32}}
        """, parameters={"n": int(limit)}).result_rows
    base = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com").rstrip("/")
    project = os.getenv("LANGFUSE_PROJECT_ID")
    url = (lambda tid: f"{base}/project/{project}/traces/{tid}") if project \
        else (lambda tid: f"{base}/trace/{tid}")
    return Result([{"time": _utc(s[0]), "role": s[1], "prompt": s[2], "input_tokens": s[3],
                    "output_tokens": s[4], "cost_usd": s[5], "url": url(tid)}
                   for tid, s in rows], LIVE)


# --------------------------------------------------------------------------- block 4: impact (D)
def get_prompt_evals() -> Result[list[PromptEval]]:
    if not is_live():
        return Result(sample_data.prompt_evals(), SAMPLE,
                      "Part D evaluation not connected" if sample_data.scenario() == "current" else "")
    evidence = os.getenv("AGENTWATCH_MEASURED_EVIDENCE")
    if evidence:
        measured = MeasuredEvidence.model_validate_json(Path(evidence).read_bytes())
        return Result(measured.prompt_evals(), LIVE)
    fn = _resolve("evaluate", "get_prompt_evals")
    if fn is None:
        return Result([], LIVE, "Part D evaluation (src/worker/evaluate.py) not connected yet")
    return Result([PromptEval.model_validate(e) for e in fn()], LIVE)


# --------------------------------------------------------------------------- block 4: supervision (B)
_CONTROLS: dict[str, Any] = {}


def _state_db() -> str:
    if is_live():
        return os.getenv("AGENTWATCH_STATE_DB", "agentwatch.db")
    # SAMPLE mode never touches the real worker state.
    return str(Path(tempfile.gettempdir()) / f"agentwatch-sample-{sample_data.scenario()}.db")


def controls():
    """Part B's Controls on the state DB, with the worker row initialised. None if B is missing."""
    cls = _resolve("controls", "Controls")
    if cls is None:
        return None
    path = _state_db()
    if path not in _CONTROLS:
        c = cls(path)
        c.init_worker(AGENT_ID)
        _CONTROLS[path] = c
    return _CONTROLS[path]


def reset_sample_state() -> None:
    """Drop the SAMPLE state DB (used by the sidebar reset and tests)."""
    if is_live():
        return
    path = _state_db()
    _CONTROLS.pop(path, None)
    Path(path).unlink(missing_ok=True)


def get_supervision() -> Result[Optional[SupervisionState]]:
    c = controls()
    if c is None:
        return Result(None, SAMPLE, "Part B controls (src/supervisor/controls.py) not found")
    w = c.get_worker(AGENT_ID)
    with c.tx() as db:   # read-only: B has no list/history getters yet
        recs = [(json.loads(r["payload"]), r["status"])
                for r in db.execute("SELECT payload, status FROM recommendations").fetchall()]
        events = [json.loads(r["payload"]) for r in db.execute("SELECT payload FROM audit").fetchall()]
    recs = [Recommendation.model_validate({**p, "status": s}) for p, s in recs]
    recs.sort(key=lambda r: r.created_at)
    decisions = sorted(
        (Approval(recommendation_id=e["recommendation_id"], approved=e["status"] == "EXECUTED",
                  timestamp=e["timestamp"], execution_result=e["status"], decided_by=e["actor"],
                  action=e.get("recommendation", {}).get("action"))
         for e in events if e["status"] in ("EXECUTED", "REJECTED")),
        key=lambda a: a.timestamp)
    pending = next((r for r in reversed(recs) if r.status == "PENDING"), None)
    state = SupervisionState(agent_id=AGENT_ID, active_prompt=w["prompt"].upper(), paused=bool(w["paused"]),
                             pending=pending, latest=recs[-1] if recs else None, decisions=decisions)
    return Result(state, LIVE if is_live() else SAMPLE,
                  "" if is_live() else "Part B controls on a sample state DB")


def _quality_policy(live: bool) -> tuple[float, int | None]:
    if not live:
        # Explicit demo-only policy for the labelled ten-ticket fixture.
        return 0.9, 10
    try:
        floor = float(os.environ["AGENTWATCH_QUALITY_MINIMUM"])
        raw_n = os.getenv("AGENTWATCH_MIN_QUALITY_SAMPLES")
        n = int(raw_n) if raw_n else None
        if not 0 <= floor <= 1 or (n is not None and n < 1):
            raise ValueError
    except (KeyError, ValueError):
        raise ValueError("Set AGENTWATCH_QUALITY_MINIMUM in [0,1] and, optionally, "
                         "AGENTWATCH_MIN_QUALITY_SAMPLES to a positive integer") from None
    return floor, n


def recent_worker_cost(history: list[HistoryPoint]) -> float | None:
    """Mean of known USD/min values among the latest five time buckets."""
    recent = sorted(history, key=lambda point: point.minute_utc)[-5:]
    known = [point.cost_usd for point in recent if point.cost_usd is not None]
    return mean(known) if known else None


def approval_seconds_left(created_at: datetime | None, cutoff: datetime, *, ttl: int) -> float:
    now = _utcnow()
    created_at = created_at or now
    ages = [(now - _utc(t)).total_seconds() for t in (created_at, cutoff)]
    return -1 if min(ages) < 0 else ttl - max(ages)


def recommendation_blockers(spend_usd: Optional[float], forecast: Optional[Forecast],
                            budget_usd: float) -> list[str]:
    """Why the supervisor can't be asked right now (empty list = ready)."""
    why = []
    if _resolve("supervisor", "recommend") is None:
        why.append("Part B supervisor not found")
    if spend_usd is None:
        why.append("worker spend is unavailable (no priced worker calls)")
    if forecast is None:
        why.append("no forecast available")
    if not math.isfinite(budget_usd) or budget_usd <= 0:
        why.append("budget must be finite and positive")
    if is_live():
        if forecast is not None:
            if forecast.source != "langfuse":
                why.append("forecast is not from real traces")
            elif approval_seconds_left(None, forecast.cutoff_utc, ttl=ttl_seconds()) <= 0:
                why.append("forecast cutoff must have started and be less than the approval TTL old")
        if not os.getenv("MISTRAL_API_KEY"):
            why.append("MISTRAL_API_KEY not set")
        try:
            _quality_policy(True)
        except ValueError as exc:
            why.append(str(exc))
    return why


def request_recommendation(spend_usd: float, forecast: Forecast, budget_usd: float,
                           evals: list[PromptEval], *,
                           recent_cost_usd_per_min: float | None = None) -> Recommendation:
    """Ask B using its separate decision context and register PENDING only."""
    blockers = recommendation_blockers(spend_usd, forecast, budget_usd)
    if blockers:
        raise ValueError("; ".join(blockers))
    live = is_live()
    recommend = _resolve("supervisor", "recommend")
    c = controls()
    worker = c.get_worker(AGENT_ID)
    if worker["paused"]:
        raise ValueError("Worker is paused")
    current = worker["prompt"].upper()
    floor, min_samples = _quality_policy(live)
    current_eval = next((e for e in evals if e.prompt_version.strip().upper() == current
                         and e.tickets > 0), None)
    decision_context = {
        "agent_id": AGENT_ID,
        "active_prompt_version": current,
        "budget_usd_next_10_min": budget_usd,
        "recent_actual_cost_usd_per_min": recent_cost_usd_per_min,
        "quality_accuracy": current_eval.accuracy if current_eval else None,
        "quality_sample_size": current_eval.tickets if current_eval else 0,
        "quality_minimum": floor,
    }
    kwargs = {"min_quality_samples": min_samples}
    if live:
        load_b = _resolve("forecast_adapter", "load_part_b_forecast")
        forecast_b = load_b(clickhouse(), forecast.forecast_id)
        # Recheck the authoritative persisted cutoff immediately before calling B.
        cutoff = datetime.fromisoformat(forecast_b["cutoff_timestamp"])
        if approval_seconds_left(None, cutoff, ttl=ttl_seconds()) <= 0:
            raise ValueError("Persisted forecast cutoff is future or expired")
    else:
        to_b = _resolve("forecast_adapter", "to_part_b_forecast")
        forecast_b = to_b(forecast.model_dump(mode="json"))
        # Only the existing SAMPLE simulation uses a synthetic current cutoff.
        forecast_b["cutoff_timestamp"] = _utcnow().isoformat()
        kwargs["decider"] = sample_data.sample_decider
    rec = recommend(forecast_b, decision_context, evaluations=to_b_evaluations(evals, min_samples=min_samples), **kwargs)
    c.register(rec)
    return Recommendation.model_validate(rec)


def decide(recommendation_id: str, approved: bool, actor: str) -> str:
    """B's idempotent decision. Returns EXECUTED | REJECTED; raises on stale/expired."""
    return controls().decide(recommendation_id, approved=approved, actor=actor)


def ttl_seconds() -> int:
    c = controls()
    return int(getattr(c, "ttl", 120)) if c else 120
