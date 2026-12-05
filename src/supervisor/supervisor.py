"""Validate Part A's cost forecast and build the supervisor's decision inputs."""

import json
import math
import os
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Literal, TypedDict
from uuid import uuid4

from .prompts import SYSTEM_PROMPT

ACTIONS = {"KEEP", "ROLLBACK_PROMPT", "PAUSE"}
PROMPT_VERSIONS = {"V1", "V2"}
FORECAST_FIELDS = {
    "forecast_id", "agent_id", "metric", "unit", "cutoff_timestamp",
    "interval_seconds", "horizon", "predicted_values", "predicted_total",
}
DECISION_FIELDS = {
    "agent_id", "active_prompt_version", "budget_usd_next_10_min",
    "recent_actual_cost_usd_per_min", "quality_accuracy", "quality_sample_size",
    "quality_minimum",
}
EVALUATION_FIELDS = ("accuracy_v1", "accuracy_v2", "avg_cost_v1", "avg_cost_v2")
TELEMETRY_SERIES = ("predicted_duration_ms", "predicted_input_tokens", "predicted_output_tokens")
TELEMETRY_SCALARS = ("duration_ms", "duration_limit_ms", "input_tokens", "output_tokens")


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError("Expected finite nonnegative number")
    return value


def accuracy(value):
    if number(value) > 1:
        raise ValueError("Accuracy must be in [0,1]")
    return value


def count(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"Expected integer >= {minimum}")
    return value


