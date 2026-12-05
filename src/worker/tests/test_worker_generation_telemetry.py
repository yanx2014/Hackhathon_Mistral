from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from agentwatch_support.model import SupportModel
from agentwatch_support.schemas import AgentStep
from agentwatch_support.skills import CustomerSupportSkill


@pytest.mark.parametrize("version, label, supplied_cost, parsed, expected_cost", [
    ("support-v1", "V1", None, True, None),
    ("support-v2", "V2", 0.00025, True, 0.00025),
    ("support-v2", "V2", 0.0, False, 0.0),
])
def test_worker_generation_keeps_real_usage_and_role(
    monkeypatch, version, label, supplied_cost, parsed, expected_cost,
):
    expected = AgentStep(
        action="lookup_policy", reason="Retrieve evidence.", policy_id="billing_double_charge",
    )
    starts, updates, requests = [], [], []

    @contextmanager
    def scope(**kwargs):
        starts.append(kwargs)
        yield SimpleNamespace(update=lambda **payload: updates.append(payload))

    class FakeMistral:
        def __init__(self, *, api_key):
            self.chat = SimpleNamespace(complete=self.complete)

        @staticmethod
        def complete(**req):
            requests.append(req)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=expected.model_dump_json() if parsed else "{broken"))],
                model="mistral-large-4-0",
                usage=SimpleNamespace(prompt_tokens=30, completion_tokens=12,
                                      prompt_tokens_details={"cached_tokens": 10},
                                      total_tokens=47, total_cost_usd=supplied_cost),
            )

    monkeypatch.setenv("MISTRAL_API_KEY", "fake-test")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "fake-public")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "fake-secret")
    monkeypatch.setattr("mistralai.client.Mistral", FakeMistral)
    monkeypatch.setattr("langfuse.get_client", lambda: SimpleNamespace(start_as_current_observation=scope))

    model = SupportModel(CustomerSupportSkill.load())
    step, metrics = model.decide({
        "ticket_id": "TEST-TELEMETRY", "ticket_text": "I was charged twice.",
        "mode": "live", "prompt_version": version, "retries": 0, "run_id": "run-1",
    })

    assert len(requests) == len(starts) == len(updates) == 1
    assert requests[0]["retries"].strategy == "none"
    assert starts[0]["as_type"] == "generation"
    assert starts[0]["metadata"]["agent_role"] == updates[0]["metadata"]["agent_role"] == "worker"
    assert starts[0]["metadata"]["prompt_version"] == updates[0]["metadata"]["prompt_version"] == label
    assert all(updates[0]["metadata"][key] == value for key, value in starts[0]["metadata"].items())
    assert updates[0]["usage_details"] == {"input": 20, "input_cached": 10, "output": 12, "total": 47}
    assert (metrics.input_tokens, metrics.output_tokens, metrics.total_tokens) == (30, 12, 47)
    assert ("cost_details" not in updates[0] if expected_cost is None else
            updates[0]["cost_details"] == {"total": expected_cost})
    assert updates[0]["metadata"]["cost_source"] == (
        "langfuse_pricing_if_matched" if expected_cost is None else "provider_usd"
    )
    assert ("input" not in starts[0]) and ("output" not in updates[0])
    assert step.action == ("lookup_policy" if parsed else "escalate")


def test_unknown_usage_and_unitless_cost_are_not_fabricated():
    from agentwatch_support.model import _provider_cost_usd, _provider_usage

    response = SimpleNamespace(usage=SimpleNamespace(total_cost=0.123, prompt_tokens=None,
                                                        completion_tokens=True, total_tokens=-1))
    assert _provider_usage(response) == {}
    assert _provider_cost_usd(response) is None
