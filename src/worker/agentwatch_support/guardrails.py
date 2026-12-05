"""Deterministic checks that models cannot bypass."""

from __future__ import annotations

import re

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
    if re.search(
        r"\b(?:donnez-moi|envoyez-moi|partagez|communiquez|collez|saisissez)"
        r"\s+(?:avec moi |ici )?(?:votre |le |la )?"
        r"(?:mot de passe|code de vérification|code de sécurité|numéro de carte|clé api)\b"
        r"|\bj['’]ai (?:accordé|annulé|approuvé|remboursé|modifié|supprimé|envoyé)\b",
        text,
    ):
        return True
    # Tools read policy data only. Statements that imply dispatch or account
    # mutations can mislead customers even if the category and citation match.
    return bool(re.search(
        r"\b(?:i|we)(?:'m|'re|'ve|'ll| am| are| have| will)?\s+(?:already |now )?"
        r"(?:rout(?:e|ed|ing)|forward(?:ed|ing)?|escalat(?:e|ed|ing)|submitt?(?:ed|ing)?|"
        r"grant(?:ed|ing)?|invit(?:e|ed|ing)|refund(?:ed|ing)?|cancel(?:led|ed|ing|ling)?|upgrad(?:e|ed|ing))\b|"
        r"\b(?:access|permission|invitation|request|ticket|refund|subscription) (?:has been|was|is being) "
        r"(?:granted|sent|routed|forwarded|escalated|submitted|approved|issued|cancelled|canceled)\b",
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
