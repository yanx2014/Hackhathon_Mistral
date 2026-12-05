"""Local A→B smoke: pinned Timestral; synthetic worker values and decision; no services."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.forecasting.forecast import forecast_next_minutes
from src.forecasting.forecast_adapter import to_part_b_forecast
from src.supervisor.controls import Controls
from src.supervisor.supervisor import recommend


def main():
    cutoff = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    # 60 deterministic, minute-aligned toy costs; not ingested Langfuse records.
    rows = [
        (cutoff - timedelta(minutes=60 - i), None if i in (3, 29) else 0.001 + 0.00006 * (i % 20))
        for i in range(60)
    ]
    with patch("src.forecasting.ingest.get_minute_series", return_value=rows):
        forecast = forecast_next_minutes(None, cutoff_utc=cutoff, source="fixture", persist=False)
    assert forecast["source"] == "fixture"
    projected = to_part_b_forecast(forecast)
    assert projected["predicted_values"] == forecast["quantiles"]["p50"]
    assert projected["predicted_total"] == sum(projected["predicted_values"]) > 0
    context = {
        "agent_id": projected["agent_id"], "active_prompt_version": "V2",
        "budget_usd_next_10_min": projected["predicted_total"] / 2,
        "recent_actual_cost_usd_per_min": rows[-1][1],
        "quality_accuracy": None, "quality_sample_size": 0, "quality_minimum": 0.9,
    }
    decision = recommend(
        projected, context,
        decider=lambda _: {"action": "PAUSE", "reason": "Synthetic smoke: toy budget threshold exceeded."},
    )
    assert decision["status"] == "PENDING" and decision["context"]["budget_at_risk"]
    with TemporaryDirectory() as tmp:
        controls = Controls(str(Path(tmp) / "smoke.sqlite"))
        controls.init_worker(projected["agent_id"])
        rid = controls.register(decision)
        assert not controls.get_worker(projected["agent_id"])["paused"]
        status = controls.decide(rid, approved=False, actor="synthetic-local-smoke")
        assert status == "REJECTED"
        assert not controls.get_worker(projected["agent_id"])["paused"]
    print(json.dumps({
        "synthetic_only": True, "input_source": "fixture",
        "inference": "actual_timestral_cpu", "supervisor_decider": "stub_no_api",
        "live_storage": False, "local_rejection": status,
        "minutes": len(rows), "observed": forecast["input_window"]["observed_minutes"],
        "forecast": forecast, "part_b_projection_synthetic": projected,
        "supervisor": {"action": decision["action"], "initial_status": decision["status"],
                       "budget_at_risk": decision["context"]["budget_at_risk"]},
    }, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
