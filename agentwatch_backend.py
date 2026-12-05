"""Small Mac operator commands for the real, bounded AgentWatch backend handoff."""
from __future__ import annotations

import argparse
import http.client
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.common.contracts import to_b_evaluations
from src.common.measured_evidence import MeasuredEvidence
from src.forecasting.agentwatch_connections import open_clickhouse, open_langfuse
from src.forecasting.forecast_adapter import load_part_b_forecast
from src.forecasting.ingest import get_minute_series, sync_observations
from src.supervisor.controls import Controls
from src.supervisor.prompts import SYSTEM_PROMPT
from src.supervisor.supervisor import build_context, recommend, validate_decision

AGENT = "support-agent"
DB = "agentwatch"
LARGE4 = "mistral-large-4-0"
MAX_OUTPUT = 2048
VERIFY_SQL = """
SELECT observation_id, s.1 AS agent_role, s.2 AS prompt_version, s.3 AS model,
       s.4 AS input_tokens, s.5 AS output_tokens, s.6 AS cost_usd
FROM (
    SELECT observation_id,
           argMax(tuple(agent_role, prompt_version, model, input_tokens, output_tokens, cost_usd,
                        billable_candidate), tuple(ingested_at, snapshot_hash)) AS s
    FROM agentwatch.agentwatch_observations
    WHERE trace_id = {trace_id:String}
    GROUP BY observation_id
)
WHERE s.7 = 1
ORDER BY observation_id
"""


def utcnow():
    return datetime.now(timezone.utc)


def controls():
    raw = os.getenv("AGENTWATCH_STATE_DB", "")
    if not raw or not Path(raw).is_absolute():
        raise ValueError("Set AGENTWATCH_STATE_DB to the absolute path shared with D")
    c = Controls(raw)
    c.init_worker(AGENT)
    return c


def ch_client():
    if os.getenv("CLICKHOUSE_DATABASE") != DB:
        raise ValueError("CLICKHOUSE_DATABASE must be agentwatch")
    return open_clickhouse()


def ticket():
    """One local synthetic-text ticket through the *real* provider, not a bulk generator."""
    from src.worker.agentwatch_support.config import SETTINGS
    from src.worker.agentwatch_support.session_service import SessionService

    if not all(os.getenv(k) for k in ("MISTRAL_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")):
        raise ValueError("Missing local Mistral or Langfuse credentials")
    c = controls()
    if c.get_worker(AGENT)["paused"]:
        raise ValueError("Worker is paused")
    started = utcnow().isoformat()
    with tempfile.TemporaryDirectory(prefix="agentwatch-one-ticket-") as tmp:
        with SessionService(path=Path(tmp) / "ticket.sqlite", run_dir=Path(tmp) / "runs") as service:
            state = service.send_message(
                service.create_session(), "I was charged twice for my subscription. What should I do?",
                ticket_id="integration-check", mode="live", retries=0,
            )
    return {"status": "ticket_observed" if state.get("trace_id") else "trace_missing",
            "source": "live_provider_test_ticket", "trace_id": state.get("trace_id"),
            "started_utc": started, "finished_utc": utcnow().isoformat(),
            "worker_prompt": state.get("prompt_version"), "model_calls": state.get("model_calls"),
            "provider_attempts": state.get("structured_output_attempts"),
            "max_model_calls": SETTINGS.max_model_calls, "worker_status": state.get("status"),
            "fallback_used": bool(state.get("fallback_used"))}


