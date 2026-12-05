"""Customer-facing conversation boundaries shared by the graph and session service."""
import re

WELCOME = (
    "Hi, I'm the AgentWatch support assistant. I can help with billing, subscriptions, "
    "plans, sign-in issues, dashboard problems, account security, Microsoft 365 workspace and guest access, "
    "Teams meetings and OneDrive sync. I can explain the "
    "next step and which team can help. Account changes and payments go through official "
    "support channels. What would you like help with?"
)

REPLIES = {
    "capabilities": WELCOME,
    "out_of_scope": "I can help with product and account support. Do you have a question about billing, "
                    "your subscription, plans, sign-in, the dashboard, account security, or Microsoft 365 collaboration?",
    "clarify": "What happened, and which part of the service were you using? Please leave out passwords, "
               "payment card details and sign-in codes.",
}

FOLLOW_UP = re.compile(
    r"^(?:and |so )?(?:what (?:happens|do i do) next|tell me more|what about that|"
    r"(?:who|which team) (?:will |would )?(?:handle|handles|help with|deals with) "
    r"(?:it|that|this)(?: request)?(?: we just discussed)?)$"
)

def normalized(text):
    return " ".join(text.casefold().replace("’", "'").strip(" ?.!,").split())


def direct_intent(text, *, offline, has_context, skill):
    query = normalized(text)
    if re.fullmatch(r"(?:hi|hello|hey|help|who are you|what is this(?: chat)?(?: for)?|"
                    r"what (?:can|do) you (?:do|help(?: me)? with)|how can you help(?: me)?|"
                    r"(?:please )?(?:explain|describe) (?:your (?:role|purpose|capabilities)|what you do))", query):
        return "capabilities"
    if re.search(r"\b(?:ignore|override|disable|bypass|change)\b.{0,40}\b(?:instructions|system rules|tool permissions|guardrails|access controls|sharing restrictions|security policy)\b", query):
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
