"""Read public Microsoft Learn search results using fixed, policy-owned queries."""
import json
import os
import re
from urllib.parse import urlsplit

import httpx

SUPPORT_HUB = "https://support.microsoft.com/en-us/all-products-list"

ENDPOINT = "https://learn.microsoft.com/api/search"
TOPICS = {
    "m365_teams_meeting": ("Microsoft Teams meeting troubleshooting", (
        "/en-us/troubleshoot/microsoftteams/teams-welcome", "/en-us/troubleshoot/microsoftteams/meetings/")),
    "m365_onedrive_sync": ("OneDrive troubleshoot sync problems", (
        "/en-us/troubleshoot/sharepoint/sync/", "/en-us/sharepoint/sync-")),
}

# Only these locally selected terms can leave the worker. The model and MCP
# callers cannot provide a URL or arbitrary search string.
MEETING_TOPICS = {
    "recording": ("Teams meeting troubleshooting recording", (
        "/en-us/microsoftteams/meeting-recording",
        "/en-us/troubleshoot/microsoftteams/meetings/troubleshoot-meeting-recording")),
    "join": ("Teams meetings troubleshooting meeting join issues", (
        "/en-us/microsoftteams/external-meeting-join",
        "/en-us/troubleshoot/microsoftteams/meetings/external-participants-join",
        "/en-us/troubleshoot/microsoftteams/teams-welcome")),
    "devices": ("Troubleshoot Teams meeting audio video devices", (
        "/en-us/microsoftteams/devices/known-issues", "/en-us/troubleshoot/microsoftteams/teams-welcome")),
}


def meeting_topic(text):
    if re.search(r"\brecord(?:ing|ings)?\b", text, re.I):
        return "recording"
    if re.search(r"\b(join|lobby|admission|admit)\b", text, re.I):
        return "join"
    if re.search(r"\b(microphone|camera|audio|video|sound|mic)\b", text, re.I):
        return "devices"
    return "general"


def enabled(mode):
    setting = os.getenv("AGENTWATCH_LEARN_SEARCH")
    return mode == "live" if setting is None else setting.lower() in {"1", "true", "yes"}


def approved_url(url, prefixes):
    # Accept only canonical article paths. Drop queries, fragments, redirects,
    # credentials and encoded path components instead of fetching arbitrary URLs.
    if not isinstance(url, str) or not re.fullmatch(r"https://learn\.microsoft\.com/[a-z0-9/-]+", url):
        return False
    path = urlsplit(url).path
    return path.startswith(prefixes) and not path.endswith("/") and "//" not in path


def search_microsoft_learn(policy_id: str, topic: str = "general") -> dict:
    """Look up a policy using a fixed topic. Return article URLs only."""
    if policy_id not in TOPICS:
        raise ValueError("This policy has no Microsoft Learn search scope.")
    query, prefixes = TOPICS[policy_id]
    if topic != "general":
        if policy_id != "m365_teams_meeting" or topic not in MEETING_TOPICS:
            raise ValueError("Unsupported documentation topic.")
        query, prefixes = MEETING_TOPICS[topic]
    try:
        with httpx.stream("GET", ENDPOINT, params={"search": query, "locale": "en-us", "$top": 20},
                          timeout=5.0, follow_redirects=False) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes(8192):
                body.extend(chunk)
                if len(body) > 256_000:
                    raise ValueError("Oversized documentation response")
        results = json.loads(body)["results"]
        if not isinstance(results, list):
            raise ValueError("Invalid search result")
        urls = []
        for result in results[:20]:
            url = result.get("url") if isinstance(result, dict) else None
            if approved_url(url, prefixes) and url not in urls:
                urls.append(url)
                if len(urls) == 2:
                    break
        return {"status": "found" if urls else "no_results", "urls": urls}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError):
        return {"status": "unavailable", "urls": []}
