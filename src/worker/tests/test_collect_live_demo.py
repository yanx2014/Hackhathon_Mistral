"""Resuming a paid cohort verifies the saved turn before issuing another request."""
import json
import sqlite3
import sys
from unittest.mock import Mock

import collect_live_demo as collector
from src.supervisor.controls import Controls
from src.worker.agentwatch_support.session_service import SessionService
from src.worker.agentwatch_support.skills import CustomerSupportSkill


def test_resume_checks_paid_ticket_and_finishes_evidence(tmp_path, monkeypatch):
    run = tmp_path / "cohort"
    run.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(collector.os, "umask", lambda _: 0o077)
    monkeypatch.setattr(collector.logging, "disable", lambda _: None)
    monkeypatch.setattr(collector, "load_dotenv", lambda *args: None)
    live = tmp_path / "live.sqlite"
    monkeypatch.setenv("AGENTWATCH_STATE_DB", str(live))
    Controls(live).init_worker("support-agent")
    monkeypatch.setattr(sys, "argv", ["collect_live_demo", "--resume", str(run)])
    monkeypatch.setattr("langfuse.get_client", Mock())
    monkeypatch.setattr(collector, "ch_client", Mock())
    monkeypatch.setattr(collector, "readiness", lambda ch: {"status": "ready"})
    monkeypatch.setattr(collector.time, "sleep", lambda _: None)
    monkeypatch.setattr(SessionService, "send_message", Mock(side_effect=AssertionError("duplicate paid call")))

    skill = CustomerSupportSkill.load()
    policies = [skill.by_id(pid) for pid in collector.COHORT_POLICY_IDS]
    rows = [{"version": v, "case": p.id, "correct": True, "cost_usd": 0.001,
             "trace_id": str(i), "start_epoch": 0.0}
            for v in ("V1", "V2") for i, p in enumerate(policies)]
    (run / "results.json").write_text(json.dumps(rows[:-1]))
    p = policies[-1]
    trace = "f" * 32
    state = {"ticket_id": f"demo-V2-{p.id}", "started_at": "2026-12-05T13:00:00+00:00",
             "prompt_version": "support-v2", "trace_id": trace, "structured_output_attempts": 2,
             "fallback_used": False, "final_response": {**p.model_dump(), "citations": [p.id],
                                                        "status": "completed", "approved": None}}
    (run / f"V2-{p.id}.json").write_text(json.dumps({"status": "attempt_started"}))
    with sqlite3.connect(run / "sessions.sqlite") as db:
        db.execute("CREATE TABLE turns(body TEXT)")
        db.execute("INSERT INTO turns VALUES (?)", (json.dumps(state),))
    check = Mock(return_value={"status": "worker_cost_verified",
                               "observations": [{"cost_usd": 0.001}, {"cost_usd": 0.001}]})
    monkeypatch.setattr(collector, "verify_ticket", check)
    collector.main()
    receipt = check.call_args.args[2]
    assert (receipt["trace_id"], receipt["provider_attempts"]) == (trace, 2)
    result = json.loads((run / "results.json").read_text())
    assert len(result) == 20 and result[-1]["correct"] and result[-1]["cost_usd"] == 0.002
    evidence = json.loads((run / "evidence.json").read_text())
    assert evidence["versions"]["V2"]["sample_size"] == 10
    assert evidence["versions"]["V1"]["accuracy"] == evidence["versions"]["V2"]["accuracy"] == 1
