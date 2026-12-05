from __future__ import annotations

from types import SimpleNamespace

from agentwatch_support.model import SupportModel
from agentwatch_support.schemas import AgentStep
from agentwatch_support.skills import CustomerSupportSkill


def test_live_path_uses_native_mistral_structured_output(monkeypatch) -> None:
    expected = AgentStep(
        action="lookup_policy",
        reason="Retrieve exact evidence.",
        policy_id="billing_double_charge",
    )
    captured = {}

    class FakeChat:
        def complete(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=expected.model_dump_json()))],
                usage=SimpleNamespace(prompt_tokens=30, completion_tokens=12),
            )

    class FakeMistral:
        def __init__(self, api_key: str):
            assert api_key == "test-key"
            self.chat = FakeChat()

    monkeypatch.setenv("MISTRAL_API_KEY", "test-key")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.setattr("mistralai.client.Mistral", FakeMistral)

    model = SupportModel(CustomerSupportSkill.load())
    step, metrics = model.decide(
        {
            "ticket_id": "TEST-LIVE-CONTRACT",
            "ticket_text": "I was charged twice.",
            "mode": "live",
            "model_calls": 0,
        }
    )
    assert step == expected
    assert metrics.total_tokens == 42
    from mistralai.extra.utils.response_format import response_format_from_pydantic_model
    assert captured["response_format"] == response_format_from_pydantic_model(AgentStep)
    assert captured["reasoning_effort"] == "low"
    assert captured["max_tokens"] == 1024
