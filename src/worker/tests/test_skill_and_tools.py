from __future__ import annotations

import pytest

from agentwatch_support.model import select_policy_mock
from agentwatch_support.skills import CustomerSupportSkill
from agentwatch_support.tools import execute_tool, lookup_policy


@pytest.fixture(scope="module")
def skill() -> CustomerSupportSkill:
    return CustomerSupportSkill.load()


def test_attached_policy_bundle_is_valid(skill: CustomerSupportSkill) -> None:
    assert skill.bundle.schema_version == "1.1"
    assert len(skill.bundle.policies) == 10
    assert len({policy.id for policy in skill.bundle.policies}) == 10


@pytest.mark.parametrize("index", range(10))
def test_each_sample_finds_its_own_policy(skill: CustomerSupportSkill, index: int) -> None:
    policy = skill.bundle.policies[index]
    assert select_policy_mock(skill, policy.sample_ticket).id == policy.id


def test_lookup_returns_exact_evidence(skill: CustomerSupportSkill) -> None:
    row = lookup_policy(skill, "security_unauthorized_access")
    assert row["priority"] == "critical"
    assert row["routing_destination"] == "security_team"


def test_non_allowlisted_tool_is_blocked(skill: CustomerSupportSkill) -> None:
    with pytest.raises(ValueError, match="not allowlisted"):
        execute_tool(skill, "refund_customer", query=None, policy_id=None)
