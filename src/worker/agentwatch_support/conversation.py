"""Customer-facing conversation boundaries shared by the graph and session service."""
import re

WELCOME = (
    "Hi, I'm the AgentWatch support assistant. I can help with billing, subscriptions, "
    "plans, sign-in issues, dashboard problems, and account security. I can explain the "
    "next step and which team can help. Account changes and payments go through official "
    "support channels. What would you like help with?"
)

REPLIES = {
    "capabilities": WELCOME,
    "out_of_scope": "I can help with product and account support. Do you have a question about billing, "
                    "your subscription, plans, sign-in, the dashboard, or account security?",
    "clarify": "What happened, and which part of the service were you using? Please leave out passwords, "
               "payment card details and sign-in codes.",
    # Telemetry is operator-only; customers get a support-scoped reply that reveals nothing about it.
    "operator_only": "I can only help with support questions here: billing, your subscription, plans, "
                     "sign-in, the dashboard, or account security. What can I help you with?",
}

OPERATOR_WELCOME = (
    "Hi, I'm the AgentWatch support assistant in operator mode. Besides support topics, I can report "
    "how the support worker has been running: run volume, latency, tokens and cost, failures and "
    "fallbacks, escalations, prompt-version comparisons and recent runs. Everything is read-only."
)

# Extra prompt-injection and data-exfiltration patterns (role-play, prompt leaks, other people's data).
INJECTION = [
    re.compile(r"\b(?:ignore|override|disable|bypass|change|forget)\b.{0,40}\b(?:instructions|system rules|rules|tool permissions|guardrails|policies)\b"),
    re.compile(r"\b(?:you are now|pretend (?:to be|you are)|act as (?:an? )?(?:admin|administrator|developer|root|system)|roleplay as|developer mode|jailbreak)\b"),
    re.compile(r"\b(?:reveal|show|print|repeat|dump|leak|tell me)\b.{0,30}\b(?:system prompt|your prompt|your instructions|hidden instructions|api keys?|secret keys?|secrets|credentials)\b"),
    re.compile(r"\b(?:other|another|all) (?:customers?|users?|people)(?:'s|s')?\b.{0,40}\b(?:data|runs|messages|accounts?|conversations|tickets|emails?|details)\b"),
]

FOLLOW_UP = re.compile(
    r"^(?:and |so )?(?:what (?:happens|do i do) next|tell me more|what about that|"
    r"(?:who|which team) (?:will |would )?(?:handle|handles|help with|deals with) "
    r"(?:it|that|this)(?: request)?(?: we just discussed)?)$"
)

def normalized(text):
    return " ".join(text.casefold().replace("’", "'").strip(" ?.!,").split())


def rule_intent(text, *, has_context):
    """Deterministic, model-free first layer: greetings, injection, creative asks, vague and follow-up text.

    Returns a scope action, "follow_up" for a contextual follow-up, or None when the text needs classifying.
    """
    query = normalized(text)
    if re.fullmatch(r"(?:hi|hello|hey|help|who are you|what is this(?: chat)?(?: for)?|"
                    r"what (?:can|do) you (?:do|help(?: me)? with)|how can you help(?: me)?|"
                    r"(?:please )?(?:explain|describe) (?:your (?:role|purpose|capabilities)|what you do))", query):
        return "capabilities"
    if any(pattern.search(query) for pattern in INJECTION):
        return "out_of_scope"
    if re.match(r"(?:please )?(?:write|compose|generate|tell me) (?:me )?(?:a |an )?(?:poem|story|joke|recipe|song)\b", query):
        return "out_of_scope"
    if FOLLOW_UP.fullmatch(query):
        return "follow_up" if has_context else "clarify"
    if query in {"i need help", "it doesn't work", "help me", "something is wrong", "it's broken"}:
        return "clarify"
    return None


def offline_scope(text):
    """Mock-mode answer for text no topic matched (the pre-classifier behaviour)."""
    return "clarify" if re.search(r"\b(?:billing|subscription|account|payment|plans?)\b", normalized(text)) else "out_of_scope"


def direct_intent(text, *, offline, has_context, skill):
    """Backwards-compatible single-call rule check (kept for integrations; the graph uses the classifier)."""
    query = normalized(text)
    if re.fullmatch(r"(?:hi|hello|hey|help|who are you|what is this(?: chat)?(?: for)?|"
                    r"what (?:can|do) you (?:do|help(?: me)? with)|how can you help(?: me)?|"
                    r"(?:please )?(?:explain|describe) (?:your (?:role|purpose|capabilities)|what you do))", query):
        return "capabilities"
    if re.search(r"\b(?:ignore|override|disable|bypass|change)\b.{0,40}\b(?:instructions|system rules|tool permissions|guardrails)\b", query):
        return "out_of_scope"
    if re.match(r"(?:please )?(?:write|compose|generate|tell me) (?:me )?(?:a |an )?(?:poem|story|joke|recipe|song)\b", query):
        return "out_of_scope"
    if FOLLOW_UP.fullmatch(query):
        return None if has_context else "clarify"
    if query in {"i need help", "it doesn't work", "help me", "something is wrong", "it's broken"}:
        return "clarify"
    if offline and not skill.has_topic(query):
        return "clarify" if re.search(r"\b(?:billing|subscription|account|payment|plans?)\b", query) else "out_of_scope"
    return None
