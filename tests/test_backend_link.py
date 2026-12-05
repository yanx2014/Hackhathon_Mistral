"""Backend integration boundaries: real SQLite, no hosted models or data."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import pytest

from agentwatch_backend import readiness, register_live, verify_ticket
from src.forecasting.ingest import _snapshot, sync_observations
from src.supervisor.controls import Controls
from src.worker.agentwatch_support.supervisor_state import WorkerPaused, approved_prompt

UTC = timezone.utc


def test_v2_metadata_does_not_convert_missing_pricing_to_zero():
    now = datetime.now(UTC)
    for source, cost, expected in (
        ("unavailable", 0, None),
        ("langfuse_pricing_if_matched", 0, None),
        ("langfuse_pricing_if_matched", 0.002, 0.002),
        ("provider_usd", 0, 0),
    ):
        obs = {"id": "obs", "traceId": "trace", "type": "GENERATION", "startTime": now,
               "totalCost": cost, "usageDetails": {"input": 23, "input_cached": 10, "output": 12}, "promptVersion": 99,
               "metadata": {"agent_role": "worker", "prompt_version": "V2", "cost_source": source}}
        row = _snapshot(obs, {}, now)
        assert row[3] == "worker"
        assert row[5:9] == ("V2", 33, 12, expected)


def test_trace_filtered_sync_drops_unrelated_rows():
    now = datetime.now(UTC)
    lf, ch = Mock(), Mock()
    lf.api.observations.get_many.return_value = {"data": [
        {"id": "included", "trace_id": "right", "type": "GENERATION", "start_time": now},
        {"id": "excluded", "trace_id": "other", "type": "GENERATION", "start_time": now},
    ], "meta": {"cursor": None}}
    ch.query.return_value.result_rows = []
    summary = sync_observations(lf, ch, trace_id="right",
                                from_utc=now - timedelta(minutes=1), to_utc=now + timedelta(minutes=1))
    assert lf.api.observations.get_many.call_args.kwargs["trace_id"] == "right"
    assert summary["inserted"] == 1
    assert ch.insert.call_args.args[1][0][0] == "included"


def test_trace_readback_requires_matching_prompt_and_complete_cost():
    ch, lf = Mock(), Mock()
    trace = "f" * 32
    receipt = {"source": "live_provider_test_ticket", "trace_id": trace,
               "started_utc": datetime.now(UTC).isoformat(), "worker_prompt": "support-v2"}
    with patch("agentwatch_backend.sync_observations", return_value={"inserted": 1}) as sync:
        ch.query.return_value.result_rows = [("obs", "worker", "V2", "model", 30, 12, None)]
        assert verify_ticket(ch, lf, receipt)["status"] == "worker_cost_unavailable"
        ch.query.return_value.result_rows = [("obs", "worker", "V2", "model", 30, 12, 0.001)]
        assert verify_ticket(ch, lf, receipt)["status"] == "worker_cost_verified"
        assert verify_ticket(ch, lf, {**receipt, "model_calls": 2})["status"] == "worker_cost_unavailable"
        assert sync.call_args.kwargs["trace_id"] == trace


def test_readiness_counts_distinct_known_minutes_without_filling_gaps():
    with patch("agentwatch_backend.get_minute_series", return_value=[(None, None)] * 59 + [(None, 0.001)]):
        summary = readiness(Mock())
    assert summary["status"] == "insufficient_worker_history"
    assert summary["known_last_60"] == summary["known_last_5"] == 1


def forecast_projection(forecast_id="persisted-test-row"):
    return {"forecast_id": forecast_id, "agent_id": "support-agent", "metric": "cost",
            "unit": "USD/min", "interval_seconds": 60, "horizon": 10,
            "cutoff_timestamp": datetime.now(UTC).isoformat(),
            "predicted_values": [0.01] * 10, "predicted_total": 0.1}


def test_persisted_forecast_boundary_and_human_approval_change_worker_prompt(tmp_path, monkeypatch):
    ch = Mock()
    control_path = tmp_path / "test.sqlite"
    monkeypatch.setenv("AGENTWATCH_STATE_DB", str(control_path))
    c = Controls(str(control_path))
    c.init_worker("support-agent")
    f = forecast_projection()
    evidence = {"source": "measured_worker_evaluation", "versions": {
        "V1": {"accuracy": 1.0, "sample_size": 10, "avg_cost_usd": 0.002},
        "V2": {"accuracy": 1.0, "sample_size": 10, "avg_cost_usd": 0.004},
    }}
    simulated = Mock(return_value={"action": "ROLLBACK_PROMPT", "reason": "test backend fixture"})
    # The forecast read boundary is mocked for this test; the live guard is tested below.
    with patch("agentwatch_backend.load_part_b_forecast", return_value=f) as load:
        assert register_live(ch, c, f["forecast_id"], 0.5, 0.9, decider=simulated)["status"] == "not_needed"
        simulated.assert_not_called()
        rec = register_live(ch, c, f["forecast_id"], 0.05, 0.9, evidence, 10, decider=simulated)
        load.assert_called_with(ch, f["forecast_id"], database="agentwatch")
    assert approved_prompt() == "support-v2"
    assert rec["status"] == "PENDING" and rec["action"] == "ROLLBACK_PROMPT"
    c.decide(rec["recommendation_id"], approved=True, actor="tester")
    assert approved_prompt() == "support-v1"


def test_live_fixture_is_rejected_before_provider(tmp_path):
    p = json.loads(open("examples/agentwatch-e2e.synthetic.json", encoding="utf-8").read())["forecast"]
    ch = Mock()
    ch.query.return_value.result_rows = [("fixture", p["model_name"], p["model_revision"], json.dumps(p))]
    c = Controls(str(tmp_path / "test.sqlite"))
    c.init_worker("support-agent")
    decider = Mock()
    with pytest.raises(ValueError, match="persisted Langfuse"):
        register_live(ch, c, p["forecast_id"], 0.05, 0.9, decider=decider)
    decider.assert_not_called()


@pytest.mark.parametrize("v2_cost", [0.002, 0.0, None])
def test_dashboard_reads_only_measured_evidence(tmp_path, monkeypatch, v2_cost):
    from src.dashboard import backend

    monkeypatch.setattr(backend, "is_live", lambda: True)
    source = tmp_path / "eval.json"
    monkeypatch.setenv("AGENTWATCH_MEASURED_EVIDENCE", str(source))
    values = {"versions": {
        "V1": {"sample_size": 10, "accuracy": 0.9, "avg_cost_usd": 0.001},
        "V2": {"sample_size": 10, "accuracy": 0.8, "avg_cost_usd": v2_cost},
    }}
    source.write_text(json.dumps({**values, "source": "fixture"}))
    with pytest.raises(ValueError):
        backend.get_prompt_evals()
    source.write_text(json.dumps({**values, "source": "measured_worker_evaluation"}))
    rows = backend.get_prompt_evals().value
    assert [(r.prompt_version, r.correct, r.tickets, r.avg_cost_usd) for r in rows] == [
        ("V1", 9, 10, 0.001), ("V2", 8, 10, v2_cost),
    ]


@pytest.mark.parametrize("cost", [-0.001, "0.001", float("inf"), float("nan")])
def test_measured_cost_rejects_invalid_values(cost):
    from pydantic import ValidationError

    from src.common.measured_evidence import VersionMeasurement

    with pytest.raises(ValidationError, match="avg_cost_usd"):
        VersionMeasurement(sample_size=10, accuracy=0.8, avg_cost_usd=cost)


def test_undersized_reference_cohort_cannot_unlock_rollback():
    from src.common.contracts import PromptEval, to_b_evaluations

    evaluations = [PromptEval(prompt_version=v, correct=n, tickets=n, avg_cost_usd=0.01)
                   for v, n in (("V1", 1), ("V2", 10))]
    comparable = to_b_evaluations(evaluations, min_samples=10)
    assert set(comparable) == {"accuracy_v2", "avg_cost_v2"}
