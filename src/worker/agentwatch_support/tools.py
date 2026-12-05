"""Allowlisted, read-only tools used by the agent."""

from __future__ import annotations

from typing import Any

from .schemas import PolicyEvidence
from .skills import CustomerSupportSkill

ALLOWED_TOOLS = {"search_policies", "lookup_policy"}


def search_policies(skill: CustomerSupportSkill, query: str) -> list[dict[str, str]]:
    return [
        {
            "policy_id": policy.id,
            "category": policy.category,
            "intent": policy.intent,
            "sample_ticket": policy.sample_ticket,
        }
        for policy in skill.search(query)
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
    skill: CustomerSupportSkill, name: str, *, query: str | None, policy_id: str | None
) -> list[dict[str, Any]]:
    if name not in ALLOWED_TOOLS:
        raise ValueError(f"Tool is not allowlisted: {name}")
    if name == "search_policies":
        if not query:
            raise ValueError("search_policies requires query")
        return search_policies(skill, query)
    if not policy_id:
        raise ValueError("lookup_policy requires policy_id")
    return [lookup_policy(skill, policy_id)]
