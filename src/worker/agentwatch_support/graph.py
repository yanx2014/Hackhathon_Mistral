"""Bounded read-only support decisions with immediate customer replies."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Literal

from langchain_core.messages import AIMessage, RemoveMessage

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from .config import SETTINGS
from .conversation import REPLIES, direct_intent
from .guardrails import unsafe_answer, validate_final_step
from .hooks import after_model, after_tool, before_agent, before_model, before_tool
from .model import SupportModel
from .schemas import AgentStep, FinalResponse
from .skills import CustomerSupportSkill
from .state import SupportState
from .tools import execute_tool


def build_graph(skill: CustomerSupportSkill | None = None, *, checkpointer=None):
    skill = skill or CustomerSupportSkill.load()
    model = SupportModel(skill)
    builder = StateGraph(SupportState)

    def intake(state: SupportState) -> dict[str, Any]:
        intake_fields = before_agent(state)
        intent = direct_intent(intake_fields["ticket_text"], offline=state.get("mode", "mock") == "mock",
                               has_context=bool(state.get("verified_facts", {}).get("last_citations")), skill=skill)
        return {
            **intake_fields, "current_step": AgentStep(action=intent, reason="Conversation scope").model_dump() if intent else {},
            "tool_calls": state.get("tool_calls", 0),
            "model_calls": state.get("model_calls", 0),
            "corrections": state.get("corrections", 0),
            "evidence": state.get("evidence", []),
            "search_results": state.get("search_results", []),
            "validation_errors": [],
            "token_usage": state.get("token_usage", {"input": 0, "output": 0, "total": 0}),
            "status": "running",
        }

    def agent(state: SupportState) -> dict[str, Any]:
        if state.get("model_calls", 0) >= SETTINGS.max_model_calls:
            return {"current_step": AgentStep(action="escalate", reason="Decision budget exhausted.",
                                               requires_human=True).model_dump(),
                    "fallback_used": True, "last_model_error_type": "DecisionBudget"}
        before_model(state)
        step, metrics = model.decide(state)
        updates = after_model(
            state,
            {
                "input": metrics.input_tokens,
                "output": metrics.output_tokens,
                "total": metrics.total_tokens,
            },
        )
        return {
            **updates, "current_step": step.model_dump(), "validation_errors": [],
            "structured_output_attempts": state.get("structured_output_attempts", 0) + metrics.structured_output_attempts,
            "structured_output_failures": state.get("structured_output_failures", 0) + metrics.structured_output_failures,
            "last_model_error_type": metrics.last_model_error_type or state.get("last_model_error_type"),
            "fallback_used": metrics.fallback_used or state.get("fallback_used", False),
        }

    def route_agent(state: SupportState) -> Literal["tools", "validate", "respond"]:
        action = AgentStep.model_validate(state["current_step"]).action
        if action in {"search_policies", "lookup_policy"} and state.get("tool_calls", 0) >= SETTINGS.max_tool_calls:
            return "respond"
        if action in {"search_policies", "lookup_policy"}:
            return "tools"
        if action == "finish":
            return "validate"
        return "respond"

    def tools(state: SupportState) -> dict[str, Any]:
        step = AgentStep.model_validate(state["current_step"])
        before_tool(state, step.action)
        try:
            rows = execute_tool(
                skill,
                step.action,
                query=step.query or state["ticket_text"],
                policy_id=step.policy_id,
            )
        except (ValueError, KeyError):
            return {**after_tool(state), "validation_errors": ["Use an exact candidate policy ID."]}
        updates: dict[str, Any] = after_tool(state)
        if step.action == "search_policies":
            updates["search_results"] = rows[:3]
        else:
            updates["evidence"] = [*state.get("evidence", []), *rows][-3:]
        return updates

    def validate(state: SupportState) -> dict[str, Any]:
        step = AgentStep.model_validate(state["current_step"])
        evidence = state.get("evidence", [])
        if step.answer and unsafe_answer(step.answer) and any(row["policy_id"] == step.policy_id for row in evidence):
            # Replace unsupported prose with the matched policy's customer copy.
            # The full citation, classification and risk checks still run below.
            step = step.model_copy(update={"answer": skill.by_id(step.policy_id).customer_guidance})
        errors = validate_final_step(step, evidence)
        if errors:
            return {
                "validation_errors": errors,
                "corrections": state.get("corrections", 0) + 1,
                "status": "needs_correction",
            }
        final = FinalResponse(
            ticket_id=state["ticket_id"],
            category=step.category or "general",
            intent=step.intent or "ambiguous",
            priority=step.priority or "medium",
            routing_destination=step.routing_destination or "general_support",
            answer=skill.by_id(step.policy_id).customer_guidance if step.requires_human else step.answer,
            citations=step.citations,
            proposed_action=step.proposed_action or "route_to:general_support",
            requires_human=step.requires_human,
            status="escalated" if step.requires_human else "completed",
        )
        return {"final_response": final.model_dump(), "status": final.status,
                "current_step": step.model_copy(update={"answer": final.answer}).model_dump()}

    def route_validation(state: SupportState) -> Literal["agent", "respond", "finalize"]:
        if state.get("validation_errors"):
            if state.get("corrections", 0) <= SETTINGS.max_corrections:
                return "agent"
            return "respond"
        return "finalize"

    def respond(state: SupportState) -> dict[str, Any]:
        action = state.get("current_step", {}).get("action")
        reply = REPLIES.get(action)
        fallback = reply is None
        final = FinalResponse(
            ticket_id=state["ticket_id"], category="general", intent="unverified" if fallback else action,
            priority="medium", routing_destination="general_support" if fallback else "none",
            answer=reply or "I couldn't verify a policy for this request. Please contact the official support team for help.",
            citations=[], proposed_action="route_to:general_support" if fallback else "none",
            requires_human=fallback, status="escalated" if fallback else "completed",
        )
        return {"final_response": final.model_dump(), "fallback_used": fallback}

    def finalize(state: SupportState) -> dict[str, Any]:
        response = dict(state["final_response"])
        response["approved"] = None
        final = FinalResponse.model_validate(response).model_dump()
        previous = state.get("messages", [])
        discarded = previous[:-7]
        summary = state.get("conversation_summary", "")
        for message in discarded:
            summary += f" | {message.type}: {str(message.content)[:160]}"
        ids = list(dict.fromkeys(state.get("retrieved_policy_ids", []) + [r["policy_id"] for r in state.get("evidence", [])]))
        facts = dict(state.get("verified_facts", {}))
        if response["citations"]:
            facts.update(last_citations=response["citations"], last_route=response["routing_destination"],
                         last_approval=None)
        return {
            "final_response": final, "status": final["status"], "pending_action": None,
            "approval_status": None, "retrieved_policy_ids": ids, "verified_facts": facts,
            "conversation_summary": summary[-1200:], "completed_at": datetime.now(timezone.utc).isoformat(),
            "messages": [*[RemoveMessage(id=m.id) for m in discarded], AIMessage(content=final["answer"])],
        }

    builder.add_node("intake", intake)
    builder.add_node("agent", agent)
    builder.add_node("tools", tools)
    builder.add_node("validate", validate)
    builder.add_node("respond", respond)
    builder.add_node("finalize", finalize)

    # Old SQLite checkpoints may point at either of the retired nodes. Resume
    # by checking the saved step against its evidence before publishing a reply.
    def finish_legacy_turn(state):
        if not state.get("fallback_used") and state.get("current_step", {}).get("action") == "finish":
            checked = validate(state)
            if "final_response" in checked:
                return checked
        return respond(state)

    builder.add_node("prepare_review", finish_legacy_turn)
    builder.add_node("human_review", finish_legacy_turn)
    builder.add_edge("prepare_review", "finalize")
    builder.add_edge("human_review", "finalize")
    builder.add_edge(START, "intake")
    builder.add_conditional_edges("intake", lambda state: "respond" if state["current_step"] else "agent",
                                  {"respond": "respond", "agent": "agent"})
    builder.add_conditional_edges("agent", route_agent)
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges("validate", route_validation)
    builder.add_edge("respond", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer or SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False)))
