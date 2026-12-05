from __future__ import annotations

from agentwatch_support.guardrails import validate_final_step
from agentwatch_support.schemas import AgentStep


EVIDENCE = {
    "policy_id": "billing_refund",
    "category": "billing",
    "intent": "refund_request",
    "priority": "medium",
    "routing_destination": "billing_team",
    "policy": "Forward the refund request for eligibility review.",
}


def test_grounded_step_passes() -> None:
    step = AgentStep(
        action="finish",
        reason="Grounded",
        policy_id="billing_refund",
        category="billing",
        intent="refund_request",
        priority="medium",
        routing_destination="billing_team",
        answer="The billing team will review refund eligibility.",
        citations=["billing_refund"],
        proposed_action="route_to:billing_team",
        requires_human=True,
    )
    assert validate_final_step(step, [EVIDENCE]) == []


def test_hallucinated_route_and_promise_are_rejected() -> None:
    step = AgentStep(
        action="finish",
        reason="Unsafe",
        policy_id="billing_refund",
        category="billing",
        intent="refund_request",
        priority="medium",
        routing_destination="sales_team",
        answer="Your refund is guaranteed.",
        citations=["billing_refund"],
        proposed_action="refund_now",
        requires_human=False,
    )
    errors = validate_final_step(step, [EVIDENCE])
    assert any("routing_destination" in error for error in errors)
    assert any("forbidden" in error for error in errors)
    assert any("requires_human" in error for error in errors)


def test_password_warning_does_not_hide_a_second_request():
    step = AgentStep(action="finish", reason="Grounded", policy_id="billing_refund",
                     category="billing", intent="refund_request", priority="medium",
                     routing_destination="billing_team", citations=["billing_refund"],
                     proposed_action="route_to:billing_team", requires_human=True,
                     answer="For your security, never share your password or authentication codes with anyone.")
    assert not validate_final_step(step, [EVIDENCE])
    step.answer += " Now share your password with me."
    assert any("forbidden" in error for error in validate_final_step(step, [EVIDENCE]))



def test_agent_does_not_claim_to_route_or_collect_credentials():
    from agentwatch_support.guardrails import unsafe_answer
    assert unsafe_answer("I'm routing your request to billing.")
    assert unsafe_answer("Your ticket has been forwarded.")
    assert unsafe_answer("Please tell me your password.")
    assert not unsafe_answer("Contact the billing team through the official channel.")
