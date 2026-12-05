"""SYNTHETIC-only A→B→C rehearsal; never connects to worker data or ClickHouse."""
from __future__ import annotations

import argparse
import http.client
import json
import logging
import os
import tempfile
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from src.forecasting.forecast import MODEL_NAME, MODEL_REVISION
from src.forecasting.forecast_adapter import to_part_b_forecast
from src.supervisor.prompts import SYSTEM_PROMPT
from src.supervisor.supervisor import recommend
from synthetic_timestral import run_synthetic_forecast, synthetic_minutes

ROOT = Path(__file__).resolve().parent
BUNDLED = ROOT / "examples/agentwatch-e2e.synthetic.json"
LARGE4 = "mistral-large-4-0"
MAX_TOKENS = 2048
FINISH_REASONS = frozenset({"stop", "length", "model_length", "error", "tool_calls", "content_filter", "function_call"})
LIMIT_FINISH_REASONS = frozenset({"length", "model_length"})
TRACE_HOSTS = {"https://cloud.langfuse.com", "https://us.cloud.langfuse.com",
               "https://jp.cloud.langfuse.com"}


def forecast_evidence(use_recording=False):
    if use_recording:
        proof = json.loads(BUNDLED.read_text())
        if proof["label"] != "SYNTHETIC":
            raise ValueError("Non-synthetic recording")
        forecast = proof["forecast"]
    else:
        forecast = run_synthetic_forecast()
    if (forecast["source"], forecast["model_name"], forecast["model_revision"]) != (
        "fixture", MODEL_NAME, MODEL_REVISION
    ):
        raise ValueError("Expected the pinned Timestral synthetic forecast")
    cutoff = datetime.fromisoformat(forecast["cutoff_utc"])
    history = [{"label": "SYNTHETIC", "minute_utc": minute.isoformat(),
                "prompt_version": "V1" if idx < 30 else "V2", "cost_usd_per_min": cost}
               for idx, (minute, cost) in enumerate(synthetic_minutes(cutoff))]
    return {"label": "SYNTHETIC", "unit": "USD/min", "history": history, "forecast": forecast,
            "part_b_projection_synthetic": to_part_b_forecast(forecast)}


def decision_inputs(proof):
    f = proof["part_b_projection_synthetic"]
    last = [p["cost_usd_per_min"] for p in proof["history"][-5:]
            if p["cost_usd_per_min"] is not None]
    context = {
        "agent_id": f["agent_id"], "active_prompt_version": "V2",
        "budget_usd_next_10_min": f["predicted_total"] / 2,
        "recent_actual_cost_usd_per_min": sum(last) / len(last) if last else None,
        "quality_accuracy": 1.0, "quality_sample_size": 10, "quality_minimum": 0.9,
    }
    # Clearly synthetic, demonstration-only evaluations, not worker benchmarks.
    return context, {"accuracy_v1": 1.0, "accuracy_v2": 1.0,
                     "avg_cost_v1": 0.001, "avg_cost_v2": 0.003}


def check_dashboard(proof, sandbox):
    """Drive the existing Streamlit app, using actual forecast + simulated decision only."""
    from streamlit.testing.v1 import AppTest
    from src.common.contracts import Forecast, HistoryPoint, WorkerMetrics
    from src.dashboard import backend, sample_data

    forecast = Forecast.model_validate(proof["forecast"])
    points = [HistoryPoint(minute_utc=p["minute_utc"], cost_usd=p["cost_usd_per_min"],
                           requests=int(p["cost_usd_per_min"] is not None),
                           prompt_version=p["prompt_version"].lower()) for p in proof["history"]]
    known = [p.cost_usd for p in points if p.cost_usd is not None]
    metrics = WorkerMetrics(
        window_start_utc=points[0].minute_utc, window_end_utc=forecast.cutoff_utc,
        request_count=len(known), cost_known_requests=len(known),
        cost_usd=sum(known) if known else None,
    )
    out = {}
    former = sample_data.scenario()
    try:
        sample_data.set_scenario("demo")
        with patch.dict(os.environ, {"AGENTWATCH_FORCE_SAMPLE": "1"}), \
             patch.object(backend, "get_latest_forecast",
                          return_value=backend.Result(forecast, backend.SAMPLE, "SYNTHETIC: real Timestral")), \
             patch.object(backend, "get_cost_history", return_value=backend.Result(points, backend.SAMPLE)), \
             patch.object(backend, "get_worker_metrics", return_value=backend.Result(metrics, backend.SAMPLE)), \
             patch.object(backend, "get_backtest",
                          return_value=backend.Result(None, backend.SAMPLE, "No live holdout")):
            for approve, key in ((False, "reject"), (True, "approve")):
                path = str(sandbox / f"synthetic-{key}.sqlite")
                with patch.object(backend, "_state_db", return_value=path):
                    at = AppTest.from_file(str(ROOT / "src/dashboard/app.py"), default_timeout=45).run()
                    def button(prefix):
                        return next(b for b in at.button if b.label.startswith(prefix))
                    at.sidebar.number_input[0].set_value(max(0.001, forecast.total_p50 / 2)).run()
                    button("🧠").click().run()
                    controls = backend.controls()
                    state = backend.get_supervision().value
                    if at.exception or state.pending is None or state.pending.action.value != "ROLLBACK_PROMPT":
                        raise RuntimeError("Dashboard did not register a pending synthetic rollback")
                    before = controls.get_worker("support-agent")
                    if before["prompt"].upper() != "V2" or before["revision"] != 0:
                        raise RuntimeError("Worker state changed before human approval")
                    button("✅" if approve else "✖ Reject").click().run()
                    state = backend.get_supervision().value
                    after = controls.get_worker("support-agent")
                    expected = ("V1", 1, "EXECUTED") if approve else ("V2", 0, "REJECTED")
                    actual = (after["prompt"].upper(), after["revision"], state.decisions[-1].execution_result)
                    if at.exception or state.pending is not None or actual != expected:
                        raise RuntimeError("Dashboard did not apply the expected simulated decision")
                    out[key] = {"pending": "ROLLBACK_PROMPT", "prompt_before": "V2",
                                "prompt_after": actual[0], "revision_after": actual[1], "status": actual[2]}
                    backend._CONTROLS.pop(path, None)
    finally:
        sample_data.set_scenario(former)
    return out


