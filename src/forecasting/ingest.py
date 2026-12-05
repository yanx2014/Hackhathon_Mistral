"""Read-only Langfuse ingestion and minute-gridded worker cost in ClickHouse."""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

UTC = timezone.utc
RAW_TABLE = "agentwatch_observations"
FIELDS = "core,basic,usage,metadata,model,prompt"
COLUMNS = [
    "observation_id", "trace_id", "timestamp_utc", "agent_role", "model",
    "prompt_version", "input_tokens", "output_tokens", "cost_usd", "duration_ms",
    "success", "observation_type", "billable_candidate", "ingested_at",
]


def _utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("timezone-aware timestamp required")
    return value.astimezone(UTC)


def _clickhouse_utc(value: datetime) -> datetime:
    # Drivers may return naive datetimes for timezone=UTC columns.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else _utc(value)


def _identifier(name: str) -> str:
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name):
        raise ValueError("invalid ClickHouse identifier")
    return name


def _table(database: str | None) -> str:
    return f"{_identifier(database)}.{RAW_TABLE}" if database else RAW_TABLE


def _field(obj: Any, *names: str) -> Any:
    for name in names:
        value = obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)
        if value is not None:
            return value
    return None


def _number(value: Any) -> float | None:
    try:
        x = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) and x >= 0 else None


def _token(value: Any) -> int | None:
    value = _number(value)
    return int(value) if value is not None and value.is_integer() and value < 2**64 else None


def _metadata(value: Any) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _role(observation: Any, metadata: Mapping, trace_roles: Mapping[str, str]) -> str:
    trace_id = str(_field(observation, "trace_id", "traceId") or "")
    role = (
        _field(metadata, "agent_role", "agentRole")
        or _field(_metadata(metadata.get("attributes")), "agent_role", "agentRole")
        or trace_roles.get(trace_id)
    )
    role = str(role or "").strip().lower()
    return role if role in {"worker", "supervisor"} else "unknown"


def _snapshot(observation: Any, trace_roles: Mapping[str, str], now: datetime) -> tuple:
    obs_id = _field(observation, "id", "observation_id")
    trace_id = _field(observation, "trace_id", "traceId")
    start = _field(observation, "start_time", "startTime", "timestamp_utc")
    if not obs_id or not trace_id or start is None:
        raise ValueError("Langfuse observation missing id, trace id, or start time")
    timestamp = _utc(start)
    end = _field(observation, "end_time", "endTime")
    metadata = _metadata(_field(observation, "metadata"))
    role = _role(observation, metadata, trace_roles)
    obs_type = str(_field(observation, "type", "observation_type") or "").upper()
    usage = _metadata(_field(observation, "usage_details", "usageDetails", "usage"))
    input_tokens = _token(_field(usage, "input", "input_tokens", "inputTokens"))
    if input_tokens is not None and "input_cached" in usage:
        cached = _token(usage["input_cached"])
        input_tokens = input_tokens + cached if cached is not None and input_tokens + cached < 2**64 else None
    cost = _number(_field(observation, "total_cost", "totalCost"))
    cost_source = _field(metadata, "cost_source") or _field(
        _metadata(metadata.get("attributes")), "cost_source"
    )
    # A missing tariff/usage can surface as a derived zero. Never count that
    # as a measured idle minute; a provider-declared zero is still valid.
    if role == "worker" and (cost_source == "unavailable" or
                             (cost_source == "langfuse_pricing_if_matched" and cost == 0)):
        cost = None
    latency = _number(_field(observation, "latency"))
    duration = (
        _number((_utc(end) - timestamp).total_seconds() * 1000)
        if end is not None else (latency * 1000 if latency is not None else None)
    )
    status = str(_field(observation, "level") or "").upper()
    success = 0 if status == "ERROR" else (1 if end is not None else None)
    # A SPAN/TRACE can aggregate child costs. Count provider generations, not wrappers.
    billable = obs_type in {"GENERATION", "LLM"} and metadata.get("billable") is not False
    return (
        str(obs_id), str(trace_id), timestamp, role,
        str(_field(observation, "model", "provided_model_name", "providedModelName") or ""),
        str(_field(metadata, "prompt_version", "promptVersion")
            or _field(_metadata(metadata.get("attributes")), "prompt_version", "promptVersion")
            or _field(observation, "prompt_version", "promptVersion") or ""),
        input_tokens,
        _token(_field(usage, "output", "output_tokens", "outputTokens")),
        cost, duration, success, obs_type, int(billable), now,
    )


