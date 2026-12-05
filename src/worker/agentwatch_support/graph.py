"""Bounded read-only support decisions with immediate customer replies."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Literal

from langchain_core.messages import AIMessage, RemoveMessage

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from .config import SETTINGS
from . import telemetry as telemetry_tools
from .classifier import RequestClassifier
from .conversation import REPLIES
from .guardrails import unsafe_answer, validate_final_step, validate_ops_answer
from .hooks import after_model, after_tool, before_agent, before_model, before_tool
from .model import SupportModel, summarize_ops
from .schemas import AgentStep, FinalResponse
from .skills import CustomerSupportSkill
from .state import SupportState
from .tools import execute_tool
from .topics import TopicCatalog

OPS_TOPIC = telemetry_tools.OPS_TOPIC


def build_graph(skill: CustomerSupportSkill | None = None, *, checkpointer=None, telemetry=None,
                catalog: TopicCatalog | None = None):
    """`telemetry` is a read-only TelemetryStore; without one, operator telemetry questions report "unavailable"."""
    skill = skill or CustomerSupportSkill.load()
    model = SupportModel(skill)
    classifier = RequestClassifier(skill, catalog)
    catalog = classifier.catalog
    builder = StateGraph(SupportState)

    def intake(state: SupportState) -> dict[str, Any]:
        intake_fields = before_agent(state)
        return {
            **intake_fields, "current_step": {},
            "tool_calls": state.get("tool_calls", 0),
            "model_calls": state.get("model_calls", 0),
            "corrections": state.get("corrections", 0),
            "evidence": state.get("evidence", []),
            "search_results": state.get("search_results", []),
            "validation_errors": [],
            "token_usage": state.get("token_usage", {"input": 0, "output": 0, "total": 0}),
            "status": "running",
        }

    def classify(state: SupportState) -> dict[str, Any]:
        result, meta = classifier.classify(state)
        topic = catalog.topic(result.topic)
        intent = catalog.intent(result.topic, result.intent)
        record = {**result.model_dump(), "layer": meta["layer"], "fallback": meta["fallback"],
                  "handler": topic.handler if topic else None,
                  "policy_id": intent.policy_id if intent and result.scope == "in_scope" else None}
        updates: dict[str, Any] = {"classification": record}
        usage = meta["usage"]
        if usage.get("total") or usage.get("input"):
            previous = state.get("token_usage", {"input": 0, "output": 0, "total": 0})
            updates["token_usage"] = {k: previous.get(k, 0) + usage.get(k, 0) for k in ("input", "output", "total")}
        if topic is not None and result.scope in {"in_scope", "clarify"}:
            updates["topic"] = topic.id
            updates["topic_policy_ids"] = sorted(catalog.policy_ids(topic.id))
        else:
            updates["topic_policy_ids"] = []
        if result.scope != "in_scope":
            action = "out_of_scope" if result.scope == "out_of_scope" else result.scope
            updates["current_step"] = AgentStep(action=action, reason="Conversation scope").model_dump()
        return updates

    def route_classification(state: SupportState) -> Literal["respond", "agent", "ops_tools"]:
        if state.get("current_step"):
            return "respond"
        if (state.get("classification") or {}).get("handler") == "telemetry":
            return "ops_tools"
        return "agent"

    def ops_tools(state: SupportState) -> dict[str, Any]:
        classified = state["classification"]
        # Defence in depth: the classifier's role gate already ran; never trust it alone.
        if state.get("user_role") != "operator":
            return {"current_step": AgentStep(action="out_of_scope", reason="operator_only").model_dump(),
                    "classification": {**classified, "scope": "out_of_scope", "reason": "operator_only"}}
        intent = catalog.intent(classified["topic"], classified["intent"])
        before_tool(state, intent.tool)
        result = telemetry_tools.run_tool(telemetry, intent.tool, classified.get("entities"))
        return {**after_tool(state), "telemetry_results": result}

    def ops_answer(state: SupportState) -> dict[str, Any]:
        result = state["telemetry_results"]
        classified = state["classification"]
        draft = telemetry_tools.render(result, classified.get("intent"))
        answer, source, updates = draft, "template", {}
        if state.get("mode") == "live" and not result.get("error") and state.get("model_calls", 0) < SETTINGS.max_model_calls:
            summary, usage, error = summarize_ops(state, result, draft)
            updates = after_model(state, usage)
            if summary is not None and not validate_ops_answer(summary.answer, summary.citations, result):
                answer, source = summary.answer, "model"
            else:
                updates["last_model_error_type"] = error or "OpsValidation"
        final = FinalResponse(
            ticket_id=state["ticket_id"], category=OPS_TOPIC, intent=classified.get("intent") or "unverified",
            priority="low", routing_destination="none", answer=answer, citations=[result["tool"]],
            proposed_action="none", requires_human=False, status="completed",
        )
        step = AgentStep(action="finish", reason=f"Telemetry answer ({source})", answer=answer, citations=[result["tool"]])
        return {**updates, "final_response": final.model_dump(), "status": final.status,
                "current_step": step.model_dump(), "ops_answer_source": source}

    def route_ops(state: SupportState) -> Literal["respond", "ops_answer"]:
        return "respond" if state.get("current_step") else "ops_answer"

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
                within=set(state.get("topic_policy_ids") or []) or None,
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
        classified = state.get("classification") or {}
        reply = REPLIES.get(action)
        category = "general"
        if action == "out_of_scope" and classified.get("reason") == "operator_only":
            reply = REPLIES["operator_only"]
        elif action == "clarify" and classified.get("topic"):
            reply = classifier.clarify_text(classified["topic"]) or reply
            category = classified["topic"]
        fallback = reply is None
        final = FinalResponse(
            ticket_id=state["ticket_id"], category=category, intent="unverified" if fallback else action,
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
        if response["citations"] and response["category"] != OPS_TOPIC:
            facts.update(last_citations=response["citations"], last_route=response["routing_destination"],
                         last_approval=None)
        classified = state.get("classification") or {}
        if classified.get("scope") == "in_scope" and classified.get("intent"):
            facts["last_intent"] = classified["intent"]
        return {
            "final_response": final, "status": final["status"], "pending_action": None,
            "approval_status": None, "retrieved_policy_ids": ids, "verified_facts": facts,
            "conversation_summary": summary[-1200:], "completed_at": datetime.now(timezone.utc).isoformat(),
            "messages": [*[RemoveMessage(id=m.id) for m in discarded], AIMessage(content=final["answer"])],
        }

    builder.add_node("intake", intake)
    builder.add_node("classify", classify)
    builder.add_node("ops_tools", ops_tools)
    builder.add_node("ops_answer", ops_answer)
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
    builder.add_edge("intake", "classify")
    builder.add_conditional_edges("classify", route_classification,
                                  {"respond": "respond", "agent": "agent", "ops_tools": "ops_tools"})
    builder.add_conditional_edges("ops_tools", route_ops, {"respond": "respond", "ops_answer": "ops_answer"})
    builder.add_edge("ops_answer", "finalize")
    builder.add_conditional_edges("agent", route_agent)
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges("validate", route_validation)
    builder.add_edge("respond", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer or SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False)))
