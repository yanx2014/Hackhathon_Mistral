"""One-minute AgentWatch cost forecasts; model and data provenance are separate."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from statistics import mean
from typing import Any

METRIC = "worker_cost_usd_per_minute"
MODEL_NAME = "mistralai/Timestral-5M"
MODEL_REVISION = "73cd6c88ad5ea05c6da29c31bc76a822c89f4cb9"
LEVELS = {"p10": 0.1, "p50": 0.5, "p90": 0.9}
MINUTE = timedelta(minutes=1)
HORIZON = 10
TABLE = "agentwatch_forecasts"


class ForecastNotReady(ValueError):
    """Expected, structured operational failure (not a synthetic forecast)."""

    def __init__(self, code: str, message: str, **details: Any):
        super().__init__(message)
        self.code, self.details = code, details

    def as_dict(self) -> dict[str, Any]:
        return {"status": "not_ready", "code": self.code, "message": str(self), **self.details}


def _utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must have a timezone")
    return value.astimezone(timezone.utc)


def _minute(value: datetime | str) -> datetime:
    result = _utc(value)
    if result.second or result.microsecond:
        raise ValueError("cutoff must be aligned to a minute")
    return result


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _clean(value: Any) -> float | None:
    if value is None:
        return None
    x = float(value)
    return x if math.isfinite(x) and x >= 0 else None


def _values(rows: Sequence[tuple[datetime, float | None]], end: datetime, n: int) -> list:
    expected = [end - MINUTE * i for i in range(n, 0, -1)]
    if [_utc(ts) for ts, _ in rows] != expected:
        raise ForecastNotReady("irregular_grid", "ClickHouse minute history does not match the requested UTC window")
    return [_clean(value) for _, value in rows]


@lru_cache(maxsize=1)
def _load_timestral(local_files_only: bool):
    from timestral import TimestralForecaster

    return TimestralForecaster.from_pretrained(
        MODEL_NAME, revision=MODEL_REVISION, device="cpu", local_files_only=local_files_only,
    )


def timestral_cpu(values: Sequence[float | None], horizon: int) -> dict[str, list[float]]:
    """Run official pinned weights, leaving absent measurements masked."""
    import torch

    model = _load_timestral(os.getenv("TIMESTRAL_LOCAL_FILES_ONLY") == "1")
    context = torch.tensor([[[float("nan") if x is None else x for x in values]]], dtype=torch.float32)
    with torch.inference_mode():
        output = model.forecast(context, prediction_length=horizon, observation_mask=torch.isfinite(context))
    return {key: output.quantile(q)[0, 0].tolist() for key, q in LEVELS.items()}


def _table(database: str | None) -> str:
    if database is None:
        return TABLE
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", database):
        raise ValueError("invalid ClickHouse database name")
    return f"`{database}`.{TABLE}"


FORECAST_SCHEMA = (
    ("forecast_id", "String"),
    ("cutoff_utc", "DateTime64(3, 'UTC')"),
    ("created_at_utc", "DateTime64(3, 'UTC')"),
    ("model_name", "String"),
    ("model_revision", "String"),
    ("source", "LowCardinality(String)"),
    ("payload_json", "String"),
)
FORECAST_COLUMNS = [name for name, _ in FORECAST_SCHEMA]


def _create_forecast_table(clickhouse, table: str, *, idempotent: bool = True) -> None:
    prefix = "IF NOT EXISTS " if idempotent else ""
    columns = ", ".join(f"{name} {type_}" for name, type_ in FORECAST_SCHEMA)
    clickhouse.command(
        f"CREATE TABLE {prefix}{table} ({columns}) "
        "ENGINE = MergeTree ORDER BY (cutoff_utc, forecast_id, created_at_utc)"
    )


def ensure_forecast_table(clickhouse, *, database: str | None = None) -> None:
    """Create the forecast table if absent, never replace or write existing data."""
    _create_forecast_table(clickhouse, _table(database))


def persist_forecast(clickhouse, result: Mapping[str, Any], *, database: str | None = None) -> None:
    table = _table(database)
    ensure_forecast_table(clickhouse, database=database)
    clickhouse.insert(
        table,
        [[result["forecast_id"], _utc(result["cutoff_utc"]), _utc(result["created_at_utc"]),
          result["model_name"], result["model_revision"], result["source"],
          json.dumps(result, allow_nan=False, sort_keys=True)]],
        column_names=FORECAST_COLUMNS,
    )


def forecast_next_minutes(
    clickhouse,
    *,
    cutoff_utc: datetime | str,
    lookback_minutes: int = 60,
    min_observed_minutes: int = 20,
    database: str | None = None,
    complete_through_utc: datetime | None = None,
    predictor=None,
    model_name: str = MODEL_NAME,
    model_revision: str = MODEL_REVISION,
    source: str = "langfuse",
    persist: bool = True,
    make_forecast=None,
) -> Any:
    """Return Issue #1 Forecast JSON fields or C's type via make_forecast(payload).

    Inject predictor(values, horizon) for the sponsor's verified SQL adapter;
    use an honest model_name/revision. Source='fixture' keeps fake data explicit.
    """
    from .ingest import get_minute_series

    if not 5 <= lookback_minutes <= 10080 or not 1 <= min_observed_minutes <= lookback_minutes:
        raise ValueError("invalid lookback/minimum")
    if source not in {"langfuse", "fixture"}:
        raise ValueError("source must be langfuse or fixture")
    if predictor is None and (model_name, model_revision) != (MODEL_NAME, MODEL_REVISION):
        raise ValueError("CPU model identity is pinned")
    if predictor is not None and source == "langfuse" and (model_name, model_revision) == (MODEL_NAME, MODEL_REVISION):
        raise ValueError("an injected live predictor needs an explicit model identity")
    if not model_name.strip() or not model_revision.strip():
        raise ValueError("model identity and revision must not be empty")
    cutoff = _minute(cutoff_utc)
    history = get_minute_series(
        clickhouse, cutoff_utc=cutoff, lookback_minutes=lookback_minutes,
        database=database, complete_through_utc=complete_through_utc, as_of_utc=cutoff,
    )
    values = _values(history, cutoff, lookback_minutes)
    observed = sum(x is not None for x in values)
    if observed < min_observed_minutes:
        raise ForecastNotReady("insufficient_observations", "not enough known worker cost minutes", observed=observed, required=min_observed_minutes)
    recent = [x for x in values[-5:] if x is not None]
    if not recent:
        raise ForecastNotReady("missing_baseline", "none of the five preceding minutes has a known cost")
    raw = (predictor or timestral_cpu)(values, HORIZON)
    quantiles = {label: [float(x) for x in raw[label]] for label in LEVELS}
    if any(len(row) != HORIZON or any(not math.isfinite(x) or x < 0 for x in row) for row in quantiles.values()):
        raise ForecastNotReady("invalid_model_output", "model must provide 10 finite nonnegative values per quantile")
    if any(a > b or b > c for a, b, c in zip(quantiles["p10"], quantiles["p50"], quantiles["p90"])):
        raise ForecastNotReady("crossing_quantiles", "model returned unordered quantiles")
    created = datetime.now(timezone.utc)
    window = {"start_utc": _iso(cutoff - MINUTE * lookback_minutes),
              "end_exclusive_utc": _iso(cutoff), "minutes": lookback_minutes,
              "observed_minutes": observed, "missing_minutes": lookback_minutes - observed,
              "baseline": {"name": "last_five_minute_average", "value": mean(recent), "n": len(recent)}}
    identity = [source, _iso(cutoff), model_name, model_revision, values,
                quantiles, _iso(created)]
    result = {
        "forecast_id": hashlib.sha256(json.dumps(identity, allow_nan=False, sort_keys=True).encode()).hexdigest(),
        "cutoff_utc": _iso(cutoff), "metric": METRIC, "unit": "USD/min",
        "future_timestamps_utc": [_iso(cutoff + MINUTE * j) for j in range(HORIZON)],
        "quantiles": quantiles, "model_name": model_name, "model_revision": model_revision,
        "created_at_utc": _iso(created), "input_window": window, "source": source,
    }
    validated = make_forecast(result) if make_forecast else result
    if persist:
        persist_forecast(clickhouse, result, database=database)
    return validated


def backtest(
    clickhouse,
    forecast: Mapping[str, Any],
    *,
    as_of_utc: datetime | str,
    database: str | None = None,
    complete_through_utc: datetime | None = None,
) -> dict[str, Any]:
    """Score only known labels from the same clock grid; never treat missing as zero."""
    from .ingest import get_minute_series

    cutoff = _minute(forecast["cutoff_utc"])
    created = _utc(forecast["created_at_utc"])
    as_of = _utc(as_of_utc)
    target_end = cutoff + MINUTE * HORIZON
    expected = [_iso(cutoff + MINUTE * j) for j in range(HORIZON)]
    if [_iso(_utc(x)) for x in forecast["future_timestamps_utc"]] != expected:
        raise ValueError("forecast targets do not match cutoff and 10-minute grid")
    if as_of < target_end or as_of < created:
        raise ForecastNotReady("holdout_not_mature", "target window has not fully ended")
    actual_rows = get_minute_series(
        clickhouse, cutoff_utc=target_end, lookback_minutes=HORIZON,
        database=database, complete_through_utc=complete_through_utc, as_of_utc=as_of,
    )
    actual = _values(actual_rows, target_end, HORIZON)
    quantiles = forecast["quantiles"]
    baseline = float(forecast["input_window"]["baseline"]["value"])
    valid = [(i, y) for i, y in enumerate(actual) if y is not None]
    if not valid:
        raise ForecastNotReady("no_observed_targets", "no eligible holdout minute has a known cost")
    errors = [abs(quantiles["p50"][i] - y) for i, y in valid]
    base_errors = [abs(baseline - y) for _, y in valid]
    protocol = "fixture" if forecast["source"] == "fixture" else (
        "prospective_candidate" if created < cutoff else "chronological_replay"
    )
    return {
        "forecast_id": forecast["forecast_id"], "source": forecast["source"],
        "protocol": protocol, "as_of_utc": _iso(as_of),
        "n_observed": len(valid), "n_targets": HORIZON,
        "mae_usd_per_min": mean(errors), "baseline_mae_usd_per_min": mean(base_errors),
        "actual_total_usd_observed_minutes": sum(y for _, y in valid),
        "predicted_total_usd_observed_minutes": sum(quantiles["p50"][i] for i, _ in valid),
        "baseline_total_usd_observed_minutes": len(valid) * baseline,
        "p10_p90_coverage": mean(quantiles["p10"][i] <= y <= quantiles["p90"][i] for i, y in valid),
    }
