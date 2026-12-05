"""Read-only telemetry tools: exact aggregates over seeded runs, clamping, no text, SELECT-only ClickHouse."""
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from agentwatch_support import telemetry as t
from telemetry_seed import seed


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "db.sqlite"
    seed(path)
    return t.SqliteTelemetry(path)


def test_run_stats_are_exact_and_exclude_operator_turns(store):
    s = t.get_run_stats(store, 60)
    assert (s["runs"], s["completed"], s["escalated"]) == (4, 2, 2)
    assert s["avg_latency_seconds"] == 2.5 and s["p95_latency_seconds"] == 4.0
    assert (s["input_tokens"], s["output_tokens"]) == (1000, 200)
    assert s["estimated_cost_usd"] is None  # unknown price is unavailable, never 0
    v2 = t.get_run_stats(store, 60, "support-v2")
    assert (v2["runs"], v2["input_tokens"], v2["prompt_version"]) == (2, 500, "support-v2")
    assert t.get_run_stats(store, 1440)["runs"] == 4  # the 2-day-old run stays outside 24h


def test_cost_is_summed_only_when_every_run_has_one(tmp_path):
    path = tmp_path / "db.sqlite"
    seed(path, [dict(minutes_ago=1, estimated_cost_usd=0.002), dict(minutes_ago=2, estimated_cost_usd=0.003)])
    assert t.get_run_stats(t.SqliteTelemetry(path), 60)["estimated_cost_usd"] == 0.005
    seed(path, [dict(minutes_ago=3, estimated_cost_usd=None)])
    assert t.get_run_stats(t.SqliteTelemetry(path), 60)["estimated_cost_usd"] is None


def test_failures_escalations_and_versions(store):
    f = t.get_failures(store, 60)
    assert (f["fallback_runs"], f["structured_output_failures"], f["error_types"]) == (1, 2, {"HTTP429": 1})
    e = t.get_escalations(store, 60)
    assert (e["escalated"], e["runs"], e["escalation_rate"]) == (2, 4, 0.5)
    c = t.compare_prompt_versions(store, 60)["versions"]
    assert (c["support-v1"]["runs"], c["support-v2"]["runs"]) == (2, 2)
    assert c["support-v2"]["input_tokens"] == 500


def test_recent_runs_are_metadata_only_and_limited(store):
    r = t.get_recent_runs(store, 60, limit=2)
    assert len(r["runs"]) == 2 and r["runs"][0]["latency_seconds"] == 1.0  # newest customer run first
    assert all(len(run["run"]) == 8 for run in r["runs"])
    assert "SECRET" not in repr(r) and "session" not in repr(r)
    assert t.get_recent_runs(store, 60, limit=500)["limit"] == t.MAX_LIMIT


@pytest.mark.parametrize(("asked", "used"), [(None, 1440), (1, 5), (10**6, 1440), (90, 90)])
def test_window_is_clamped(store, asked, used):
    assert t.get_run_stats(store, asked)["window_minutes"] == used


def test_missing_database_and_store(tmp_path):
    assert t.get_run_stats(t.SqliteTelemetry(tmp_path / "missing.sqlite"), 60)["runs"] == 0
    assert not (tmp_path / "missing.sqlite").exists()  # read-only: never created
    assert t.run_tool(None, "get_run_stats")["error"]
    with pytest.raises(ValueError):
        t.run_tool(None, "drop_everything")


def test_sqlite_store_cannot_write(store):
    import sqlite3
    uri = store.path.resolve().as_uri() + "?mode=ro"
    with pytest.raises(sqlite3.OperationalError):
        sqlite3.connect(uri, uri=True).execute("DELETE FROM turns")


def test_clickhouse_store_runs_one_parameterised_select():
    client = Mock()
    client.query.return_value.named_results.return_value = [
        {"timestamp": "2026-01-01T00:00:00+00:00", "run_id": "abc", "status": "completed", "latency_seconds": 1.5,
         "input_tokens": 10, "output_tokens": 2, "topic": None, "prompt_version": "support-v1"}]
    store = t.ClickHouseTelemetry(lambda: nullcontext(client))
    stats = t.get_run_stats(store, 30)
    sql = client.query.call_args.args[0]
    assert sql.lstrip().upper().startswith("SELECT") and "{window:UInt32}" in sql
    assert not any(word in sql.upper() for word in ("INSERT", "ALTER", "DROP", "DELETE", "TRUNCATE", "CREATE"))
    assert client.query.call_args.kwargs["parameters"] == {"window": 30, "scan": t.SCAN_LIMIT}
    assert not client.command.called and not client.insert.called
    assert stats["runs"] == 1 and stats["source"] == "clickhouse"


def test_rendered_answers_only_use_result_numbers(store):
    from agentwatch_support.guardrails import validate_ops_answer
    for name in t.TOOLS:
        result = t.run_tool(store, name, {"window_minutes": 60, "limit": 3})
        for intent in (None, "latency", "token_usage_cost"):
            answer = t.render(result, intent)
            assert not validate_ops_answer(answer, [name], result), answer
