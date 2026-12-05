import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.supervisor.supervisor import recommend


def fixture():
    root = Path(__file__).parent / "fixtures"
    forecast, context, evaluations = (
        json.loads((root / f"mock_{name}.json").read_text())
        for name in ("forecast", "decision_context", "evaluations")
    )
    forecast["cutoff_timestamp"] = datetime.now(timezone.utc).isoformat()
    return forecast, context, evaluations


def make(action="ROLLBACK_PROMPT", *, context=None, forecast=None, evaluations=...,
         min_quality_samples=20, telemetry=None):
    f, c, e = fixture()
    return recommend(
        f if forecast is None else forecast, {**c, **(context or {})},
        e if evaluations is ... else evaluations, min_quality_samples=min_quality_samples,
        telemetry=telemetry, decider=lambda _: {"action": action, "reason": "test evidence"},
    )


def test_exceeded_future_budget():
    r = make()
    assert r["predicted_total"] > r["budget_usd_next_10_min"]
    assert r["context"]["budget_at_risk"] is True
    assert r["status"] == "PENDING"
    assert r["target_prompt"] == "V1"


@pytest.mark.parametrize("extra_budget", [0, 0.01])
def test_respected_future_budget(extra_budget):
    forecast, _, _ = fixture()
    inputs = {"budget_usd_next_10_min": forecast["predicted_total"] + extra_budget}
    assert make("KEEP", context=inputs)["context"]["budget_at_risk"] is False
    with pytest.raises(ValueError, match="Unnecessary"):
        make("PAUSE", context=inputs)


def test_historical_spending_does_not_count_against_future_budget():
    r = make("KEEP", context={
        "budget_usd_next_10_min": 0.07, "recent_actual_cost_usd_per_min": 10,
    })
    assert r["context"]["budget_at_risk"] is False


def test_unknown_action():
    with pytest.raises(ValueError, match="Invalid model response"):
        make("DELETE")


def test_missing_comparative_evidence_blocks_rollback():
    with pytest.raises(ValueError, match="Unsafe rollback"):
        make(evaluations=None)
    assert make("PAUSE", evaluations=None)["context"]["rollback_allowed"] is False


@pytest.mark.parametrize("min_quality_samples", [21, None])
def test_insufficient_or_unconfigured_quality_sample(min_quality_samples):
    with pytest.raises(ValueError, match="Unsafe rollback"):
        make(min_quality_samples=min_quality_samples)
    r = make("KEEP", min_quality_samples=min_quality_samples)
    assert r["context"]["quality_sample_sufficient"] is False
    assert r["context"]["quality_below_minimum"] is None


def test_quality_below_minimum_can_trigger_pause():
    r = make("PAUSE", context={"quality_accuracy": 0.85, "budget_usd_next_10_min": 1})
    assert r["context"]["quality_below_minimum"] is True
    assert r["context"]["budget_at_risk"] is False


@pytest.mark.parametrize("candidate_accuracy", [0.85, 0.94])
def test_rollback_requires_candidate_to_meet_quality_floor_and_comparison(candidate_accuracy):
    _, _, e = fixture()
    with pytest.raises(ValueError, match="Unsafe rollback"):
        make(evaluations={**e, "accuracy_v1": candidate_accuracy})


def test_latency_degradation_can_trigger_pause_without_budget_overrun():
    r = make("PAUSE", context={"budget_usd_next_10_min": 1}, telemetry={
        "duration_ms": 200, "duration_limit_ms": 300, "predicted_duration_ms": [200] * 9 + [350],
        "predicted_input_tokens": [20] * 10, "predicted_output_tokens": [15] * 10,
    })
    assert r["context"]["latency_at_risk"] is True
    assert r["context"]["budget_at_risk"] is False
    assert r["context"]["telemetry"]["predicted_output_tokens"] == [15] * 10
    with pytest.raises(ValueError, match="Unsafe rollback"):
        make(telemetry={"duration_limit_ms": 300})


def test_durations_are_not_summed():
    r = make("KEEP", telemetry={"duration_limit_ms": 300, "predicted_duration_ms": [200] * 10})
    assert r["context"]["latency_at_risk"] is False


def test_missing_latency_and_token_forecasts_are_null():
    context = make()["context"]
    assert context["latency_at_risk"] is None
    assert context["telemetry"]["predicted_duration_ms"] is None
    assert context["telemetry"]["predicted_input_tokens"] is None
    assert context["telemetry"]["predicted_output_tokens"] is None


@pytest.mark.parametrize("context", [
    {"agent_id": "other"}, {"active_prompt_version": "v2"}, {"quality_sample_size": True},
    {"quality_accuracy": 1.1}, {"budget_usd_next_10_min": -1}, {"unexpected": True},
])
def test_invalid_decision_context(context):
    with pytest.raises(ValueError):
        make("KEEP", context=context)


def test_bad_forecast_total():
    forecast, _, _ = fixture()
    with pytest.raises(ValueError, match="Forecast total mismatch"):
        make("KEEP", forecast={**forecast, "predicted_total": 0})


def test_forecast_contract_is_preserved():
    forecast, _, _ = fixture()
    assert make(forecast=forecast)["context"]["forecast"] == forecast
    with pytest.raises(ValueError, match="nine-field"):
        make(forecast={**forecast, "model_name": "timestral"})


def test_mistral_generation_records_supervisor_role_and_usage(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock

    result = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(
            content='{"action":"KEEP","reason":"test"}',
        ))],
        usage=SimpleNamespace(prompt_tokens=21, completion_tokens=8, total_tokens=29),
    )
    client = Mock()
    client.chat.complete.return_value = result
    generation = Mock()
    langfuse = Mock()
    langfuse.start_as_current_observation.return_value = nullcontext(generation)
    monkeypatch.setitem(sys.modules, "dotenv", SimpleNamespace(load_dotenv=Mock()))
    monkeypatch.setitem(sys.modules, "langfuse", SimpleNamespace(get_client=lambda: langfuse))
    monkeypatch.setitem(sys.modules, "mistralai", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mistralai.client", SimpleNamespace(Mistral=lambda **_: client))
    monkeypatch.setenv("MISTRAL_API_KEY", "fake-test-key")

    f, c, _ = fixture()
    assert recommend(f, c)["action"] == "KEEP"
    observation = langfuse.start_as_current_observation.call_args.kwargs
    assert observation["as_type"] == "generation"
    assert observation["metadata"]["agent_role"] == "supervisor"
    assert generation.update.call_args.kwargs["usage_details"] == {
        "input": 21, "output": 8, "total": 29,
    }
    langfuse.flush.assert_called_once()
