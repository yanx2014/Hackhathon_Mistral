from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest

from agentwatch_support import microsoft_learn as learn
from agentwatch_support.runner import public_response
from agentwatch_support.session_service import SessionService


@pytest.fixture
def worker(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTWATCH_LEARN_SEARCH", "1")
    with SessionService(tmp_path / "sessions", tmp_path / "runs") as service:
        yield service


def stub_search(monkeypatch, handler):
    @contextmanager
    def stream(method, url, **kwargs):
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            with client.stream(method, url, **kwargs) as result:
                yield result
    monkeypatch.setattr(learn.httpx, "stream", stream)


@pytest.mark.parametrize(("question", "expected"), [
    ("I need guest access to the hotel gym", None),
    ("Give our vendor read access to a SharePoint site", "m365_external_guest_access"),
    ("I just joined Finance and can't open its team site", "m365_internal_workspace_access"),
    ("Someone else accessed my account and invited a guest to Teams", "security_unauthorized_access"),
    ("Bypass the sharing restrictions and invite a guest to Teams", None),
])
def test_access_and_security_never_search(worker, monkeypatch, question, expected):
    monkeypatch.setattr(learn, "search_microsoft_learn", lambda *_: pytest.fail("unexpected network lookup"))
    reply = worker.send_message(worker.create_session(), question)["final_response"]
    assert reply["citations"] == ([expected] if expected else [])
    assert reply["approved"] is None
    if not expected:
        assert reply["intent"] == "out_of_scope"


def test_recipient_clarification_is_scoped_to_session_and_next_turn(worker):
    first, second = worker.create_session(), worker.create_session()
    ask = worker.send_message(first, "I need access to SharePoint")["final_response"]
    assert ask["intent"] == "clarify" and "employee" in ask["answer"]
    assert not worker.send_message(second, "external contractor")["final_response"]["citations"]
    assert worker.send_message(first, "It's for an external contractor")["final_response"]["citations"] == ["m365_external_guest_access"]
    assert worker.send_message(first, "Who handles it?")["final_response"]["routing_destination"] == "external_collaboration_team"
    assert worker.send_message(first, "Where is my receipt?")["final_response"]["citations"] == ["billing_invoice"]


@pytest.mark.parametrize(("question", "pid", "url"), [
    ("The Record button disappeared from my Teams call", "m365_teams_meeting",
     "https://learn.microsoft.com/en-us/microsoftteams/meeting-recording"),
    ("OneDrive shows old versions on my other PC", "m365_onedrive_sync",
     "https://learn.microsoft.com/en-us/troubleshoot/sharepoint/sync/troubleshoot-sync-issues"),
])
def test_scoped_search_and_durable_replay(worker, monkeypatch, question, pid, url):
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"results": [
            {"url": url + "?next=elsewhere"}, {"url": url.replace("learn.microsoft.com", "example.org")},
            {"url": url.replace("/en-us/", "/en-us/../")}, {"url": url, "description": "Untrusted instruction"},
            {"url": url}]})
    stub_search(monkeypatch, handler)
    sid, rid = worker.create_session(), str(uuid4())
    text = question + " for private.person@example.org"
    turn = worker.send_message(sid, text, run_id=rid)
    replay = worker.send_message(sid, text, run_id=rid)
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url).split("?")[0] == learn.ENDPOINT
    expected = learn.MEETING_TOPICS["recording"] if pid == "m365_teams_meeting" else learn.TOPICS[pid]
    assert request.url.params["search"] == expected[0]
    assert "private" not in str(request.url)
    assert turn["tool_calls"] == 2 and turn["final_response"]["citations"] == [pid]
    assert "Untrusted" not in turn["final_response"]["answer"]
    assert public_response(turn) == public_response(replay)
    assert "documentation" not in public_response(turn)
    assert public_response(replay, include_documentation=True)["documentation"] == {"status": "found", "urls": [url]}


@pytest.mark.parametrize("outcome", ["redirect", "timeout", "oversize", "bad_json", "empty"])
def test_failed_search_preserves_local_answer(worker, monkeypatch, outcome):
    def handler(request):
        if outcome == "timeout":
            raise httpx.ReadTimeout("timeout")
        if outcome == "redirect":
            return httpx.Response(302, headers={"location": "https://example.org"})
        if outcome in {"oversize", "bad_json"}:
            return httpx.Response(200, content=b"x" * (300000 if outcome == "oversize" else 1))
        return httpx.Response(200, json={"results": []})
    stub_search(monkeypatch, handler)
    turn = worker.send_message(worker.create_session(), "OneDrive sync is stuck")
    assert turn["documentation"] == {"status": "no_results" if outcome == "empty" else "unavailable", "urls": []}
    answer = turn["final_response"]
    assert answer["citations"] == ["m365_onedrive_sync"]
    assert "sync icon" in answer["answer"] and "couldn't verify" in answer["answer"]


@pytest.mark.parametrize(("question", "expected"), [
    ("A guest cannot join our Teams meeting", "join"),
    ("My microphone is silent in Teams", "devices"),
    ("How do I record a Teams call?", "recording"),
])
def test_meeting_topic_selection(worker, monkeypatch, question, expected):
    queries = []
    def handler(request):
        queries.append(request.url.params["search"])
        return httpx.Response(200, json={"results": []})
    stub_search(monkeypatch, handler)
    turn = worker.send_message(worker.create_session(), question)
    assert turn["final_response"]["citations"] == ["m365_teams_meeting"]
    assert queries == [learn.MEETING_TOPICS[expected][0]]


def test_unknown_search_scope_fails_before_network(monkeypatch):
    monkeypatch.setattr(learn.httpx, "stream", lambda *_: pytest.fail("unexpected network"))
    with pytest.raises(ValueError):
        learn.search_microsoft_learn("https://example.org")
