"""Check Mistral, persisted follow-up context, Langfuse and ClickHouse with synthetic data.

Runs in a temporary local directory. The ClickHouse table is connection-local and
the operational publisher is disabled throughout this smoke test.
"""
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import clickhouse_connect
from langfuse import get_client

from agentwatch_support.clickhouse_store import COLUMNS, insert_turn
from agentwatch_support.session_service import SessionService


def main():
    host = os.environ.get("CLICKHOUSE_HOST")
    if not host:
        raise SystemExit("Set CLICKHOUSE_HOST in .env to run the cross-store check")
    os.environ["CLICKHOUSE_HOST"] = ""
    tls = os.getenv("CLICKHOUSE_SECURE", "true").lower() == "true"
    with TemporaryDirectory() as directory:
        root = Path(directory)
        with SessionService(root / "state.sqlite", root / "runs") as service:
            sid = service.create_session()
            assert [m["role"] for m in service.get_messages(sid)] == ["assistant"]
            first = service.send_message(sid, "Do you offer enterprise plans?", mode="live")
            assert first["final_response"].get("citations") == ["sales_enterprise"], "Initial policy mismatch"
        with SessionService(root / "state.sqlite", root / "runs") as service:
            state = service.send_message(sid, "Which team handles that request we just discussed?", mode="live")
            assert state["final_response"].get("citations") == ["sales_enterprise"], "Follow-up lost the policy context"
            assert state["status"] == "completed" and len(service.get_history(sid)) == 2
            checkpoint = service.graph.get_state(service._config(sid)).values
            risk = service.send_message(sid, "Someone else accessed my account.", mode="live")
            assert risk["status"] == "escalated" and risk["final_response"]["citations"] == ["security_unauthorized_access"]
            assert risk["pending_action"] is None and risk["final_response"]["approved"] is None
            outside = service.send_message(sid, "What is the capital of Italy?", mode="live")
            assert outside["final_response"]["intent"] == "out_of_scope"
            assert len(service.get_messages(sid)) == 9
        rows = [json.loads(line) for path in (root / "runs").glob("*/*.jsonl") for line in path.read_text().splitlines()]
        row, = [r for r in rows if r["run_id"] == checkpoint["run_id"]]
        assert row["langfuse_trace_id"] == checkpoint["trace_id"] and row["turn_id"] == 2
        lf = get_client()
        for _ in range(10):
            observations = lf.api.observations.get_many(trace_id=row["langfuse_trace_id"], fields="core,basic").data
            if {"AGENT", "GENERATION"} <= {r.type for r in observations}:
                break
            time.sleep(2)
        else:
            raise RuntimeError("Langfuse observations unavailable")
        table = "agentwatch_check_" + uuid4().hex
        with clickhouse_connect.get_client(
            host=host, port=int(os.getenv("CLICKHOUSE_PORT", "8443" if tls else "8123")),
            secure=tls, database=os.getenv("CLICKHOUSE_DATABASE", "default"),
            username=os.getenv("CLICKHOUSE_USER", "default"), password=os.getenv("CLICKHOUSE_PASSWORD", ""),
            session_id=str(uuid4()),
        ) as db:
            definitions = ", ".join(f"{key} {kind}" for key, kind in COLUMNS.items())
            db.command(f"CREATE TEMPORARY TABLE {table} ({definitions}) ENGINE=Memory")
            try:
                insert_turn(db, row, table)
                stored, = db.query(f"SELECT toString(run_id),langfuse_trace_id,turn_id,policy_id FROM {table}").result_rows
                assert stored == (row["run_id"], row["langfuse_trace_id"], 2, "sales_enterprise")
            finally:
                db.command(f"DROP TEMPORARY TABLE IF EXISTS {table}")
        print(json.dumps({"session_id": sid, "run_id": row["run_id"], "turn_id": 2, "policy_id": row["policy_id"],
                          "trace": lf.get_trace_url(trace_id=row["langfuse_trace_id"]),
                          "verified": ["reopened SQLite checkpoint", "JSONL", "Langfuse", "temporary ClickHouse table"]}, indent=2))


if __name__ == "__main__":
    main()
