from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import HumanMessage

from agentwatch_support import model as model_module
from agentwatch_support.model import SupportModel
from agentwatch_support.runner import public_response
from agentwatch_support.schemas import AgentStep
from agentwatch_support.session_service import SessionService
from agentwatch_support.skills import CustomerSupportSkill


def test_immediate_reply_and_run_id_ownership(tmp_path):
    with SessionService(tmp_path / "db", tmp_path / "runs") as service:
        first, second = service.create_session(), service.create_session()
        rid = str(uuid4())
        message = "Someone else accessed my account."
        reply = public_response(service.send_message(first, message, run_id=rid))
        assert reply["final_response"]["requires_human"] and "draft" not in reply
        assert reply["status"] == "escalated" and reply["approval_status"] is None
        with pytest.raises(ValueError, match="different request"):
            service.send_message(second, message, run_id=rid)


def test_retry_interrupted_execution_without_duplicate_turn(tmp_path, monkeypatch):
    original = SupportModel.decide
    def unavailable(self, state):
        raise RuntimeError("Unavailable")
    with SessionService(tmp_path / "db", tmp_path / "runs") as service:
        sid = service.create_session()
        monkeypatch.setattr(SupportModel, "decide", unavailable)
        with pytest.raises(RuntimeError):
            service.send_message(sid, "Do you offer enterprise plans?")
    monkeypatch.setattr(SupportModel, "decide", original)
    with SessionService(tmp_path / "db", tmp_path / "runs") as service:
        state = service.retry(sid)
        assert state["turn_id"] == 1 and len(service.get_history(sid)) == 1
        assert state["final_response"]["citations"] == ["sales_enterprise"]


def test_outbound_prompt_budget_and_version(monkeypatch):
    from dataclasses import replace
    import json
    settings = replace(model_module.SETTINGS, context_chars=5200)
    monkeypatch.setattr(model_module, "SETTINGS", settings)
    monkeypatch.setenv("MISTRAL_API_KEY", "fake")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    calls = []
    step = AgentStep(action="lookup_policy", policy_id="sales_enterprise", reason="Find exact evidence")
    def complete(**kw):
        calls.append(kw["messages"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=step.model_dump_json()))],
                               usage=SimpleNamespace(prompt_tokens=5, completion_tokens=7))
    monkeypatch.setattr("mistralai.client.Mistral", lambda **kw: SimpleNamespace(chat=SimpleNamespace(complete=complete)))
    model = SupportModel(CustomerSupportSkill.load())
    state = dict(ticket_id="demo", ticket_text="Which team handles it?", mode="live",
                 verified_facts={"last_citations": ["sales_enterprise"]}, conversation_summary="Earlier facts.",
                 messages=[HumanMessage(content=("Earlier turn " * 85)) for _ in range(8)] + [HumanMessage(content="Which team handles it?")])
    for version in ("support-v1", "support-v2"):
        model.decide({**state, "prompt_version": version})
    for messages in calls:
        assert sum(len(m["content"]) for m in messages) <= settings.context_chars
        context = json.loads(messages[1]["content"])
        assert context["ticket"] == state["ticket_text"] and context["verified_facts"] == state["verified_facts"]
        assert len(context["recent_messages"]) < 8
    assert len(calls[1][0]["content"]) > len(calls[0][0]["content"])
