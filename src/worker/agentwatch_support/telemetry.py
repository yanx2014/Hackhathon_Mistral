"""Read-only telemetry tools over the worker's own run events (operator sessions only).

Sources:
- SqliteTelemetry reads the `turns.event` JSON the SessionService already stores (read-only connection).
- ClickHouseTelemetry reads `agent_events` with one fixed, parameterised SELECT.

Both return the same event dicts, so the aggregation below is shared. Results never contain message
text, answers or full identifiers: only operational metadata.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

MIN_WINDOW, MAX_WINDOW, DEFAULT_WINDOW = 5, 1440, 1440
MAX_LIMIT, DEFAULT_LIMIT = 20, 5
SCAN_LIMIT = 5000
OPS_TOPIC = "agent_operations"
FIELDS = ("timestamp", "run_id", "status", "prompt_version", "latency_seconds", "input_tokens", "output_tokens",
          "estimated_cost_usd", "usage_complete", "fallback_used", "structured_output_failures",
          "last_model_error_type", "model", "topic")


def clamp_window(minutes: int | None) -> int:
    return max(MIN_WINDOW, min(MAX_WINDOW, int(minutes or DEFAULT_WINDOW)))


def window_label(minutes: int) -> str:
    if minutes % 1440 == 0:
        days = minutes // 1440
        return "24 hours" if days == 1 else f"{days} days"
    if minutes % 60 == 0:
        hours = minutes // 60
        return "hour" if hours == 1 else f"{hours} hours"
    return f"{minutes} minutes"


def clamp_limit(limit: int | None) -> int:
    return max(1, min(MAX_LIMIT, int(limit or DEFAULT_LIMIT)))


class TelemetryStore(Protocol):
    source: str

    def events(self, window_minutes: int) -> list[dict[str, Any]]:
        """Operational events newer than the window, newest first."""


def _since(window_minutes: int, now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) - timedelta(minutes=window_minutes)


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        ts = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


class SqliteTelemetry:
    source = "sqlite"

    def __init__(self, path: Path | str, now=None):
        self.path = Path(path)
        self._now = now

    def events(self, window_minutes: int) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        since = _since(window_minutes, self._now() if self._now else None)
        uri = self.path.resolve().as_uri() + "?mode=ro"  # read-only: this store can never write
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            try:
                rows = db.execute("SELECT event FROM turns WHERE event IS NOT NULL ORDER BY rowid DESC LIMIT ?",
                                  (SCAN_LIMIT,)).fetchall()
            except sqlite3.OperationalError:
                return []
        out = []
        for (raw,) in rows:
            try:
                event = json.loads(raw)
            except (TypeError, ValueError):
                continue
            ts = _parse_ts(event.get("timestamp"))
            if ts and ts >= since:
                out.append({key: event.get(key) for key in FIELDS})
        return sorted(out, key=lambda e: str(e["timestamp"]), reverse=True)


CLICKHOUSE_QUERY = (
    "SELECT timestamp, toString(run_id) AS run_id, status, prompt_version, latency_seconds, input_tokens, "
    "output_tokens, estimated_cost_usd, usage_complete, fallback_used, structured_output_failures, "
    "last_model_error_type, model, topic FROM agent_events FINAL "
    "WHERE timestamp >= now64(6) - toIntervalMinute({window:UInt32}) "
    "ORDER BY timestamp DESC LIMIT {scan:UInt32}"
)


class ClickHouseTelemetry:
    source = "clickhouse"

    def __init__(self, client_factory=None):
        self._factory = client_factory or _clickhouse_client

    def events(self, window_minutes: int) -> list[dict[str, Any]]:
        with self._factory() as client:
            result = client.query(CLICKHOUSE_QUERY, parameters={"window": window_minutes, "scan": SCAN_LIMIT})
            rows = list(result.named_results())
        return [{key: row.get(key) for key in FIELDS} for row in rows]


def _clickhouse_client():
    import clickhouse_connect
    secure = os.getenv("CLICKHOUSE_SECURE", "true").lower() == "true"
    return clickhouse_connect.get_client(
        host=os.environ["CLICKHOUSE_HOST"], port=int(os.getenv("CLICKHOUSE_PORT", "8443" if secure else "8123")),
        username=os.getenv("CLICKHOUSE_USER", "default"), password=os.getenv("CLICKHOUSE_PASSWORD", ""),
        database=os.getenv("CLICKHOUSE_DATABASE", "default"), secure=secure, connect_timeout=3,
        send_receive_timeout=10,
    )


def default_store(sqlite_path: Path | str) -> TelemetryStore:
    """SQLite unless AGENTWATCH_TELEMETRY_SOURCE=clickhouse and ClickHouse is configured."""
    if os.getenv("AGENTWATCH_TELEMETRY_SOURCE", "sqlite").lower() == "clickhouse" and os.getenv("CLICKHOUSE_HOST"):
        return ClickHouseTelemetry()
    return SqliteTelemetry(sqlite_path)


# ------------------------------------------------------------------ aggregation

def _workload(events: list[dict[str, Any]], prompt_version: str | None = None) -> list[dict[str, Any]]:
    """Customer-facing runs only: operator telemetry questions don't count as worker load."""
    return [e for e in events if e.get("topic") != OPS_TOPIC
            and (prompt_version is None or e.get("prompt_version") == prompt_version)]


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)], 3)


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = [float(r["latency_seconds"]) for r in rows if r.get("latency_seconds") is not None]
    costs = [r.get("estimated_cost_usd") for r in rows]
    known = [float(c) for c in costs if c is not None]
    return {
        "runs": len(rows),
        "completed": sum(r.get("status") == "completed" for r in rows),
        "escalated": sum(r.get("status") == "escalated" for r in rows),
        "avg_latency_seconds": round(sum(latencies) / len(latencies), 3) if latencies else None,
        "p95_latency_seconds": _p95(latencies),
        "input_tokens": sum(int(r.get("input_tokens") or 0) for r in rows),
        "output_tokens": sum(int(r.get("output_tokens") or 0) for r in rows),
        # A partial or missing price is "unavailable", never 0.
        "estimated_cost_usd": round(sum(known), 6) if rows and len(known) == len(rows) else None,
        "usage_complete_runs": sum(bool(r.get("usage_complete")) for r in rows),
    }


