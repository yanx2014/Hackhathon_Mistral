"""Classify against local policy data before the model or any network tools run."""
import re

from .conversation import FOLLOW_UP, direct_intent, normalized
from .guardrails import validate_ticket


def classify_request(skill, text, *, awaiting_recipient=False, previous=()):
    query = normalized(validate_ticket(text))
    boundary = direct_intent(text, offline=False, has_context=bool(previous), skill=skill)
    if boundary:
        return {"policy_id": None, "status": boundary}
    if awaiting_recipient:
        if query in {"me", "for me", "for myself"}:
            query = "workspace access for myself"
        # Only interpret short recipient replies in the pending conversation.
        if len(query.split()) <= 9 and re.fullmatch(
            r"(?:(?:it['’]s|it is|this is|for|an?|our|my|the|new|another|external|internal) )*"
            r"(?:employee|staff|internal|myself|colleague|coworker|teammate|guest|external|vendor|partner|contractor|client|supplier)", query
        ):
            query = "workspace access for " + query
    security = skill.by_id("security_unauthorized_access")
    if skill.phrase_score(security, query):
        return {"policy_id": security.id, "status": "matched"}
    if previous and FOLLOW_UP.fullmatch(query):
        return {"policy_id": previous[0], "status": "matched"}
    meeting = skill.by_id("m365_teams_meeting")
    if skill.phrase_score(meeting, query) and not re.search(r"\b(?:workspace|sharepoint|team site)\b", query):
        return {"policy_id": meeting.id, "status": "matched"}
    if re.search(r"\b(?:sharepoint|workspace|team site|teams)\b", query) and re.search(
            r"\b(?:access|permission|permissions|join|invite|add|share)\b", query):
        # Recipient identity is material to the route. An unspecified audience
        # must never be treated as an internal request by default.
        for pid in ("m365_external_guest_access", "m365_internal_workspace_access"):
            if skill.phrase_score(skill.by_id(pid), query):
                return {"policy_id": pid, "status": "matched"}
        if not skill.phrase_score(skill.by_id("m365_teams_meeting"), query):
            return {"policy_id": None, "status": "clarify_recipient"}
    if skill.has_topic(query):
        return {"policy_id": skill.search(query, limit=1)[0].id, "status": "matched"}
    return {"policy_id": None, "status": "unmatched"}
