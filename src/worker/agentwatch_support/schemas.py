"""Typed contracts shared by the graph, model, tools, and CLI."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Priority = Literal["low", "medium", "high", "critical"]
AgentAction = Literal["search_policies", "lookup_policy", "finish", "escalate", "out_of_scope", "clarify", "capabilities"]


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


# --- Request classification and topic catalog -------------------------------

Role = Literal["customer", "operator"]
Scope = Literal["in_scope", "out_of_scope", "clarify", "capabilities"]
TELEMETRY_TOOLS = ("get_run_stats", "get_failures", "get_escalations", "compare_prompt_versions", "get_recent_runs")


class TopicIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    policy_id: str | None = None
    tool: Literal[TELEMETRY_TOOLS] | None = None  # type: ignore[valid-type]
    phrases: list[str] = Field(default_factory=list)
    examples: list[str] = Field(min_length=3)


class Topic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    roles: list[Role] = Field(min_length=1)
    handler: Literal["policy", "telemetry"]
    description: str
    keywords: list[str] = Field(default_factory=list)
    intents: list[TopicIntent] = Field(min_length=1)


class TopicCatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str
    description: str
    confidence_threshold: float = Field(ge=0, le=1)
    topics: list[Topic] = Field(min_length=1)


class ClassificationEntities(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_minutes: int | None = None
    prompt_version: Literal["support-v1", "support-v2"] | None = None
    limit: int | None = None


class Classification(BaseModel):
    """One structured classification of a user message against the topic catalog."""

    model_config = ConfigDict(extra="forbid")
    scope: Scope
    topic: str | None = None
    intent: str | None = None
    confidence: float = Field(ge=0, le=1)
    topic_switch: bool = False
    entities: ClassificationEntities = Field(default_factory=ClassificationEntities)
    reason: str = Field(default="", max_length=200)


class OpsAnswer(BaseModel):
    """A model-written summary of one telemetry tool result. Numbers must come from the result."""

    model_config = ConfigDict(extra="forbid")
    answer: str = Field(min_length=1, max_length=800)
    citations: list[str] = Field(min_length=1)