def verify_ticket(ch, lf, receipt):
    trace_id = receipt.get("trace_id")
    if (receipt.get("source") != "live_provider_test_ticket" or not isinstance(trace_id, str)
            or not re.fullmatch(r"[a-f0-9]{32}", trace_id)):
        raise ValueError("Expected the real provider ticket receipt")
    start = datetime.fromisoformat(receipt["started_utc"])
    sync = sync_observations(lf, ch, from_utc=start - timedelta(seconds=2), to_utc=utcnow(),
                             database=DB, trace_id=trace_id, page_size=100, max_pages=3)
    columns = ("observation_id", "agent_role", "prompt_version", "model",
               "input_tokens", "output_tokens", "cost_usd")
    rows = [dict(zip(columns, row)) for row in ch.query(
        VERIFY_SQL, parameters={"trace_id": trace_id},
    ).result_rows]
    expected = {"support-v1": "V1", "support-v2": "V2"}.get(receipt.get("worker_prompt"))
    priced = [row for row in rows if row["agent_role"] == "worker"
              and expected is not None and row["prompt_version"] == expected
              and row["input_tokens"] is not None and row["output_tokens"] is not None
              and row["cost_usd"] is not None]
    attempts = receipt.get("provider_attempts", receipt.get("model_calls"))
    complete = attempts is None or (type(attempts) is int and len(rows) == attempts)
    return {"status": "worker_cost_verified" if rows and complete and len(priced) == len(rows)
            and any(row["cost_usd"] > 0 for row in priced) else "worker_cost_unavailable",
            "trace_id": trace_id, "sync": sync, "observations": rows}


def readiness(ch):
    cutoff = utcnow().replace(second=0, microsecond=0) + timedelta(minutes=1)
    rows = get_minute_series(ch, cutoff_utc=cutoff, lookback_minutes=60, database=DB)
    known = sum(cost is not None for _, cost in rows)
    recent = sum(cost is not None for _, cost in rows[-5:])
    return {"status": "ready" if known >= 20 and recent else "insufficient_worker_history",
            "cutoff_utc": cutoff.isoformat(), "known_last_60": known, "required_last_60": 20,
            "known_last_5": recent, "required_last_5": 1}


