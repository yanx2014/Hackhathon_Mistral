"""Load and validate the conversation topic catalog (topics.json)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .schemas import Topic, TopicCatalogModel, TopicIntent
from .skills import DEFAULT_SKILL_DIR, CustomerSupportSkill


@dataclass(frozen=True)
class TopicCatalog:
    model: TopicCatalogModel

    @classmethod
    def load(cls, skill: CustomerSupportSkill, path: Path | None = None) -> "TopicCatalog":
        raw = json.loads((path or DEFAULT_SKILL_DIR / "topics.json").read_text(encoding="utf-8"))
        return cls.from_dict(raw, skill)

    @classmethod
    def from_dict(cls, raw: dict, skill: CustomerSupportSkill) -> "TopicCatalog":
        model = TopicCatalogModel.model_validate(raw)
        topic_ids = [t.id for t in model.topics]
        intent_ids = [i.id for t in model.topics for i in t.intents]
        if len(topic_ids) != len(set(topic_ids)):
            raise ValueError("Every topic id must be unique")
        if len(intent_ids) != len(set(intent_ids)):
            raise ValueError("Every intent id must be unique")
        covered: list[str] = []
        for topic in model.topics:
            for intent in topic.intents:
                if topic.handler == "policy":
                    if not intent.policy_id or intent.tool:  # phrases are optional extra recall
                        raise ValueError(f"Policy intent {intent.id} needs a policy_id and no tool")
                    policy = skill.by_id(intent.policy_id)  # KeyError for unknown policies
                    if (policy.category, policy.intent) != (topic.id, intent.id):
                        raise ValueError(f"Intent {intent.id} does not match policy {policy.id}")
                    covered.append(intent.policy_id)
                elif not intent.tool or intent.policy_id or not intent.phrases:
                    raise ValueError(f"Telemetry intent {intent.id} needs a tool and phrases, and no policy_id")
            if topic.handler == "telemetry" and topic.roles != ["operator"]:
                raise ValueError("Telemetry topics are operator-only")
        missing = {p.id for p in skill.bundle.policies} - set(covered)
        if missing or len(covered) != len(set(covered)):
            raise ValueError(f"Every policy must be covered exactly once (missing: {sorted(missing)})")
        return cls(model)

    @property
    def threshold(self) -> float:
        return self.model.confidence_threshold

    @property
    def topics(self) -> list[Topic]:
        return self.model.topics

    def topic(self, topic_id: str | None) -> Topic | None:
        return next((t for t in self.topics if t.id == topic_id), None)

    def intent(self, topic_id: str | None, intent_id: str | None) -> TopicIntent | None:
        topic = self.topic(topic_id)
        return next((i for i in topic.intents if i.id == intent_id), None) if topic else None

    def allowed(self, role: str) -> list[Topic]:
        return [t for t in self.topics if role in t.roles]

    def policy_ids(self, topic_id: str | None) -> set[str]:
        topic = self.topic(topic_id)
        return {i.policy_id for i in topic.intents if i.policy_id} if topic else set()

    def topic_for_policy(self, policy_id: str) -> tuple[Topic, TopicIntent]:
        for topic in self.topics:
            for intent in topic.intents:
                if intent.policy_id == policy_id:
                    return topic, intent
        raise KeyError(policy_id)
