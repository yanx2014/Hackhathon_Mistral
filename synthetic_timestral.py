"""Synthetic-only AgentWatch signal and real pinned Timestral inference."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from src.forecasting import forecast
from src.forecasting import ingest

LOOKBACK = 60
MASKED_INDEXES = frozenset({8, 41})


def _cutoff(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc).replace(second=0, microsecond=0)
    if value.utcoffset() is None:
        raise ValueError("cutoff requires a timezone")
    value = value.astimezone(timezone.utc)
    if value.second or value.microsecond:
        raise ValueError("cutoff must align to a minute")
    return value


def synthetic_minutes(cutoff_utc: datetime | None = None) -> list[tuple[datetime, float | None]]:
    """Sixty deterministic toy USD/min buckets; first 30 V1, then 30 higher-cost V2."""
    cutoff = _cutoff(cutoff_utc)
    rows = []
    for i in range(LOOKBACK):
        phase = i % 30
        cost = (
            0.0008 + 0.00004 * (phase % 6)
            if i < 30
            else 0.0040 + 0.00015 * (phase % 6) + 0.000025 * phase
        )
        rows.append((cutoff - timedelta(minutes=LOOKBACK - i),
                     None if i in MASKED_INDEXES else round(cost, 8)))
    return rows


def run_synthetic_forecast(cutoff_utc: datetime | None = None) -> dict:
    """Use actual pinned Timestral CPU for the toy series, with no hosted data or writes.

    The only test double is the minute reader. The project's production forecast
    helper supplies the real model, masks, quantiles, horizon and wire schema.
    """
    cutoff = _cutoff(cutoff_utc)
    rows = synthetic_minutes(cutoff)
    with patch.object(ingest, "get_minute_series", return_value=rows):
        result = forecast.forecast_next_minutes(
            None, cutoff_utc=cutoff, lookback_minutes=LOOKBACK,
            min_observed_minutes=LOOKBACK - len(MASKED_INDEXES), source="fixture", persist=False,
        )
    if result["source"] != "fixture":
        raise RuntimeError("synthetic run must remain tagged as fixture")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cutoff", type=datetime.fromisoformat, help="optional minute-aligned ISO UTC cutoff")
    args = parser.parse_args()
    print(json.dumps({"synthetic_only": True, "inference": "actual_timestral_cpu",
                      "forecast": run_synthetic_forecast(args.cutoff)}, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