def ensure_observations_table(clickhouse, *, database: str | None = None) -> None:
    clickhouse.command(f"""
        CREATE TABLE IF NOT EXISTS {_table(database)} (
            observation_id String,
            trace_id String,
            timestamp_utc DateTime64(6, 'UTC'),
            agent_role LowCardinality(String),
            model String,
            prompt_version String,
            input_tokens Nullable(UInt64),
            output_tokens Nullable(UInt64),
            cost_usd Nullable(Float64),
            duration_ms Nullable(Float64),
            success Nullable(UInt8),
            observation_type LowCardinality(String),
            billable_candidate UInt8,
            ingested_at DateTime64(6, 'UTC'),
            snapshot_hash UInt64 MATERIALIZED cityHash64(
                trace_id, timestamp_utc, agent_role, model, prompt_version,
                ifNull(toString(input_tokens), 'NULL'), ifNull(toString(output_tokens), 'NULL'), ifNull(toString(cost_usd), 'NULL'),
                ifNull(toString(duration_ms), 'NULL'), ifNull(toString(success), 'NULL'), observation_type, billable_candidate
            )
        ) ENGINE = MergeTree
        ORDER BY (timestamp_utc, observation_id, ingested_at)
    """)


def sync_observations(
    langfuse, clickhouse, *, from_utc: datetime | str, to_utc: datetime | str,
    database: str | None = None, trace_roles: Mapping[str, str] | None = None,
    trace_id: str | None = None, page_size: int = 1000, max_pages: int = 1000,
) -> dict[str, int]:
    """Ingest Langfuse API v2 observations in [from,to); no prompts/IO are stored.

    Updates append snapshots only on change. Reads independently deduplicate by
    observation ID even if two processes overlap, and keep historical versions.
    Use an overlapping fetch window because costs can arrive after start_time.
    """
    start, stop = _utc(from_utc), _utc(to_utc)
    if start >= stop or not (1 <= page_size <= 1000) or max_pages < 1:
        raise ValueError("invalid observation window or page limit")
    ensure_observations_table(clickhouse, database=database)
    rows: dict[str, tuple] = {}
    seen_cursors: set[str] = set()
    cursor = None
    for _ in range(max_pages):
        kw = dict(from_start_time=start, to_start_time=stop, fields=FIELDS, limit=page_size)
        if trace_id is not None:
            kw["trace_id"] = trace_id
        if cursor:
            kw["cursor"] = cursor
        page = langfuse.api.observations.get_many(**kw)
        data = _field(page, "data")
        if data is None:
            raise ValueError("Langfuse response missing observations data")
        for observation in data:
            row = _snapshot(observation, trace_roles or {}, datetime.now(UTC))
            if start <= row[2] < stop and (trace_id is None or row[1] == trace_id):
                rows[row[0]] = row
        cursor = _field(_field(page, "meta"), "cursor")
        if not cursor:
            break
        if cursor in seen_cursors:
            raise ValueError("Langfuse pagination cursor repeated")
        seen_cursors.add(cursor)
    else:
        raise ValueError("Langfuse pagination safety limit reached")

    if not rows:
        return {"observations": 0, "inserted": 0, "unchanged": 0}
    inserted = 0
    values = list(rows.values())
    for offset in range(0, len(values), 500):
        batch = values[offset:offset + 500]
        fields = ", ".join(COLUMNS[1:-1])
        latest = clickhouse.query(
            f"""SELECT observation_id, argMax(tuple({fields}), tuple(ingested_at, snapshot_hash))
                FROM {_table(database)}
                WHERE observation_id IN {{ids:Array(String)}}
                GROUP BY observation_id""",
            parameters={"ids": [row[0] for row in batch]},
        ).result_rows
        latest_by_id = {obs_id: contents for obs_id, contents in latest}
        changed = []
        for row in batch:
            contents = latest_by_id.get(row[0])
            if contents is not None:
                contents = (contents[0], _clickhouse_utc(contents[1]), *contents[2:])
            if row[1:-1] != contents:
                changed.append(row)
        if changed:
            available_at = datetime.now(UTC)
            changed = [(*row[:-1], available_at) for row in changed]
            clickhouse.insert(_table(database), changed, column_names=COLUMNS)
            inserted += len(changed)
    return {"observations": len(rows), "inserted": inserted, "unchanged": len(rows) - inserted}


