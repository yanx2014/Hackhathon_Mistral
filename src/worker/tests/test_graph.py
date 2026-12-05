from __future__ import annotations

from agentwatch_support.graph import build_graph


def invoke(ticket_id: str, ticket: str, auto_approve: bool = True):
    graph = build_graph()
    return graph.invoke(
        {
            "ticket_id": ticket_id,
            "ticket_text": ticket,
            "mode": "mock",
            "auto_approve": auto_approve,
        },
        config={"configurable": {"thread_id": ticket_id}},
    )


def test_low_risk_ticket_finishes_without_approval() -> None:
    state = invoke("TEST-SALES", "Do you offer enterprise plans?")
    result = state["final_response"]
    assert result["citations"] == ["sales_enterprise"]
    assert result["status"] == "completed"
    assert result["approved"] is None
    assert state["model_calls"] == 2
    assert state["tool_calls"] == 1


def test_high_risk_ticket_returns_specialist_guidance_immediately() -> None:
    state = invoke("TEST-BILLING", "I was charged twice for my subscription.")
    result = state["final_response"]
    assert result["citations"] == ["billing_double_charge"]
    assert result["requires_human"] is True
    assert result["approved"] is None
    assert result["status"] == "escalated"
    assert state["pending_action"] is None and state["approval_status"] is None


def test_high_risk_ticket_finishes_without_auto_approval() -> None:
    state = invoke("TEST-INTERRUPT", "Someone else accessed my account.", auto_approve=False)
    assert "__interrupt__" not in state
    assert "recovery" in state["final_response"]["answer"]



def test_unperformed_dispatch_is_replaced_with_json_guidance(monkeypatch):
    from agentwatch_support.model import SupportModel
    original = SupportModel.decide
    def false_dispatch(self, state):
        step, usage = original(self, state)
        if step.action == "finish":
            step.answer = "I'm routing your request to the billing team."
        return step, usage
    monkeypatch.setattr(SupportModel, "decide", false_dispatch)
    turn = invoke("INVOICE", "Where can I find my invoice?")
    assert turn["final_response"]["citations"] == ["billing_invoice"]
    assert "billing section" in turn["final_response"]["answer"]
    assert turn["current_step"]["answer"] == turn["final_response"]["answer"]
