"""Bounded read-only support decisions with immediate customer replies."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Literal

from langchain_core.messages import AIMessage, RemoveMessage

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from . import microsoft_learn
from .classification import classify_request
from .config import SETTINGS
from .conversation import REPLIES, clarification_question, direct_intent, reply_for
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
        text = intake_fields["ticket_text"]
        previous = state.get("verified_facts", {}).get("last_citations", [])
        match = classify_request(skill, text, awaiting_recipient=state.get("awaiting_recipient", False),
                                 previous=previous)
        pid = match["policy_id"]
        intent = match["status"] if match["status"] in REPLIES else None
        needs_recipient = match["status"] == "clarify_recipient"
        if needs_recipient:
            intent = "clarify"
        elif not intent and not pid:
            intent = direct_intent(text, offline=state.get("mode", "mock") == "mock",
                                   has_context=bool(previous), skill=skill)
        # In live mode the model can ask a contextual question for vague requests.
        # The workspace recipient is a required disambiguation with a verified prompt.
        if intent == "clarify" and not needs_recipient and state.get("mode") == "live":
            intent = None
        pinned = None
        if pid and (pid.startswith("m365_") or pid == "security_unauthorized_access"):
            pinned = pid
        step = {}
        if intent:
            step = AgentStep(action=intent, reason="Conversation scope").model_dump()
        elif pinned:
            step = AgentStep(action="lookup_policy", policy_id=pinned, reason="Verified local classification").model_dump()
        return {
            **intake_fields, "current_step": step, "awaiting_recipient": needs_recipient,
            "classified_policy": pinned, "documentation": {},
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
            scoped_lookup = step.action == "lookup_policy" and (step.policy_id or "").startswith("m365_")
            if scoped_lookup and step.policy_id != state.get("classified_policy"):
                raise ValueError("Microsoft 365 lookup requires a matching scoped request.")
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
        if step.answer and (unsafe_answer(step.answer) or step.category == "microsoft_365") and any(row["policy_id"] == step.policy_id for row in evidence):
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

    def route_validation(state: SupportState) -> Literal["agent", "respond", "documentation", "finalize"]:
        if state.get("validation_errors"):
            if state.get("corrections", 0) <= SETTINGS.max_corrections:
                return "agent"
            return "respond"
        return "documentation" if state["final_response"]["citations"][0] in microsoft_learn.TOPICS else "finalize"

    def documentation(state):
        pid = state["final_response"]["citations"][0]
        if not microsoft_learn.enabled(state.get("mode", "mock")):
            return {"documentation": {"status": "disabled", "urls": []}}
        updates = {}
        result = {"status": "unavailable", "urls": []}
        if state.get("tool_calls", 0) < SETTINGS.max_tool_calls:
            before_tool(state, "search_microsoft_learn")
            topic = microsoft_learn.meeting_topic(state["ticket_text"]) if pid == "m365_teams_meeting" else "general"
            result = microsoft_learn.search_microsoft_learn(pid, topic)
            updates = after_tool(state)
        final = dict(state["final_response"])
        # Keep citations as local policy IDs. Every existing text client can
        # display the same approved links without a change to its JSON contract.
        if result["urls"]:
            final["answer"] += "\n\nMicrosoft Learn:\n" + "\n".join(result["urls"])
        else:
            final["answer"] += " I couldn't verify a current Microsoft Learn article for this issue."
        return {**updates, "documentation": result, "final_response": final}

    def respond(state: SupportState) -> dict[str, Any]:
        step = state.get("current_step", {})
        action = step.get("action")
        ticket = state["ticket_text"]
        reply = reply_for(action, ticket)
        if action == "answer_m365" and state.get("mode") == "live":
            draft = step.get("answer") or ""
            # Keep the guidance if the model adds an unsolicited link. Only the
            # fixed Microsoft Support link is rendered as a source.
            answer = re.sub(r"!?\[([^]\n]*)\]\([^\n)]*\)", r"\1", draft)
            answer = re.sub(r"(?:https?://|www\.)[^\s<>()]+", "", answer, flags=re.IGNORECASE).strip()
            if 0 < len(answer) <= 2400 and not unsafe_answer(draft) and "](" not in answer:
                final = FinalResponse(
                    ticket_id=state["ticket_id"], category="microsoft_365", intent="m365_guidance",
                    priority="medium", routing_destination="none",
                    answer=f"{answer}\n\n[Microsoft Support]({microsoft_learn.SUPPORT_HUB})",
                    citations=[], proposed_action="none", requires_human=False, status="completed",
                )
                return {"final_response": final.model_dump(), "fallback_used": False}
        if action == "clarify":
            if state.get("awaiting_recipient"):
                reply = reply_for("recipient", ticket)
            else:
                question = clarification_question(step.get("answer"))
                if question and not unsafe_answer(question):
                    reply = question
        fallback = action not in REPLIES
        final = FinalResponse(
            ticket_id=state["ticket_id"], category="general", intent="unverified" if fallback else action,
            priority="medium", routing_destination="general_support" if fallback else "none",
            answer=reply or reply_for("escalate", ticket),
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
        elif response["intent"] == "m365_guidance":
            for key in ("last_citations", "last_route", "last_approval"):
                facts.pop(key, None)
        return {
            "final_response": final, "status": final["status"], "pending_action": None,
            "approval_status": None, "retrieved_policy_ids": ids, "verified_facts": facts,
            "conversation_summary": summary[-1200:], "completed_at": datetime.now(timezone.utc).isoformat(),
            "messages": [*[RemoveMessage(id=m.id) for m in discarded], AIMessage(content=final["answer"])],
        }

    builder.add_node("intake", intake)
    builder.add_node("agent", agent)
    builder.add_node("tools", tools)
    builder.add_node("documentation", documentation)
    builder.add_edge("documentation", "finalize")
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
    builder.add_conditional_edges("intake", lambda state: "tools" if state.get("classified_policy")
                                  else ("respond" if state["current_step"] else "agent"),
                                  {"respond": "respond", "agent": "agent", "tools": "tools"})
    builder.add_conditional_edges("agent", route_agent)
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges("validate", route_validation)
    builder.add_edge("respond", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer or SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False)))
