"""Deterministic checks that models cannot bypass."""

from __future__ import annotations

import re
from typing import Any

from .config import SETTINGS
from .schemas import AgentStep, PolicyEvidence

FORBIDDEN_PHRASES = {
    "send me your password",
    "share your password",
    "send your one-time code",
    "refund has been approved",
    "refund is guaranteed",
    "i cancelled your subscription",
}
HIGH_RISK_INTENTS = {"double_charge", "refund_request", "cancel_subscription", "unauthorized_access"}


def validate_ticket(ticket_text: str) -> str:
    cleaned = ticket_text.strip()
    if not cleaned:
        raise ValueError("Ticket text cannot be empty")
    if len(cleaned) > SETTINGS.max_ticket_chars:
        raise ValueError(f"Ticket exceeds {SETTINGS.max_ticket_chars} characters")
    return cleaned


def requires_human(evidence: PolicyEvidence) -> bool:
    return (
        evidence.priority in {"high", "critical"}
        or evidence.intent in HIGH_RISK_INTENTS
        or evidence.category == "security"
    )


def unsafe_answer(answer: str) -> bool:
    # Remove narrowly scoped safety reminders before detecting credential requests.
    text = re.sub(
        r"\b(?:never|do not|don't) (?:send|share|provide|disclose) "
        r"(?:your |any )?(?:(?:current|new|full) )?(?:password|card number|sign-in code)s?"
        r"(?: or (?:authentication|one-time) codes)?(?: with anyone)?(?=[.!?]|$)", "", answer.casefold()
    )
    if any(phrase in text for phrase in FORBIDDEN_PHRASES):
        return True
    if re.search(r"\b(?:tell me|send me|give me|reply with|provide me with|type here|paste|share with me)"
                 r"\s+(?:the |your )?(?:current |full )?(?:password|card number|one-time code|security code|otp)\b", text):
        return True
    # Tools read policy data only. Statements that imply dispatch or account
    # mutations can mislead customers even if the category and citation match.
    return bool(re.search(
        r"\b(?:i|we)(?:'m|'re|'ve|'ll| am| are| have| will)?\s+(?:already |now )?"
        r"(?:rout(?:e|ed|ing)|forward(?:ed|ing)?|escalat(?:e|ed|ing)|submitt?(?:ed|ing)?|"
        r"refund(?:ed|ing)?|cancel(?:led|ed|ing|ling)?|upgrad(?:e|ed|ing))\b|"
        r"\b(?:request|ticket|refund|subscription) (?:has been|was|is being) "
        r"(?:sent|routed|forwarded|escalated|submitted|approved|issued|cancelled|canceled)\b",
        text.replace("’", "'"),
    ))


def validate_final_step(step: AgentStep, evidence_rows: list[dict]) -> list[str]:
    errors: list[str] = []
    if step.action != "finish":
        return ["Final validation requires action=finish"]
    if not evidence_rows:
        return ["A final answer requires retrieved policy evidence"]
    if not step.answer:
        errors.append("answer is required")
    if not step.policy_id:
        errors.append("policy_id is required")
        return errors
    matching = [row for row in evidence_rows if row["policy_id"] == step.policy_id]
    if not matching:
        errors.append("policy_id must cite retrieved evidence")
        return errors
    evidence = PolicyEvidence.model_validate(matching[-1])
    expected = {
        "category": evidence.category,
        "intent": evidence.intent,
        "priority": evidence.priority,
        "routing_destination": evidence.routing_destination,
    }
    for field, value in expected.items():
        if getattr(step, field) != value:
            errors.append(f"{field} must match policy evidence")
    if any(item not in {row["policy_id"] for row in evidence_rows} for item in step.citations):
        errors.append("citations must refer to retrieved policies")
    if step.proposed_action != f"route_to:{evidence.routing_destination}":
        errors.append("proposed_action must match the verified route")
    if step.policy_id not in step.citations:
        errors.append("citations must include policy_id")
    if step.answer and unsafe_answer(step.answer):
        errors.append("answer contains a forbidden promise, action claim or credential request")
    if step.requires_human != requires_human(evidence):
        errors.append("requires_human does not match deterministic risk rules")
    return errors


# --- Operator telemetry answers -------------------------------------------------

_NUMBER = re.compile(r"(?<![\w.-])\d+(?:\.\d+)?(?![\w-])")


def _grounded_numbers(value: Any, out: set[str]) -> set[str]:
    """Every number a correct answer may quote: values (with common roundings) and digits inside strings."""
    if isinstance(value, bool) or value is None:
        return out
    if isinstance(value, (int, float)):
        out.add(str(value))
        number = float(value)
        if number.is_integer():
            out.add(str(int(number)))
        for digits in range(4):
            rounded = round(number, digits)
            out.add(f"{rounded:.{digits}f}")
            out.add(str(rounded))
        out.add(f"{number * 100:.0f}")  # a rate quoted as a percentage
        out.add(f"{number * 100:.1f}")
    elif isinstance(value, str):
        out.update(re.findall(r"\d+(?:\.\d+)?", value))
    elif isinstance(value, dict):
        for key, item in value.items():
            _grounded_numbers(key, out)
            _grounded_numbers(item, out)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _grounded_numbers(item, out)
    return out


def _has_null_cost(value: Any) -> bool:
    if isinstance(value, dict):
        return ("estimated_cost_usd" in value and value["estimated_cost_usd"] is None) or any(
            _has_null_cost(v) for v in value.values())
    return False


def validate_ops_answer(answer: str, citations: list[str], result: dict[str, Any]) -> list[str]:
    """A telemetry answer may only quote numbers from its tool result and must cite exactly that tool."""
    from .redaction import RULES

    # Identity/secret rules only: the generic digit rules would flag legitimate token counts.
    pii = [pattern for pattern, label in RULES if label in {"[AUTH]", "[SECRET]", "[KEY]", "[EMAIL]", "[ACCOUNT]"}]
    errors: list[str] = []
    if citations != [result.get("tool")]:
        errors.append("Cite exactly the telemetry tool that produced the numbers.")
    allowed = _grounded_numbers(result, set())
    ungrounded = [n for n in _NUMBER.findall(answer) if n not in allowed]
    if ungrounded:
        errors.append(f"Numbers not present in the telemetry result: {', '.join(ungrounded[:5])}.")
    if re.search(r"\bcost\b|\$|\busd\b", answer, re.I) and _has_null_cost(result) and "unavailable" not in answer.lower():
        errors.append("Say that cost is unavailable when the telemetry has no cost.")
    if any(re.search(pattern, answer) for pattern in pii):
        errors.append("Do not include personal data in telemetry answers.")
    if unsafe_answer(answer):
        errors.append("Do not claim actions or ask for credentials.")
    return errors
