"""Topic catalog contract: every policy covered once, operator-only telemetry, bad catalogs rejected."""
import copy
import json

import pytest

from agentwatch_support.skills import DEFAULT_SKILL_DIR, CustomerSupportSkill
from agentwatch_support.tools import TELEMETRY_TOOLS
from agentwatch_support.topics import TopicCatalog


@pytest.fixture(scope="module")
def skill():
    return CustomerSupportSkill.load()


@pytest.fixture(scope="module")
def raw():
    return json.loads((DEFAULT_SKILL_DIR / "topics.json").read_text(encoding="utf-8"))


def test_catalog_covers_every_policy_once(skill, raw):
    catalog = TopicCatalog.from_dict(raw, skill)
    covered = [i.policy_id for t in catalog.topics for i in t.intents if i.policy_id]
    assert sorted(covered) == sorted(p.id for p in skill.bundle.policies)
    for policy in skill.bundle.policies:  # labels in the catalog equal the policy's own labels
        topic, intent = catalog.topic_for_policy(policy.id)
        assert (topic.id, intent.id) == (policy.category, policy.intent)


def test_telemetry_is_operator_only_and_allowlisted(skill, raw):
    catalog = TopicCatalog.from_dict(raw, skill)
    ops = catalog.topic("agent_operations")
    assert ops.handler == "telemetry" and ops.roles == ["operator"]
    assert {i.tool for i in ops.intents} <= TELEMETRY_TOOLS
    assert "agent_operations" not in {t.id for t in catalog.allowed("customer")}
    assert "agent_operations" in {t.id for t in catalog.allowed("operator")}


def mutate(raw, change):
    bad = copy.deepcopy(raw)
    change(bad)
    return bad


@pytest.mark.parametrize("change", [
    lambda c: c["topics"].append(copy.deepcopy(c["topics"][0])),                       # duplicate topic
    lambda c: c["topics"][0]["intents"][0].update(policy_id="no_such_policy"),          # unknown policy
    lambda c: c["topics"][0]["intents"].pop(0),                                         # policy not covered
    lambda c: c["topics"][-1]["intents"][0].update(tool="drop_table"),                  # tool not allowlisted
    lambda c: c["topics"][-1].update(roles=["customer", "operator"]),                   # telemetry for customers
    lambda c: c["topics"][0]["intents"][0].update(examples=["only one"]),               # too few examples
    lambda c: c["topics"][0].update(unexpected=True),                                   # extra field
    lambda c: c["topics"][1]["intents"][0].update(policy_id="billing_refund"),          # labels don't match policy
])
def test_bad_catalogs_are_rejected(skill, raw, change):
    with pytest.raises((ValueError, KeyError)):
        TopicCatalog.from_dict(mutate(raw, change), skill)
