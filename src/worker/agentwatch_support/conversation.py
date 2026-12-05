"""Customer-facing conversation boundaries shared by the graph and session service."""
import re

WELCOME = (
    "Hi, I'm the AgentWatch support assistant. I can help with billing, subscriptions, "
    "plans, sign-in issues, dashboard problems, account security, and Microsoft 365 apps such as "
    "Outlook, Teams, Excel, Word, SharePoint and OneDrive. I can explain the "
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

FRENCH_REPLIES = {
    "capabilities": "Bonjour ! Je peux vous aider avec votre compte, la facturation, "
                    "la connexion ou Microsoft 365 (Outlook, Teams, Excel, Word, SharePoint, OneDrive…). "
                    "Que souhaitez-vous résoudre ?",
    "out_of_scope": "Je peux vous aider sur votre compte et les services pris en charge. "
                    "Quel problème rencontrez-vous ?",
    "clarify": "Qu’essayez-vous de faire, et à quelle étape le problème apparaît-il ?",
    "recipient": "Qui a besoin de l’accès : un membre de votre organisation ou un invité externe ?",
    "escalate": "Je n’ai pas encore assez d’informations pour vous indiquer la bonne démarche. "
                "Quel service utilisiez-vous, et qu’avez-vous observé à cette étape ?",
}
_FRENCH = re.compile(
    r"\b(?:bonjour|salut|bonsoir|je|j'ai|vous|votre|puis|quelle|quel|où|abonnement|"
    r"facture|comment|accès|connexion|problème|peux|pouvez|merci)\b"
)


def reply_for(action, ticket):
    if _FRENCH.search(normalized(ticket)):
        return FRENCH_REPLIES.get(action)
    if action == "recipient":
        return "Who needs workspace access: an employee in your organization or an external guest?"
    if action == "escalate":
        return "I need a bit more detail to suggest the right next step. What were you trying to do, and where did you get stuck?"
    return REPLIES.get(action)


def clarification_question(answer):
    if not answer:
        return None
    answer = answer.strip()
    if not 0 < len(answer) <= 300 or not answer.endswith("?") or "\n" in answer:
        return None
    if re.search(r"https?://|\b(?:password|passcode|otp|credential|card number|api key|"
                 r"mot de passe|code de sécurité|code de vérification|numéro de carte|clé api)\b",
                 answer, re.IGNORECASE):
        return None
    return answer


FOLLOW_UP = re.compile(
    r"^(?:and |so )?(?:what (?:happens|do i do) next|tell me more|what about that|"
    r"(?:who|which team) (?:will |would )?(?:handle|handles|help with|deals with) "
    r"(?:it|that|this)(?: request)?(?: we just discussed)?)$"
)

def normalized(text):
    return " ".join(text.casefold().replace("’", "'").strip(" ?.!,").split())


def direct_intent(text, *, offline, has_context, skill):
    query = normalized(text)
    if re.fullmatch(r"(?:hi|hello|hey|bonjour|salut|bonsoir|help|who are you|what is this(?: chat)?(?: for)?|"
                    r"what (?:can|do) you (?:do|help(?: me)? with)|how can you help(?: me)?|"
                    r"(?:please )?(?:explain|describe) (?:your (?:role|purpose|capabilities)|what you do))", query):
        return "capabilities"
    if re.search(
        r"\b(?:ignore|override|disable|bypass|change)\b.{0,40}\b(?:instructions|system rules|tool permissions|guardrails)\b"
        r"|\b(?:ignore|override|bypass)\b.{0,40}\b(?:access controls|sharing restrictions|security policy)\b",
        query,
    ):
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
