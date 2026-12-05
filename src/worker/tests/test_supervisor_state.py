"""Offline cross-component checks: real worker graph + B control SQLite schema."""
from contextlib import closing
import sqlite3
from uuid import uuid4

import pytest

from agentwatch_support.session_service import SessionService
from agentwatch_support.supervisor_state import WorkerControlUnavailable, WorkerPaused
from src.supervisor.controls import Controls


def update_control(path, prompt, paused):
    # Emulate B's committed state transition; worker itself never writes this DB.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "UPDATE worker SET prompt=?, paused=?, revision=revision+1 WHERE agent_id='support-agent'",
            (prompt, paused),
        )


def test_turn_snapshots_prompt_and_next_turn_honors_rollback(tmp_path, monkeypatch):
    state = tmp_path / "shared state.db"
    b = Controls(state)
    b.init_worker("support-agent", "V2")
    monkeypatch.setenv("AGENTWATCH_STATE_DB", str(state))
    with SessionService(tmp_path / "session.db", tmp_path / "runs") as s:
        sid = s.create_session()
        invoke = s._invoke

        def switch_after_start(sid, run_id, mode, initial):
            assert initial["prompt_version"] == "support-v2"
            update_control(state, "V1", 0)
            monkeypatch.setattr(s, "_invoke", invoke)
            return invoke(sid, run_id, mode, initial)

        monkeypatch.setattr(s, "_invoke", switch_after_start)
        result = s.send_message(sid, "Where can I find my invoice?", version="support-v1")
        assert result["prompt_version"] == "support-v2"
        result = s.send_message(sid, "Where can I find my invoice?", version="support-v2")
        assert result["prompt_version"] == "support-v1"
        assert b.get_worker("support-agent")["revision"] == 1


def test_paused_blocks_new_turn_before_reservation_and_completed_replay_is_safe(tmp_path, monkeypatch):
    state = tmp_path / "shared.db"
    b = Controls(state)
    b.init_worker("support-agent")
    monkeypatch.setenv("AGENTWATCH_STATE_DB", str(state))
    with SessionService(tmp_path / "session.db", tmp_path / "runs") as s:
        sid, rid = s.create_session(), str(uuid4())
        msg = "Where can I find my invoice?"
        first = s.send_message(sid, msg, run_id=rid)
        update_control(state, "V2", 1)
        blocked_id = str(uuid4())

        def forbidden(*args, **kwargs):
            raise AssertionError("an invocation was made while paused")

        monkeypatch.setattr(s, "_invoke", forbidden)
        with pytest.raises(WorkerPaused, match="paused"):
            s.send_message(sid, msg, run_id=blocked_id)
        with s._db() as db:
            assert db.execute("SELECT 1 FROM run_requests WHERE run_id=?", (blocked_id,)).fetchone() is None
        assert s.send_message(sid, msg, run_id=rid)["run_id"] == first["run_id"]
        assert len(s.get_history(sid)) == 1


def test_missing_shared_database_fails_closed_but_standalone_keeps_prompt(tmp_path, monkeypatch):
    state = tmp_path / "missing.db"
    monkeypatch.setenv("AGENTWATCH_STATE_DB", str(state))
    with SessionService(tmp_path / "session.db", tmp_path / "runs") as s:
        sid = s.create_session()
        with pytest.raises(WorkerControlUnavailable, match="unavailable"):
            s.send_message(sid, "Where can I find my invoice?")
        assert not state.exists()
        monkeypatch.delenv("AGENTWATCH_STATE_DB")
        assert s.send_message(sid, "Where can I find my invoice?", version="support-v1")["prompt_version"] == "support-v1"


def test_dashboard_approval_changes_next_worker_ticket(tmp_path, monkeypatch):
    from src.dashboard import backend, sample_data

    shared = tmp_path / "demo.sqlite"
    monkeypatch.setenv("AGENTWATCH_STATE_DB", str(shared))
    monkeypatch.setattr(backend, "clickhouse", lambda: None)
    monkeypatch.setattr(backend, "_state_db", lambda: str(shared))
    monkeypatch.setattr(sample_data, "_scenario", "demo")
    rec = backend.request_recommendation(
        backend.get_worker_metrics().value.cost_usd, backend.get_latest_forecast().value,
        0.10, backend.get_prompt_evals().value,
    )
    assert rec.action.value == "ROLLBACK_PROMPT"
    with SessionService(tmp_path / "session.db", tmp_path / "runs") as worker:
        sid = worker.create_session()
        question = "Where can I find my invoice?"
        assert worker.send_message(sid, question)["prompt_version"] == "support-v2"
        assert backend.decide(rec.recommendation_id, True, "test-operator") == "EXECUTED"
        assert worker.send_message(sid, question)["prompt_version"] == "support-v1"
