"""Allowlisted, read-only tools used by the agent."""

from __future__ import annotations

from typing import Any

from .schemas import TELEMETRY_TOOLS as _TELEMETRY_TOOLS, PolicyEvidence
from .skills import CustomerSupportSkill

POLICY_TOOLS = {"search_policies", "lookup_policy"}
# Read-only run telemetry; only the operator telemetry path may call these (see graph.ops_tools).
TELEMETRY_TOOLS = set(_TELEMETRY_TOOLS)
ALLOWED_TOOLS = POLICY_TOOLS | TELEMETRY_TOOLS


def search_policies(skill: CustomerSupportSkill, query: str, within: set[str] | None = None) -> list[dict[str, str]]:
    return [
        {
            "policy_id": policy.id,
            "category": policy.category,
            "intent": policy.intent,
            "sample_ticket": policy.sample_ticket,
        }
        for policy in skill.search(query, within=within)
    ]


def lookup_policy(skill: CustomerSupportSkill, policy_id: str) -> dict[str, Any]:
    policy = skill.by_id(policy_id)
    return PolicyEvidence(
        policy_id=policy.id,
        category=policy.category,
        intent=policy.intent,
        priority=policy.priority,
        routing_destination=policy.routing_destination,
        policy=policy.policy,
    ).model_dump()


def execute_tool(
    skill: CustomerSupportSkill, name: str, *, query: str | None, policy_id: str | None,
    within: set[str] | None = None,
) -> list[dict[str, Any]]:
    if name not in POLICY_TOOLS:
        raise ValueError(f"Tool is not allowlisted: {name}")
    if name == "search_policies":
        if not query:
            raise ValueError("search_policies requires query")
        return search_policies(skill, query, within)
    if not policy_id:
        raise ValueError("lookup_policy requires policy_id")
    return [lookup_policy(skill, policy_id)]
