"""Load and validate the versioned customer-support skill."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .schemas import PolicyBundle, PolicyRecord

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SKILL_DIR = PROJECT_ROOT / "skills" / "customer_support"


def tokenize(text: str) -> set[str]:
    stop = {"a", "an", "and", "for", "i", "is", "my", "of", "the", "to", "you"}
    return {word for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in stop}


@dataclass(frozen=True)
class CustomerSupportSkill:
    instructions: str
    bundle: PolicyBundle

    @classmethod
    def load(cls, skill_dir: Path = DEFAULT_SKILL_DIR) -> "CustomerSupportSkill":
        instructions = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        raw = json.loads((skill_dir / "policies.json").read_text(encoding="utf-8"))
        bundle = PolicyBundle.model_validate(raw)
        ids = [policy.id for policy in bundle.policies]
        if len(ids) != len(set(ids)):
            raise ValueError("Every policy id must be unique")
        return cls(instructions=instructions, bundle=bundle)

    def by_id(self, policy_id: str) -> PolicyRecord:
        for policy in self.bundle.policies:
            if policy.id == policy_id:
                return policy
        raise KeyError(f"Unknown policy id: {policy_id}")

    @staticmethod
    def phrase_score(policy: PolicyRecord, query: str) -> int:
        if policy.match_groups:
            matched = all(
                any(re.search(r"\b" + re.escape(term) + r"\b", query, re.I) for term in group)
                for group in policy.match_groups
            )
            return 10 if matched else 0
        return max((len(phrase.split()) for phrase in policy.match_phrases
                    if re.search(r"\b" + re.escape(phrase) + r"\b", query, re.I)), default=0)

    def has_topic(self, query: str) -> bool:
        return any(self.phrase_score(policy, query) for policy in self.bundle.policies)

    def search(self, query: str, limit: int = 3) -> list[PolicyRecord]:
        terms = tokenize(query)

        def score(policy: PolicyRecord) -> tuple[int, int, str]:
            searchable = " ".join(
                [policy.id, policy.category, policy.intent, policy.policy, policy.sample_ticket]
            )
            return (self.phrase_score(policy, query), len(terms & tokenize(searchable)), policy.id)

        ranked = sorted(self.bundle.policies, key=score, reverse=True)
        return ranked[:limit]

    def compact_catalog(self) -> list[dict[str, str]]:
        return [
            {
                "id": item.id,
                "category": item.category,
                "intent": item.intent,
                "sample_ticket": item.sample_ticket,
            }
            for item in self.bundle.policies
        ]