def identifier(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("Expected a nonempty identifier")
    return value


def parse_timestamp(value):
    value = identifier(value)
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        raise ValueError("Timezone required")
    return timestamp


def series(values):
    if not isinstance(values, (list, tuple)) or len(values) != 10:
        raise ValueError("Expected ten prediction values")
    return [number(value) for value in values]


def build_context(forecast, decision_context, evaluations=None, *, telemetry=None,
                  min_quality_samples=None):
    if not isinstance(forecast, Mapping) or set(forecast) != FORECAST_FIELDS:
        raise ValueError("Expected the nine-field cost forecast")
    if (forecast["metric"], forecast["unit"], forecast["interval_seconds"], forecast["horizon"]) != (
        "cost", "USD/min", 60, 10
    ):
        raise ValueError("Unexpected forecast contract")
    identifier(forecast["forecast_id"])
    agent_id = identifier(forecast["agent_id"])
    parse_timestamp(forecast["cutoff_timestamp"])
    values = series(forecast["predicted_values"])
    predicted_total = number(forecast["predicted_total"])
    if not math.isclose(sum(values), predicted_total, abs_tol=1e-8):
        raise ValueError("Forecast total mismatch")

    if not isinstance(decision_context, Mapping) or set(decision_context) != DECISION_FIELDS:
        raise ValueError("Unexpected decision context fields")
    decision_context = dict(decision_context)
    if decision_context["agent_id"] != agent_id:
        raise ValueError("Forecast and decision context agent IDs differ")
    prompt = decision_context["active_prompt_version"]
    if identifier(prompt) not in PROMPT_VERSIONS:
        raise ValueError("Expected active prompt version V1 or V2")
    budget = number(decision_context["budget_usd_next_10_min"])
    recent_cost = decision_context["recent_actual_cost_usd_per_min"]
    if recent_cost is not None:
        number(recent_cost)
    sample_size = count(decision_context["quality_sample_size"])
    current_accuracy = decision_context["quality_accuracy"]
    if current_accuracy is not None:
        accuracy(current_accuracy)
    if (current_accuracy is None) != (sample_size == 0):
        raise ValueError("Quality accuracy and sample size are inconsistent")
    quality_minimum = accuracy(decision_context["quality_minimum"])
    if min_quality_samples is not None:
        count(min_quality_samples, minimum=1)
    quality_sufficient = min_quality_samples is not None and sample_size >= min_quality_samples
    quality_below_minimum = current_accuracy < quality_minimum if quality_sufficient else None

    # This is the existing Part B evidence format. Ignore unrelated external metadata.
    if evaluations is not None and not isinstance(evaluations, Mapping):
        raise ValueError("Expected comparative evaluations")
    evaluations = evaluations if evaluations is not None else {}
    evidence = {}
    for key in EVALUATION_FIELDS:
        value = evaluations.get(key)
        evidence[key] = (accuracy(value) if key.startswith("accuracy") else number(value)) if value is not None else None

    if telemetry is not None and (
        not isinstance(telemetry, Mapping) or set(telemetry) - {*TELEMETRY_SCALARS, *TELEMETRY_SERIES}
    ):
        raise ValueError("Unexpected telemetry fields")
    telemetry = telemetry if telemetry is not None else {}
    metrics = {}
    for key in TELEMETRY_SCALARS:
        value = telemetry.get(key)
        metrics[key] = number(value) if value is not None else None
    for key in TELEMETRY_SERIES:
        values_for_metric = telemetry.get(key)
        metrics[key] = series(values_for_metric) if values_for_metric is not None else None
    latency_limit = metrics["duration_limit_ms"]
    predicted_duration = metrics["predicted_duration_ms"]
    observed_duration = metrics["duration_ms"]
    available_durations = [value for value in (observed_duration, *(predicted_duration or [])) if value is not None]
    latency_at_risk = (
        max(available_durations) > latency_limit
        if available_durations and latency_limit is not None else None
    )

    budget_at_risk = predicted_total > budget
    accuracy_v1, accuracy_v2 = evidence["accuracy_v1"], evidence["accuracy_v2"]
    cost_v1, cost_v2 = evidence["avg_cost_v1"], evidence["avg_cost_v2"]
    rollback_allowed = (
        budget_at_risk and prompt == "V2" and quality_sufficient
        and latency_limit is None  # Comparative V1 latency is unavailable.
        and current_accuracy is not None and accuracy_v1 is not None and accuracy_v2 is not None
        and accuracy_v1 >= max(quality_minimum, current_accuracy, accuracy_v2)
        and cost_v1 is not None and cost_v2 is not None and cost_v1 < cost_v2
    )
    return {
        "forecast": {**forecast, "predicted_values": values},
        "decision_context": decision_context,
        "evaluations": evidence,
        "telemetry": metrics,
        "min_quality_samples": min_quality_samples,
        "budget_at_risk": budget_at_risk,
        "quality_sample_sufficient": quality_sufficient,
        "quality_below_minimum": quality_below_minimum,
        "latency_at_risk": latency_at_risk,
        "rollback_allowed": rollback_allowed,
    }


def validate_decision(decision, context):
    if (
        not isinstance(decision, dict) or set(decision) != {"action", "reason"}
        or not isinstance(decision["action"], str) or decision["action"] not in ACTIONS
        or not isinstance(decision["reason"], str) or not decision["reason"].strip()
        or len(decision["reason"]) > 2000
    ):
        raise ValueError("Invalid model response")
    if decision["action"] == "ROLLBACK_PROMPT" and not context["rollback_allowed"]:
        raise ValueError("Unsafe rollback")
    if decision["action"] == "PAUSE" and not any(
        context[key] for key in ("budget_at_risk", "quality_below_minimum", "latency_at_risk")
    ):
        raise ValueError("Unnecessary intervention")
    return decision


class _ChatOptions(TypedDict, total=False):
    reasoning_effort: Literal["low"]


def call_mistral(context):
    from dotenv import load_dotenv
    load_dotenv()
    model = os.getenv("MISTRAL_MODEL", "mistral-large-4")
    options: _ChatOptions = {}
    try:
        from mistralai.client import Mistral
        if model.startswith("mistral-large-4"):
            options["reasoning_effort"] = "low"
    except ImportError:  # Older SDKs expose the client at package level.
        from importlib import import_module
        Mistral = getattr(import_module("mistralai"), "Mistral", None)
        if Mistral is None:
            raise
    from langfuse import get_client
    client = Mistral(api_key=os.environ["MISTRAL_API_KEY"])
    lf = get_client()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(context, allow_nan=False)},
    ]
    try:
        with lf.start_as_current_observation(
            name="agentwatch-supervisor", as_type="generation", model=model,
            input=messages,
            metadata={
                "agent_id": "supervisor",
                "agent_role": "supervisor",
                "forecast_id": context["forecast"]["forecast_id"],
            },
        ) as generation:
            response = client.chat.complete(
                model=model, messages=messages, max_tokens=2048, response_format={"type": "json_object"}, **options,
            )
            content = response.choices[0].message.content
            if isinstance(content, list):
                content = "".join(chunk.text for chunk in content if chunk.type == "text")
            usage = response.usage
            usage_details = None
            if usage is not None:
                usage_details = {
                    key: value for key, value in {
                        "input": usage.prompt_tokens,
                        "output": usage.completion_tokens,
                        "total": usage.total_tokens,
                    }.items() if value is not None
                }
            generation.update(output=content, usage_details=usage_details)
        return validate_decision(json.loads(content), context)
    finally:
        lf.flush()


def recommend(forecast, decision_context, evaluations=None, *, telemetry=None,
              min_quality_samples=None, decider=call_mistral):
    context = build_context(
        forecast, decision_context, evaluations,
        telemetry=telemetry, min_quality_samples=min_quality_samples,
    )
    # Give the decider a copy so even a custom decider cannot change validated inputs.
    decision = validate_decision(decider(json.loads(json.dumps(context))), context)
    return {
        "recommendation_id": str(uuid4()),
        "forecast_id": forecast["forecast_id"],
        "agent_id": forecast["agent_id"],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "cutoff_timestamp": forecast["cutoff_timestamp"],
        "current_prompt": context["decision_context"]["active_prompt_version"],
        "target_prompt": "V1" if decision["action"] == "ROLLBACK_PROMPT" else None,
        "status": "PENDING",
        **decision,
        "context": context,
        "predicted_total": context["forecast"]["predicted_total"],
        "budget_usd_next_10_min": context["decision_context"]["budget_usd_next_10_min"],
    }