def get_minute_series(
    clickhouse, *, cutoff_utc: datetime | str, lookback_minutes: int,
    database: str | None = None, complete_through_utc: datetime | str | None = None,
    as_of_utc: datetime | str | None = None,
) -> list[tuple[datetime, float | None]]:
    """Return all minute starts before cutoff, in UTC, including unknown/null.

    A zero-filled gap requires explicit external certification of capture for
    the requested interval up to complete_through_utc (not inferred from API
    response or a clock). as_of_utc is when snapshots could be known; it defaults
    to cutoff_utc. Backfilled history is not available at prior cutoffs.
    """
    if type(lookback_minutes) is not int or not 1 <= lookback_minutes <= 10080:
        raise ValueError("lookback_minutes must be in [1,10080]")
    cutoff = _utc(cutoff_utc)
    knowledge = cutoff if as_of_utc is None else _utc(as_of_utc)
    cutoff = cutoff.replace(second=0, microsecond=0)
    start = cutoff - timedelta(minutes=lookback_minutes)
    certified = min(_utc(complete_through_utc), knowledge) if complete_through_utc else None
    result = clickhouse.query(
        f"""
        WITH latest AS (
            SELECT observation_id,
                   argMax(tuple(timestamp_utc, agent_role, cost_usd, billable_candidate),
                          tuple(ingested_at, snapshot_hash)) AS snap
            FROM {_table(database)}
            WHERE timestamp_utc >= {{start:DateTime64(6, 'UTC')}}
              AND timestamp_utc < {{cutoff:DateTime64(6, 'UTC')}}
              AND ingested_at <= {{knowledge:DateTime64(6, 'UTC')}}
            GROUP BY observation_id
        )
        SELECT toStartOfMinute(snap.1) AS minute,
               countIf(snap.4 = 1 AND snap.2 = 'worker') AS worker_count,
               countIf(snap.4 = 1 AND (snap.2 = 'unknown'
                    OR (snap.2 = 'worker' AND isNull(snap.3)))) AS unknown_count,
               sumIf(ifNull(snap.3, 0), snap.4 = 1 AND snap.2 = 'worker') AS worker_cost
        FROM latest GROUP BY minute ORDER BY minute
        """,
        parameters={"start_64": start, "cutoff_64": cutoff, "knowledge_64": knowledge},
    ).result_rows
    by_minute = {_clickhouse_utc(t): (int(workers), int(unknown), float(cost))
                 for t, workers, unknown, cost in result}
    series = []
    for i in range(lookback_minutes):
        t = start + timedelta(minutes=i)
        workers, unknown, cost = by_minute.get(t, (0, 0, 0.0))
        complete = certified is not None and t + timedelta(minutes=1) <= certified
        value = None
        if not unknown and (complete or (workers and cost > 0)):
            value = cost
        series.append((t, value))
    return series