def get_run_stats(store: TelemetryStore, window_minutes: int | None = None, prompt_version: str | None = None):
    window = clamp_window(window_minutes)
    rows = _workload(store.events(window), prompt_version)
    return {"tool": "get_run_stats", "source": store.source, "window_minutes": window, "window": window_label(window),
            "prompt_version": prompt_version or "all", **_stats(rows)}


def get_failures(store: TelemetryStore, window_minutes: int | None = None, prompt_version: str | None = None):
    window = clamp_window(window_minutes)
    rows = _workload(store.events(window), prompt_version)
    errors = Counter(r["last_model_error_type"] for r in rows if r.get("last_model_error_type"))
    return {"tool": "get_failures", "source": store.source, "window_minutes": window, "window": window_label(window),
            "prompt_version": prompt_version or "all", "runs": len(rows),
            "fallback_runs": sum(bool(r.get("fallback_used")) for r in rows),
            "structured_output_failures": sum(int(r.get("structured_output_failures") or 0) for r in rows),
            "error_types": dict(errors.most_common(10))}


def get_escalations(store: TelemetryStore, window_minutes: int | None = None, prompt_version: str | None = None):
    window = clamp_window(window_minutes)
    rows = _workload(store.events(window), prompt_version)
    escalated = sum(r.get("status") == "escalated" for r in rows)
    return {"tool": "get_escalations", "source": store.source, "window_minutes": window, "window": window_label(window),
            "prompt_version": prompt_version or "all", "runs": len(rows), "escalated": escalated,
            "escalation_rate": round(escalated / len(rows), 3) if rows else None}


def compare_prompt_versions(store: TelemetryStore, window_minutes: int | None = None, prompt_version: str | None = None):
    window = clamp_window(window_minutes)
    rows = _workload(store.events(window))
    versions = {}
    for version in ("support-v1", "support-v2"):
        stats = _stats([r for r in rows if r.get("prompt_version") == version])
        versions[version] = {k: stats[k] for k in ("runs", "avg_latency_seconds", "input_tokens", "output_tokens",
                                                    "estimated_cost_usd", "escalated")}
    return {"tool": "compare_prompt_versions", "source": store.source, "window_minutes": window, "window": window_label(window), "versions": versions}


def get_recent_runs(store: TelemetryStore, window_minutes: int | None = None, prompt_version: str | None = None,
                    limit: int | None = None):
    window = clamp_window(window_minutes)
    count = clamp_limit(limit)
    rows = _workload(store.events(window), prompt_version)[:count]
    runs = []
    for r in rows:
        ts = _parse_ts(r.get("timestamp"))
        runs.append({"run": str(r.get("run_id") or "")[:8], "time_utc": ts.strftime("%H:%M") if ts else None,
                     "prompt_version": r.get("prompt_version"), "status": r.get("status"),
                     "latency_seconds": round(float(r.get("latency_seconds") or 0), 3),
                     "input_tokens": int(r.get("input_tokens") or 0), "output_tokens": int(r.get("output_tokens") or 0),
                     "fallback_used": bool(r.get("fallback_used"))})
    return {"tool": "get_recent_runs", "source": store.source, "window_minutes": window, "window": window_label(window), "limit": count, "runs": runs}


