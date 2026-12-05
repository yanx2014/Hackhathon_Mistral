"""Adapt Part A forecast JSON for Parts B/C without a competing contract model."""
from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from forecast import HORIZON, LEVELS, METRIC

FIELDS = (
    "forecast_id", "cutoff_utc", "metric", "unit", "future_timestamps_utc",
    "quantiles", "model_name", "model_revision", "created_at_utc", "input_window", "source",
)


def _utc(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO 8601 UTC timestamp")
    try:
        # Keep the original JSON string; this parse only validates the event grid.
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{field} must be an ISO 8601 UTC timestamp") from None
    if "T" not in value or t.utcoffset() != timedelta(0):
        raise ValueError(f"{field} must be an ISO 8601 UTC timestamp")
    return t


def _wire(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError("forecast must be a JSON object")
    missing = [key for key in FIELDS if key not in payload]
    if missing:
        raise ValueError("forecast is missing required fields: " + ", ".join(missing))
    out = {key: payload[key] for key in FIELDS}
    for key in ("forecast_id", "model_name", "model_revision"):
        if not isinstance(out[key], str) or not out[key].strip():
            raise ValueError(f"{key} must be a non-empty string")
    if out["metric"] != METRIC or out["unit"] != "USD/min":
        raise ValueError("unexpected forecast metric or unit")
    if out["source"] not in ("fixture", "langfuse"):
        raise ValueError("source must be fixture or langfuse")
    if not isinstance(out["input_window"], Mapping):
        raise ValueError("input_window must be an object")

    cutoff = _utc(out["cutoff_utc"], "cutoff_utc")
    if cutoff.second or cutoff.microsecond:
        raise ValueError("cutoff_utc must be aligned to a minute")
    _utc(out["created_at_utc"], "created_at_utc")
    targets = out["future_timestamps_utc"]
    if not isinstance(targets, (list, tuple)) or len(targets) != HORIZON:
        raise ValueError("future_timestamps_utc must contain ten items")
    if any(_utc(ts, "future_timestamps_utc") != cutoff + timedelta(minutes=i)
           for i, ts in enumerate(targets)):
        raise ValueError("forecast timestamps must be the ten minute starts from cutoff_utc")

    qs = out["quantiles"]
    if not isinstance(qs, Mapping) or set(qs) != set(LEVELS):
        raise ValueError("quantiles must contain p10, p50, and p90")
    for label in LEVELS:
        values = qs[label]
        if (not isinstance(values, (list, tuple)) or len(values) != HORIZON
                or any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in values)):
            raise ValueError(f"{label} must contain ten finite nonnegative numbers")
    if any(a > b or b > c for a, b, c in zip(qs["p10"], qs["p50"], qs["p90"])):
        raise ValueError("forecast quantiles cross")
    try:
        # Deep copy to plain JSON types and reject NaN/Inf anywhere, including metadata.
        return json.loads(json.dumps(out, allow_nan=False))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("forecast must contain only finite JSON values") from None


def adapt_forecast(payload: Mapping[str, Any], *, contract: Any = None) -> dict[str, Any]:
    """Get the issue #1 wire JSON, optionally validating through C's Pydantic model.

    No automatic import or claim about team compatibility: pass contracts.Forecast
    when C's implementation is available. The B wire is not converted or relabeled.
    """
    wire = _wire(payload)
    if contract is not None:
        try:
            checked = contract.model_validate(wire).model_dump(mode="json")
        except Exception:
            # Do not echo Pydantic's input payload or arbitrary contract exception text.
            raise ValueError("contracts.Forecast rejected the Part A wire payload") from None
        checked = _wire(checked)
        same_values = dict(checked)
        for key in ("cutoff_utc", "created_at_utc"):
            if _utc(checked[key], key) == _utc(wire[key], key):
                same_values[key] = wire[key]
        if [_utc(ts, "future_timestamps_utc") for ts in checked["future_timestamps_utc"]] == [
            _utc(ts, "future_timestamps_utc") for ts in wire["future_timestamps_utc"]
        ]:
            same_values["future_timestamps_utc"] = wire["future_timestamps_utc"]
        if same_values != wire:
            raise ValueError("contracts.Forecast changed the wire content; coordinate with Part C")
    return wire


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("forecast_json", type=Path)
    parser.add_argument("--validate-contract", action="store_true",
                        help="also validate through Part C's contracts.Forecast")
    args = parser.parse_args()
    contract = None
    if args.validate_contract:
        try:
            from contracts import Forecast as contract
        except ImportError:
            parser.error("Part C's contracts.Forecast is unavailable")
    try:
        payload = json.loads(args.forecast_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        parser.error("unable to read a valid forecast JSON file")
    try:
        result = adapt_forecast(payload, contract=contract)
    except (ValueError, OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
