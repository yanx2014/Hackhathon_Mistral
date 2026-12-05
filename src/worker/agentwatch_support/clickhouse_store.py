"""Optional operational analytics. Never send message bodies or business identifiers."""
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

LOG = logging.getLogger(__name__)
WORKER = ThreadPoolExecutor(max_workers=1)
COLUMNS = {
    "timestamp": "DateTime64(6, 'UTC')", "session_id": "UUID", "run_id": "UUID", "turn_id": "UInt64",
    "langfuse_trace_id": "Nullable(String)", "model": "String", "prompt_version": "String",
    "policy_id": "Nullable(String)", "category": "Nullable(String)", "routing_destination": "Nullable(String)",
    "approval_status": "Nullable(String)", "input_tokens": "UInt64", "output_tokens": "UInt64",
    "estimated_cost_usd": "Nullable(Float64)", "usage_complete": "Bool", "latency_seconds": "Float64",
    "tool_calls": "UInt32", "structured_output_attempts": "UInt32", "structured_output_failures": "UInt32",
    "last_model_error_type": "Nullable(String)", "fallback_used": "Bool", "status": "String",
    "user_role": "Nullable(String)", "topic": "Nullable(String)", "classified_intent": "Nullable(String)",
}
# Columns added after the first release; existing tables get them via ADD COLUMN IF NOT EXISTS.
ADDED_COLUMNS = ("user_role", "topic", "classified_intent")


def insert_turn(client, event, table="agent_events"):
    """Insert only allowlisted operational data. Tests can supply a connection-local table."""
    values = {**event, "timestamp": datetime.fromisoformat(event["timestamp"])}
    client.insert(table, [[values.get(key) for key in COLUMNS]], column_names=list(COLUMNS))


def _write(event):
    try:
        import clickhouse_connect
        secure = os.getenv("CLICKHOUSE_SECURE", "true").lower() == "true"
        with clickhouse_connect.get_client(
            host=os.environ["CLICKHOUSE_HOST"], port=int(os.getenv("CLICKHOUSE_PORT", "8443" if secure else "8123")),
            username=os.getenv("CLICKHOUSE_USER", "default"), password=os.getenv("CLICKHOUSE_PASSWORD", ""),
            database=os.getenv("CLICKHOUSE_DATABASE", "default"), secure=secure, connect_timeout=3,
            send_receive_timeout=5,
        ) as client:
            definitions = ", ".join(f"{key} {kind}" for key, kind in COLUMNS.items())
            client.command(f"CREATE TABLE IF NOT EXISTS agent_events ({definitions}) "
                           "ENGINE = ReplacingMergeTree ORDER BY (toDate(timestamp), session_id, run_id)")
            for key in ADDED_COLUMNS:
                client.command(f"ALTER TABLE agent_events ADD COLUMN IF NOT EXISTS {key} {COLUMNS[key]}")
            insert_turn(client, event)
    except Exception as exc:
        LOG.warning("ClickHouse event unavailable for %s (%s)", event["run_id"], type(exc).__name__)


def submit(event):
    if os.getenv("CLICKHOUSE_HOST"):
        WORKER.submit(_write, {key: event.get(key) for key in COLUMNS})
