"""Typed contracts shared by the graph, model, tools, and CLI."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Priority = Literal["low", "medium", "high", "critical"]
AgentAction = Literal["search_policies", "lookup_policy", "finish", "escalate", "out_of_scope", "clarify", "capabilities", "answer_m365"]


class PolicyRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    category: str
    intent: str
    priority: Priority
    routing_destination: str
    policy: str
    sample_ticket: str
    customer_guidance: str
    match_groups: list[list[str]] = Field(default_factory=list)
    match_phrases: list[str] = Field(min_length=1)


class ResponseFallback(BaseModel):
    category: str
    priority: Priority
    routing_destination: str


class ResponseContract(BaseModel):
    required_fields: list[str]
    priority_values: list[Priority]
    fallback: ResponseFallback


class PolicyBundle(BaseModel):
    schema_version: str
    organization: str
    description: str
    language: str
    response_contract: ResponseContract
    general_rules: list[str]
    policies: list[PolicyRecord]


class PolicyEvidence(BaseModel):
    policy_id: str
    category: str
    intent: str
    priority: Priority
    routing_destination: str
    policy: str


class AgentStep(BaseModel):
    """One structured decision made by the model inside the loop."""

    model_config = ConfigDict(extra="forbid")
    action: AgentAction
    reason: str = Field(min_length=1, max_length=400)
    query: str | None = None
    policy_id: str | None = Field(default=None, description="Required for lookup_policy AND finish. For finish, also repeat this ID in citations.")
    category: str | None = None
    intent: str | None = None
    priority: Priority | None = None
    routing_destination: str | None = None
    answer: str | None = None
    citations: list[str] = Field(default_factory=list)
    proposed_action: str | None = None
    requires_human: bool = False


class GroundedStep(AgentStep):
    """After exact lookup, a final decision must contain a complete customer-facing draft."""
    action: Literal["finish", "escalate"]
    policy_id: str
    category: str
    intent: str
    priority: Priority
    routing_destination: str
    answer: str = Field(min_length=1, max_length=1600)
    proposed_action: str
    citations: list[str] = Field(min_length=1)
    requires_human: bool


class FinalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: str
    category: str
    intent: str
    priority: Priority
    routing_destination: str
    answer: str
    citations: list[str]
    proposed_action: str
    requires_human: bool
    approved: bool | None = None
    status: Literal["completed", "approved", "rejected", "escalated"]


class ModelMetrics(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency_seconds: float = 0.0
    structured_output_attempts: int = 1
    structured_output_failures: int = 0
    last_model_error_type: str | None = None
    fallback_used: bool = False
