"""Adapter contract and optional write/read integration against a disposable ClickHouse server."""
import json
import os
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from agentwatch_support import clickhouse_store
from agentwatch_support.session_service import SessionService


def test_clickhouse_payload_and_unavailable_fallback(tmp_path, monkeypatch, caplog):
    import clickhouse_connect
    client = Mock()
    monkeypatch.setattr(clickhouse_connect, "get_client", lambda **kw: nullcontext(client))
    monkeypatch.setenv("CLICKHOUSE_HOST", "test")
    # Execute the submitted task synchronously so assertions observe its result.
    monkeypatch.setattr(clickhouse_store.WORKER, "submit", lambda func, event: func(event))
    with SessionService(tmp_path / "db", tmp_path / "runs") as service:
        sid = service.create_session()
        service.send_message(sid, "Do you offer enterprise plans? me@example.com")
        columns = client.insert.call_args.kwargs["column_names"]
        assert "user_message_redacted" not in columns and "ticket_id" not in columns
        assert "me@example.com" not in repr(client.insert.call_args)
        client.command.side_effect = OSError("down")
        assert service.send_message(sid, "Do you offer enterprise plans?")["status"] == "completed"
    assert "ClickHouse event unavailable" in caplog.text
    assert len(next((tmp_path / "runs").glob("*/*.jsonl")).read_text().splitlines()) == 2


@pytest.mark.skipif(not os.getenv("AGENTWATCH_CLICKHOUSE_INTEGRATION"), reason="requires disposable ClickHouse")
def test_real_clickhouse_turn(tmp_path, monkeypatch):
    import clickhouse_connect
    from uuid import UUID, uuid4
    # Exercise the real driver against a connection-local table in the configured account.
    host = os.environ["CLICKHOUSE_HOST"]
    monkeypatch.setenv("CLICKHOUSE_HOST", "")
    with SessionService(tmp_path / "db", tmp_path / "runs") as service:
        sid = service.create_session()
        state = service.send_message(sid, "Do you offer enterprise plans? me@example.com")
    event = json.loads(next((tmp_path / "runs").glob("*/*.jsonl")).read_text())
    assert state["run_id"] == event["run_id"] and "me@example.com" not in str(event)
    tls = os.getenv("CLICKHOUSE_SECURE", "true").lower() == "true"
    with clickhouse_connect.get_client(host=host, port=int(os.environ["CLICKHOUSE_PORT"]), secure=tls,
                                       username=os.getenv("CLICKHOUSE_USER", "default"),
                                       password=os.getenv("CLICKHOUSE_PASSWORD", ""),
                                       database=os.getenv("CLICKHOUSE_DATABASE", "default"),
                                       session_id=str(uuid4())) as client:
        table = "agentwatch_check_" + uuid4().hex
        definitions = ", ".join(f"{key} {kind}" for key, kind in clickhouse_store.COLUMNS.items())
        client.command(f"CREATE TEMPORARY TABLE {table} ({definitions}) ENGINE=Memory")
        try:
            clickhouse_store.insert_turn(client, event, table)
            rows = client.query(f"SELECT run_id,session_id,turn_id,policy_id FROM {table}").result_rows
            assert rows == [(UUID(state["run_id"]), UUID(sid), 1, "sales_enterprise")]
        finally:
            client.command(f"DROP TEMPORARY TABLE IF EXISTS {table}")