def live_decider():
    """Reuse B's prompt/validator. Hard one POST cap; no retries, redirects or fallback."""
    from langfuse import get_client
    key = os.environ["MISTRAL_API_KEY"]
    if not all(os.getenv(k) for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")):
        raise ValueError("Missing local Langfuse credentials")
    lf = get_client()
    used = False

    def decide(context):
        nonlocal used
        if used:
            raise RuntimeError("Large 4 one-call cap reached")
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(context, allow_nan=False)}]
        payload = json.dumps({"model": LARGE4, "messages": messages, "max_tokens": MAX_OUTPUT,
                              "reasoning_effort": "low", "response_format": {"type": "json_object"}})
        try:
            with lf.start_as_current_observation(
                name="agentwatch-supervisor-live-backend", as_type="generation", model=LARGE4,
                metadata={"agent_role": "supervisor", "agent_id": "supervisor",
                          "forecast_id": context["forecast"]["forecast_id"]},
            ) as span:
                decide.trace_id = span.trace_id
                conn = http.client.HTTPSConnection("api.mistral.ai", timeout=45)
                try:
                    used = True
                    conn.request("POST", "/v1/chat/completions", body=payload,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
                    response = conn.getresponse()
                    if response.status != 200:
                        raise ValueError("Large 4 request did not return HTTP 200")
                    raw = json.loads(response.read(2_000_000))
                finally:
                    conn.close()
                usage = raw.get("usage") or {}
                known = {name: usage[field] for name, field in
                         (("input", "prompt_tokens"), ("output", "completion_tokens"), ("total", "total_tokens"))
                         if type(usage.get(field)) is int and usage[field] >= 0}
                if known:
                    span.update(usage_details=known)
                choice = raw["choices"][0]
                if choice.get("finish_reason") != "stop" or known.get("output", 0) >= MAX_OUTPUT:
                    raise ValueError("Large 4 did not finish within the token cap")
                content = choice["message"]["content"]
                if isinstance(content, list):
                    content = "".join(chunk["text"] for chunk in content if chunk.get("type") == "text")
                decision = validate_decision(json.loads(content), context)
                span.update(output={"action": decision["action"]})
                return decision
        finally:
            lf.flush()

    decide.trace_id = None
    return decide


def register_live(ch, c, forecast_id, budget, floor, evidence=None, min_samples=None, *, decider=None):
    forecast = load_part_b_forecast(ch, forecast_id, database=DB)
    worker = c.get_worker(AGENT)
    if worker["paused"]:
        raise ValueError("Worker is paused")
    active = worker["prompt"].upper()
    cutoff = datetime.fromisoformat(forecast["cutoff_timestamp"])
    age = (utcnow() - cutoff).total_seconds()
    if not 0 <= age < c.ttl:
        raise ValueError("Persisted live forecast cutoff is future or expired")

    comparative = {}
    count = 0
    accuracy = None
    if evidence is not None:
        evaluations = MeasuredEvidence.model_validate(evidence).prompt_evals()
        comparative = to_b_evaluations(evaluations, min_samples=min_samples)
        current = next(row for row in evaluations if row.prompt_version == active)
        accuracy, count = current.accuracy, current.tickets
    context = {"agent_id": AGENT, "active_prompt_version": active,
               "budget_usd_next_10_min": budget, "recent_actual_cost_usd_per_min": None,
               "quality_accuracy": accuracy, "quality_sample_size": count, "quality_minimum": floor}
    checked = build_context(forecast, context, comparative, min_quality_samples=min_samples)
    if not checked["budget_at_risk"] and not checked["quality_below_minimum"]:
        return {"status": "not_needed", "forecast_id": forecast_id, "attempts": 0}
    decide = decider or live_decider()
    recommendation = recommend(forecast, context, comparative,
                               min_quality_samples=min_samples, decider=decide)
    c.register(recommendation)
    result = {k: recommendation[k] for k in ("status", "recommendation_id", "forecast_id", "action",
                                             "current_prompt", "target_prompt", "cutoff_timestamp")}
    result["supervisor_trace_id"] = getattr(decide, "trace_id", None)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("ticket")
    verify = sub.add_parser("verify-ticket")
    verify.add_argument("receipt", type=Path)
    sub.add_parser("ready")
    ask = sub.add_parser("recommend")
    ask.add_argument("forecast_id")
    ask.add_argument("--budget", type=float, required=True)
    ask.add_argument("--quality-minimum", type=float, required=True)
    ask.add_argument("--measured-evidence", type=Path)
    ask.add_argument("--min-quality-samples", type=int)
    decision = sub.add_parser("decide")
    decision.add_argument("recommendation_id")
    decision.add_argument("--actor", required=True)
    gate = decision.add_mutually_exclusive_group(required=True)
    gate.add_argument("--approve", action="store_true")
    gate.add_argument("--reject", action="store_true")
    a = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).with_name(".env"))
    logging.disable(logging.CRITICAL)
    try:
        if a.action == "ticket":
            out = ticket()
        elif a.action == "decide":
            c = controls()
            result = c.decide(a.recommendation_id, approved=a.approve, actor=a.actor)
            worker = c.get_worker(AGENT)
            out = {"status": result, "prompt": worker["prompt"], "paused": bool(worker["paused"]),
                   "revision": worker["revision"]}
        else:
            ch = ch_client()
            try:
                if a.action == "verify-ticket":
                    out = verify_ticket(ch, open_langfuse(), json.loads(a.receipt.read_text()))
                elif a.action == "ready":
                    out = readiness(ch)
                else:
                    evidence_path = a.measured_evidence or os.getenv("AGENTWATCH_MEASURED_EVIDENCE")
                    evidence = json.loads(Path(evidence_path).read_text()) if evidence_path else None
                    out = register_live(ch, controls(), a.forecast_id, a.budget, a.quality_minimum,
                                        evidence, a.min_quality_samples)
            finally:
                ch.close()
    except Exception as exc:
        # Keep environment, driver messages, raw provider output and ticket content private.
        out = {"status": "failed", "stage": a.action, "error_type": type(exc).__name__}
    print(json.dumps(out, allow_nan=False))
    return 2 if out["status"] in {"failed", "trace_missing", "worker_cost_unavailable",
                                  "insufficient_worker_history"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