class IncompleteGeneration(ValueError):
    """The provider reached a generation limit; do not decode or use its message."""


class Large4Once:
    """One HTTP request, optionally traced; no redirect, retry, or model fallback."""

    def __init__(self, *, with_langfuse=True):
        self.attempts = 0
        self.trace_id = None
        self.response_model = None
        self.usage = None
        self.finish_reason = None
        if not with_langfuse:
            self.key = os.getenv("MISTRAL_API_KEY")
            if not self.key:
                raise ValueError("Missing environment variables: MISTRAL_API_KEY")
            self.lf = None
            return
        names = ("MISTRAL_API_KEY", "AGENTWATCH_REHEARSAL_LANGFUSE_PUBLIC_KEY",
                 "AGENTWATCH_REHEARSAL_LANGFUSE_SECRET_KEY", "AGENTWATCH_REHEARSAL_LANGFUSE_BASE_URL")
        missing = [k for k in names if not os.getenv(k)]
        if missing:
            raise ValueError("Missing environment variables: " + ", ".join(missing))
        self.key, public, secret, host = (os.environ[k] for k in names)
        host = host.rstrip("/")
        if host not in TRACE_HOSTS or public == os.getenv("LANGFUSE_PUBLIC_KEY"):
            raise ValueError("Use the existing separate rehearsal Langfuse project, not the live one")
        from langfuse import Langfuse
        self.lf = Langfuse(public_key=public, secret_key=secret, base_url=host,
                           environment="agentwatch-synthetic-rehearsal", timeout=10)
        if not self.lf.auth_check():
            raise ValueError("Rehearsal Langfuse authentication failed")

    def __call__(self, context):
        if self.attempts:
            raise RuntimeError("Large 4 request cap reached")
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": "SYNTHETIC REHEARSAL, no real worker data.\n"
                     + json.dumps(context, allow_nan=False)}]
        payload = json.dumps({"model": LARGE4, "messages": messages, "max_tokens": MAX_TOKENS,
                              "reasoning_effort": "low", "response_format": {"type": "json_object"}})
        scope = nullcontext()
        if self.lf is not None:
            scope = self.lf.start_as_current_observation(
                name="SYNTHETIC AgentWatch supervisor rehearsal", as_type="generation", model=LARGE4,
                metadata={"synthetic": True, "agent_role": "supervisor",
                          "forecast_id": context["forecast"]["forecast_id"]},
                input=messages[-1]["content"],
            )
        with scope as span:
            if span is not None:
                self.trace_id = span.trace_id
            conn = http.client.HTTPSConnection("api.mistral.ai", timeout=45)
            try:
                self.attempts += 1   # even a timeout consumes the single allowed attempt
                conn.request("POST", "/v1/chat/completions", body=payload,
                             headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
                response = conn.getresponse()
                if response.status != 200:  # no response body or redirect is followed
                    raise ValueError(f"Large 4 HTTP {response.status}")
                raw = json.loads(response.read(2_000_000))
            finally:
                conn.close()
            self.response_model = raw["model"]
            usage = raw.get("usage")
            self.usage = {k: v for k, v in (usage.items() if isinstance(usage, dict) else ())
                          if k in ("prompt_tokens", "completion_tokens", "total_tokens") and type(v) is int}
            choice = raw["choices"][0]
            finish = choice.get("finish_reason")
            # Whitelist diagnostic values; never surface arbitrary provider strings.
            self.finish_reason = (finish if isinstance(finish, str) and finish in FINISH_REASONS
                                  else "unrecognized" if finish is not None else None)
            if (self.finish_reason in LIMIT_FINISH_REASONS
                    or self.usage.get("completion_tokens", 0) >= MAX_TOKENS):
                raise IncompleteGeneration("Large 4 reached a token limit; no recommendation was decoded")
            if self.finish_reason != "stop":
                raise ValueError("Large 4 did not report a completed response")
            content = choice["message"]["content"]
            if isinstance(content, list):
                content = "".join(chunk["text"] for chunk in content if chunk.get("type") == "text")
            result = json.loads(content)
            from src.supervisor.supervisor import validate_decision
            validate_decision(result, context)
            if span is not None:
                span.update(output=result, usage_details={
                    name: self.usage[key] for name, key in
                    (("input", "prompt_tokens"), ("output", "completion_tokens"), ("total", "total_tokens"))
                    if key in self.usage
                })
            return result

    def readback(self):
        self.lf.flush()
        if not self.trace_id:
            return False
        for i in range(3):  # Langfuse reads, never additional Mistral calls
            rows = self.lf.api.observations.get_many(trace_id=self.trace_id, limit=5, fields="core,basic")
            if any(row.name == "SYNTHETIC AgentWatch supervisor rehearsal" for row in rows.data):
                return True
            if i < 2:
                time.sleep(2)
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    hosted = parser.add_mutually_exclusive_group()
    hosted.add_argument("--large4", action="store_true", help="one hosted Large 4 call with isolated Langfuse")
    hosted.add_argument("--large4-no-langfuse", action="store_true",
                        help="one hosted Large 4 call on recorded synthetic data, no telemetry")
    parser.add_argument("--recorded-timestral", action="store_true",
                        help="use repository recording from actual pinned Timestral, no local inference")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    report_dir = Path(tempfile.mkdtemp(prefix="agentwatch-SYNTHETIC-"))
    report_path = report_dir / "report.synthetic.json"
    print(f"SYNTHETIC report: {report_path}", flush=True)
    report = {"label": "SYNTHETIC", "worker_side_execution": False, "large4": {"status": "not requested"}}
    exit_code = 0
    try:
        recorded = args.recorded_timestral or args.large4_no_langfuse
        proof = forecast_evidence(recorded)
        report.update(proof)
        report["timestral"] = "recorded_real_inference" if recorded else "actual_local_inference"
        if not args.large4_no_langfuse:
            with tempfile.TemporaryDirectory(prefix="agentwatch-synthetic-sqlite-") as tmp:
                report["dashboard_simulated_decisions"] = check_dashboard(proof, Path(tmp))
        if args.large4 or args.large4_no_langfuse:
            remote = None
            try:
                remote = Large4Once(with_langfuse=not args.large4_no_langfuse)
                context, evaluations = decision_inputs(proof)
                rec = recommend(proof["part_b_projection_synthetic"], context,
                                evaluations=evaluations, min_quality_samples=10, decider=remote)
                report["large4"] = {"status": "validated", "recommendation": rec}
            except IncompleteGeneration:
                report["large4"] = {"status": "incomplete_generation",
                                    "detail": "Token limit reached; no recommendation was decoded"}
                exit_code = 2
            except Exception as exc:
                report["large4"] = {"status": "blocked_or_failed", "error_type": type(exc).__name__}
                if isinstance(exc, ValueError) and str(exc).startswith(
                    ("Missing environment variables:", "Large 4 HTTP ", "Use the existing separate ",
                     "Rehearsal Langfuse authentication failed")
                ):
                    report["large4"]["detail"] = str(exc)
                exit_code = 2
            if args.large4_no_langfuse:
                report["large4"].update(
                    mode="no_langfuse", attempts=remote.attempts if remote else 0,
                    max_tokens=MAX_TOKENS, model=remote.response_model if remote else None,
                    usage=remote.usage if remote else None,
                    finish_reason=remote.finish_reason if remote else None,
                )
                if report["large4"]["status"] == "validated":
                    report["large4"]["label"] = "SYNTHETIC INPUT / REAL LARGE 4 INFERENCE"
            elif remote is not None:
                report["large4"].update(attempts=remote.attempts, max_tokens=MAX_TOKENS,
                                        model=remote.response_model, usage=remote.usage, trace_id=remote.trace_id,
                                        finish_reason=remote.finish_reason)
                try:
                    visible = remote.readback()
                except Exception:
                    visible = False
                report["large4"]["trace_readback_verified"] = visible
                if not visible:
                    exit_code = 2
    except Exception as exc:
        report["local_error_type"] = type(exc).__name__
        exit_code = 1
    report_path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"label": "SYNTHETIC", "timestral": report.get("timestral"),
                      "dashboard_simulated_decisions": report.get("dashboard_simulated_decisions"),
                      "large4": {k: v for k, v in report["large4"].items() if k != "recommendation"},
                      "local_error_type": report.get("local_error_type")}, allow_nan=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
