import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest

from agentwatch_support import event_store
from agentwatch_support.session_service import SessionService
from export_training_candidates import run_export


def open_service(tmp):
    return SessionService(tmp / "db", tmp / "runs")


def events(tmp):
    return [json.loads(line) for path in (tmp / "runs").glob("*/*.jsonl") for line in path.read_text().splitlines()]


def test_reopen_isolation_and_context(tmp_path):
    with open_service(tmp_path) as s:
        sid, other = s.create_session(), s.create_session()
        msg = "Do you offer enterprise plans?"
        first = s.send_message(sid, msg)
        assert first["tool_calls"] == 1 and first["model_calls"] == 2
        for i in range(5):
            last = s.send_message(sid, "Who handles that?", version="support-v2")
            assert last["final_response"]["citations"] == ["sales_enterprise"]
        assert len(last["messages"]) == 8 and last["conversation_summary"]
        assert last["verified_facts"]["last_citations"] == ["sales_enterprise"]
        assert s.get_history(other) == []
        risk = s.send_message(other, "Someone else accessed my account.")
        assert risk["status"] == "escalated" and risk["turn_id"] == 1
        assert s.send_message(other, "Where can I find my invoice?")["turn_id"] == 2
    with open_service(tmp_path) as s:
        assert s.get_session(other)["pending_action"] is None
        assert [x["turn_id"] for x in s.get_history(sid)] == list(range(1,7))
        assert s.get_history(other)[0]["final_response"]["citations"] == ["security_unauthorized_access"]
        s.close_session(sid)
        with pytest.raises(ValueError, match="closed"):
            s.send_message(sid, "Next")
    assert len(events(tmp_path)) == 8


def test_concurrent_replay_and_event_recovery(tmp_path, monkeypatch, caplog):
    with open_service(tmp_path) as s:
        sid, rid = s.create_session(), str(uuid4())
        append = event_store.append_event
        def fail(*args):
            raise OSError("unavailable")
        monkeypatch.setattr(event_store, "append_event", fail)
        message = "Do you offer enterprise plans?"
        assert s.send_message(sid, message, run_id=rid)["status"] == "completed"
        assert "Event delivery pending" in caplog.text
        monkeypatch.setattr(event_store, "append_event", append)
        with ThreadPoolExecutor(2) as pool:
            states = list(pool.map(lambda _: s.send_message(sid, message, run_id=rid), range(2)))
        assert [r["turn_id"] for r in states] == [1,1]
        assert len(events(tmp_path)) == len(s.get_history(sid)) == 1


def test_reviewed_export_and_redaction(tmp_path):
    with open_service(tmp_path) as s:
        secrets = ["pii@example.com", "4111 1111 1111 1111", "fixture-password", "fixture-token",
                   "AB123456", "+33 6 12 34 56 78", "682415"]
        text = ("I was charged twice for my subscription.\nemail pii@example.com\ncard 4111 1111 1111 1111\n"
                "password: fixture-password\nAuthorization: Bearer fixture-token\nAccount ID AB123456\n"
                "phone +33 6 12 34 56 78\none-time code 682415")
        sid = s.create_session()
        state = s.send_message(sid, text)
        rid = state["run_id"]
        rejected = s.send_message(sid, "Someone else accessed my account.")
        s.send_message(sid, "I was charged twice for my subscription.", auto_approve=True)
        s.send_message(sid, "Do you offer enterprise plans?")
    rows = events(tmp_path)
    assert len(rows) == 4 and all(secret not in json.dumps(rows) for secret in secrets)
    ds, runs = tmp_path / "ds", tmp_path / "runs"
    assert run_export(ds, runs) == 0  # Instant delivery is not dataset approval.
    # Replay historical reviewed records to preserve export and redaction compatibility.
    rows[0].update(status="approved", approval_status="edited", answer="Billing will review the charge for pii@example.com.")
    rows[1].update(status="rejected", approval_status="rejected")
    next(runs.glob("*/*.jsonl")).write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert run_export(ds, runs) == 1 and not list((ds / "approved").rglob("*.json"))
    kwargs = dict(run_id=rid, reviewer="test-reviewer", version="v1")
    assert run_export(ds, runs, decision="approve", **kwargs) == 1
    record = json.loads(next((ds / "approved").rglob("*.json")).read_text())
    assert record["answer"] == "Billing will review the charge for [EMAIL]."
    assert record["run_id"] == rid and record["policy_version"]
    with pytest.raises(ValueError):
        run_export(ds, runs, decision="approve", **kwargs)
    with pytest.raises(ValueError):
        run_export(ds, runs, decision="approve", **{**kwargs, "run_id": rejected["run_id"]})
    second = tmp_path / "ds2"
    run_export(second, runs)
    run_export(second, runs, decision="reject", **kwargs)
    assert run_export(second, runs) == 0 and not list((second / "approved").rglob("*.json"))


def test_redaction_failure_metadata_only(tmp_path, monkeypatch):
    monkeypatch.setattr(event_store.redaction, "redact", lambda value: 1/0)
    with open_service(tmp_path) as s:
        result = s.send_message(s.create_session(), "Do you offer enterprise plans?")
        assert result["status"] == "completed"
    event, = events(tmp_path)
    assert event["redaction_status"] == "metadata_only"
    assert not {"ticket_id", "answer", "user_message_redacted"}.intersection(event)


def test_cli_across_processes(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "AGENTWATCH_CHECKPOINT_DB": str(tmp_path / "db"), "AGENTWATCH_RUN_DIR": str(tmp_path / "runs")}
    def chat(text, *args):
        return subprocess.run([sys.executable, str(root / "support_chat.py"), *args], input=text, text=True,
                              capture_output=True, env=env, check=True, timeout=30).stdout
    first = chat("Do you offer enterprise plans?\nSomeone else accessed my account.\n/quit\n")
    sid = first.split("Session ", 1)[1].split()[0]
    assert "sales_enterprise" in first and "security_unauthorized_access" in first and "reviewer decision" not in first
    second = chat("/status\n/history\n/new\n/history\n/close\n/quit\n", "--session-id", sid)
    assert "official account recovery" in second and "Do you offer enterprise plans?" in second and "Session closed" in second
    assert len(events(tmp_path)) == 2


def test_cli_opens_an_empty_session_with_its_assistant_message(tmp_path):
    from agentwatch_support.conversation import WELCOME
    with open_service(tmp_path) as service:
        sid, another = service.create_session(), service.create_session()
    env = {**os.environ, "AGENTWATCH_CHECKPOINT_DB": str(tmp_path / "db"), "AGENTWATCH_RUN_DIR": str(tmp_path / "runs")}
    script = Path(__file__).resolve().parents[1] / "support_chat.py"
    chat = subprocess.run([sys.executable, str(script), "--session-id", sid], input=f"/open {another}\n/quit\n",
                          env=env, text=True, capture_output=True, check=True, timeout=30)
    assert chat.stdout.count("Assistant: " + WELCOME) == 2
