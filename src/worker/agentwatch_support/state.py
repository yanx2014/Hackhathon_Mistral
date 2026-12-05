"""LangGraph state. Only facts needed across nodes live here."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class SupportState(TypedDict, total=False):
    session_id: str
    run_id: str
    prompt_version: str
    turn_id: int
    messages: Annotated[list[AnyMessage], add_messages]
    conversation_summary: str
    verified_facts: dict[str, Any]
    retrieved_policy_ids: list[str]
    pending_action: dict | None
    approval_status: str | None
    structured_output_attempts: int
    structured_output_failures: int
    last_model_error_type: str | None
    fallback_used: bool
    retries: int
    delay_seconds: float
    started_at: str
    completed_at: str
    trace_id: str | None
    ticket_id: str
    ticket_text: str
    mode: str
    auto_approve: bool
    current_step: dict[str, Any]
    search_results: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    final_response: dict[str, Any]
    validation_errors: list[str]
    tool_calls: int
    model_calls: int
    corrections: int
    token_usage: dict[str, int]
    approved: bool | None
    edited_answer: str | None
    status: str
    # Request classification and topic conversations
    user_role: str
    topic: str | None
    topic_policy_ids: list[str]
    classification: dict[str, Any]
    telemetry_results: dict[str, Any]
    ops_answer_source: str | None
