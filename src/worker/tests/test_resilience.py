import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agentwatch_support.model import SupportModel
from agentwatch_support.schemas import AgentStep
from agentwatch_support.session_service import SessionService
from agentwatch_support.skills import CustomerSupportSkill
from evaluate_agent import evaluate


class HTTPFailure(Exception):
    def __init__(self, status):
        self.status_code = status


@pytest.mark.parametrize("failures,attempts,fallback", [
    ([json.JSONDecodeError("broken", "", 0)], 2, False),
    ([json.JSONDecodeError("broken", "", 0)] * 3, 3, True),
    ([HTTPFailure(429)], 2, False), ([HTTPFailure(503)], 2, False),
    ([HTTPFailure(401)], 1, True), ([HTTPFailure(403)], 1, True), ([HTTPFailure(404)], 1, True),
])
def test_sdk_retry_contract(monkeypatch, failures, attempts, fallback):
    calls = []
    step = AgentStep(action="lookup_policy", policy_id="sales_enterprise", reason="Find exact evidence")
    def complete(**kw):
        calls.append(kw)
        if len(calls) <= len(failures):
            raise failures[len(calls)-1]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=step.model_dump_json()))],
                               usage=SimpleNamespace(prompt_tokens=5, completion_tokens=7))
    monkeypatch.setenv("MISTRAL_API_KEY", "fake")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.setattr("mistralai.client.Mistral", lambda **kw: SimpleNamespace(chat=SimpleNamespace(complete=complete)))
    agent = SupportModel(CustomerSupportSkill.load())
    result, metrics = agent.decide(dict(ticket_id="demo", ticket_text="enterprise plans?", mode="live", delay_seconds=0))
    assert len(calls) == metrics.structured_output_attempts == attempts
    assert metrics.fallback_used == fallback and metrics.structured_output_failures == len(failures)
    assert result.requires_human == fallback
    assert [c["max_tokens"] for c in calls] == [1024] + [2048] * (attempts-1)
    assert all(c["retries"].strategy == "none" and not c["retries"].retry_connection_errors for c in calls)
    if fallback:
        assert result.action == "escalate"
    else:
        assert result == step and metrics.total_tokens == 12


def test_evaluate_isolation_atomic_resume_and_compatibility(tmp_path, monkeypatch):
    skill = CustomerSupportSkill.load()
    path = tmp_path / "report.json"
    with SessionService(tmp_path / "state.sqlite", tmp_path / "runs") as service:
        original = service.send_message
        calls = []
        def flaky(*args, **kwargs):
            calls.append(kwargs["ticket_id"])
            if len(calls) == 1:
                raise RuntimeError("Authorization: Bearer SECRET")
            if len(calls) == 4:
                raise KeyboardInterrupt
            return original(*args, **kwargs)
        monkeypatch.setattr(service, "send_message", flaky)
        with pytest.raises(KeyboardInterrupt):
            evaluate(service, skill, path)
        partial = json.loads(path.read_text())
        assert len(partial["rows"]) == 3 and partial["rows"][0]["status"] == "failed"
        assert "SECRET" not in path.read_text()
        report = evaluate(service, skill, path, resume=True)
        assert len({r["case_id"] for r in report["rows"]}) == 14 and report["correct"] == 13
        assert report["rows"][:3] == partial["rows"]
        with pytest.raises(ValueError, match="incompatible"):
            evaluate(service, skill, path, resume=True, mode="live")


def test_post_lookup_schema_requires_customer_answer_and_policy_fields():
    from pydantic import ValidationError
    from agentwatch_support.schemas import GroundedStep
    with pytest.raises(ValidationError):
        GroundedStep(action="finish", reason="Answer", policy_id="technical_login", citations=["technical_login"])


def test_fallback_returns_safe_terminal_reply(tmp_path, monkeypatch):
    from agentwatch_support.schemas import ModelMetrics
    monkeypatch.setattr(SupportModel, "decide", lambda self, state: (
        AgentStep(action="escalate", reason="Unavailable", requires_human=True),
        ModelMetrics(structured_output_attempts=3, structured_output_failures=3, fallback_used=True)))
    with SessionService(tmp_path / "db", tmp_path / "runs") as service:
        sid = service.create_session()
        state = service.send_message(sid, "Enterprise plans?", auto_approve=True)
        assert state["status"] == "escalated" and state["approval_status"] is None
        assert "__interrupt__" not in state and not state["final_response"]["citations"]
        assert len(service.get_history(sid)) == 1