TOOLS = {
    "get_run_stats": get_run_stats,
    "get_failures": get_failures,
    "get_escalations": get_escalations,
    "compare_prompt_versions": compare_prompt_versions,
    "get_recent_runs": get_recent_runs,
}


def run_tool(store: TelemetryStore | None, name: str, entities: dict[str, Any] | None = None) -> dict[str, Any]:
    if name not in TOOLS:
        raise ValueError(f"Telemetry tool is not allowlisted: {name}")
    if store is None:
        return {"tool": name, "source": "unavailable", "error": "Telemetry store is not configured"}
    entities = entities or {}
    kwargs = {"window_minutes": entities.get("window_minutes"), "prompt_version": entities.get("prompt_version")}
    if name == "get_recent_runs":
        kwargs["limit"] = entities.get("limit")
    return TOOLS[name](store, **kwargs)


# ------------------------------------------------------------------ rendering

def _num(value: Any, unit: str = "") -> str:
    if value is None:
        return "unavailable"
    return f"{value}{unit}"


def _cost(value: Any) -> str:
    return "unavailable (no provider price configured)" if value is None else f"${value} USD"


def _scope(result: dict[str, Any]) -> str:
    version = result.get("prompt_version", "all")
    suffix = "" if version in (None, "all") else f" for {version}"
    return f"In the last {result['window']}{suffix}"


def render(result: dict[str, Any], intent: str | None = None) -> str:
    """Deterministic answer built only from the tool result (also the fallback for live answers)."""
    tool = result.get("tool")
    if result.get("error"):
        return "Run telemetry is unavailable right now, so I can't report those numbers."
    if tool == "get_run_stats":
        if not result["runs"]:
            return f"{_scope(result)} the support worker handled no customer runs."
        head = f"{_scope(result)} the support worker handled {result['runs']} runs"
        parts = {
            "latency": f"{head}. Average latency was {_num(result['avg_latency_seconds'], ' s')}, "
                       f"p95 {_num(result['p95_latency_seconds'], ' s')}.",
            "token_usage_cost": f"{head}, using {result['input_tokens']} input and {result['output_tokens']} "
                                f"output tokens. Estimated cost: {_cost(result['estimated_cost_usd'])}.",
        }
        return parts.get(intent, f"{head}: {result['completed']} completed and {result['escalated']} escalated. "
                                 f"Average latency {_num(result['avg_latency_seconds'], ' s')}; "
                                 f"tokens {result['input_tokens']} in / {result['output_tokens']} out; "
                                 f"estimated cost {_cost(result['estimated_cost_usd'])}.")
    if tool == "get_failures":
        errors = ", ".join(f"{k} ({v})" for k, v in result["error_types"].items()) or "none"
        return (f"{_scope(result)}, {result['fallback_runs']} of {result['runs']} runs used a fallback reply and there "
                f"were {result['structured_output_failures']} structured-output failures. Model error types: {errors}.")
    if tool == "get_escalations":
        rate = "unavailable" if result["escalation_rate"] is None else result["escalation_rate"]
        return (f"{_scope(result)}, {result['escalated']} of {result['runs']} runs were escalated to a specialist team "
                f"(rate {rate}).")
    if tool == "compare_prompt_versions":
        lines = [f"Prompt versions over the last {result['window']}:"]
        for version, s in result["versions"].items():
            lines.append(f"- {version}: {s['runs']} runs, average latency {_num(s['avg_latency_seconds'], ' s')}, "
                         f"tokens {s['input_tokens']} in / {s['output_tokens']} out, {s['escalated']} escalated, "
                         f"estimated cost {_cost(s['estimated_cost_usd'])}.")
        return "\n".join(lines)
    if tool == "get_recent_runs":
        if not result["runs"]:
            return f"There were no customer runs in the last {result['window']}."
        lines = [f"The {len(result['runs'])} most recent runs (newest first):"]
        for r in result["runs"]:
            lines.append(f"- {r['time_utc']} UTC, run {r['run']}, {r['prompt_version']}, {r['status']}, "
                         f"{r['latency_seconds']} s, {r['input_tokens']}/{r['output_tokens']} tokens"
                         + (", fallback" if r["fallback_used"] else ""))
        return "\n".join(lines)
    return "I couldn't read that telemetry."
