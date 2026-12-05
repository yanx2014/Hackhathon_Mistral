"""Monitored support agent for AgentWatch Track 5.

Run without credentials using --mode mock. Use --mode live after adding the
Mistral and Langfuse credentials from the hackathon.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from typing import Any

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


POLICY: dict[str, dict[str, str]] = {
    "billing": {"default_priority": "medium", "route": "billing_team"},
    "account_access": {"default_priority": "high", "route": "identity_team"},
    "service_outage": {"default_priority": "critical", "route": "incident_team"},
    "subscription": {"default_priority": "medium", "route": "retention_team"},
    "product_help": {"default_priority": "low", "route": "support_team"},
    "security": {"default_priority": "critical", "route": "security_team"},
    "performance": {"default_priority": "high", "route": "engineering_team"},
    "data_issue": {"default_priority": "high", "route": "engineering_team"},
}

V1_PROMPT = """You classify support tickets.
Use the supplied policy and return only JSON with category, priority, route,
and reason. Choose values present in the policy. Keep reason under 18 words."""

# V2 intentionally repeats context to create a measurable token-cost regression.
# Its decision requirements remain identical to V1 for a fair comparison.
V2_PROMPT = """You are an enterprise support-ticket classification assistant.
Read every instruction carefully. Your responsibility is to examine a customer
support request, determine the correct category, determine the appropriate
priority, determine the correct internal routing destination, and explain the
decision briefly. Accuracy and consistency matter. Do not invent categories.
Do not invent priorities. Do not invent routing destinations. Use only values
present in the supplied policy. Review the supplied policy before answering.
Review the ticket before answering. Check that the selected category exists in
the policy. Check that the selected priority is justified. Check that the route
matches the category. Return only valid JSON with exactly category, priority,
route, and reason. Keep the reason under 18 words.

Reminder: examine the request, use only the policy, select a category, select a
priority, select a route, verify the decision, and return only the required JSON.
Reminder again: the output must contain category, priority, route, and reason.
"""


@dataclass
class Classification:
    ticket_id: str
    category: str
    priority: str
    route: str
    reason: str
    prompt_version: str
    model: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    latency_seconds: float
    mode: str


def get_prompt(version: str) -> str:
    version = version.upper()
    if version == "V1":
        return V1_PROMPT
    if version == "V2":
        return V2_PROMPT
    raise ValueError(f"Unknown prompt version: {version}")


def lookup_policy() -> dict[str, dict[str, str]]:
    """Local tool exposed to the monitored agent."""
    return POLICY


def _estimate_tokens(text: str) -> int:
    # This is deliberately labelled as an estimate and is only for mock mode.
    return max(1, round(len(re.findall(r"\w+|[^\w\s]", text)) * 1.3))


def _mock_decision(ticket_text: str) -> dict[str, str]:
    text = ticket_text.lower()
    rules = [
        (("admin access", "administrator", "unauthor", "security"), "security"),
        (("unavailable", "outage", "whole company"), "service_outage"),
        (("sign in", "password", "login"), "account_access"),
        (("slow", "latency", "performance"), "performance"),
        (("missing", "lost", "disappear"), "data_issue"),
        (("charged", "invoice", "payment"), "billing"),
        (("cancel", "renewal"), "subscription"),
        (("seats", "upgrade", "add users"), "subscription"),
        (("how", "export", "help"), "product_help"),
    ]
    category = "product_help"
    for keywords, candidate in rules:
        if any(keyword in text for keyword in keywords):
            category = candidate
            break
    policy = POLICY[category]
    route = "sales_team" if category == "subscription" and "seat" in text else policy["route"]
    priority = "low" if category == "subscription" and "seat" in text else policy["default_priority"]
    return {
        "category": category,
        "priority": priority,
        "route": route,
        "reason": "Ticket matched the configured routing policy.",
    }


def _validate_decision(decision: dict[str, Any]) -> dict[str, str]:
    required = {"category", "priority", "route", "reason"}
    if set(decision) != required:
        raise ValueError(f"Decision must contain exactly {sorted(required)}")
    category = str(decision["category"])
    priority = str(decision["priority"])
    route = str(decision["route"])
    if category not in POLICY:
        raise ValueError(f"Unknown category: {category}")
    allowed_priorities = {"low", "medium", "high", "critical"}
    allowed_routes = {item["route"] for item in POLICY.values()} | {"sales_team"}
    if priority not in allowed_priorities:
        raise ValueError(f"Unknown priority: {priority}")
    if route not in allowed_routes:
        raise ValueError(f"Unknown route: {route}")
    return {key: str(decision[key]) for key in required}


def _content_to_text(content: Any) -> str:
    """Normalize Mistral SDK string or typed text-chunk content."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for chunk in content:
            if isinstance(chunk, str):
                parts.append(chunk)
                continue
            if isinstance(chunk, dict):
                text = chunk.get("text")
            else:
                text = getattr(chunk, "text", None)
            if isinstance(text, str):
                parts.append(text)
        if parts:
            return "".join(parts)
    raise TypeError(
        "Mistral returned no final text content. "
        f"Content type={type(content).__name__}; raw={content!r}"
    )


def _langfuse_generation(model: str, prompt_version: str, messages: list[dict[str, str]]):
    """Return a real Langfuse context when configured, otherwise a no-op."""
    if not os.getenv("LANGFUSE_PUBLIC_KEY") or not os.getenv("LANGFUSE_SECRET_KEY"):
        return nullcontext(None)
    try:
        from langfuse import get_client
    except ImportError as exc:
        raise RuntimeError("Install requirements.txt to enable Langfuse") from exc
    client = get_client()
    return client.start_as_current_observation(
        name="support-ticket-classification",
        as_type="generation",
        model=model,
        input=messages,
        metadata={"agent": "support_worker", "prompt_version": prompt_version},
    )


def classify_ticket(
    ticket_id: str,
    ticket_text: str,
    prompt_version: str = "V2",
    mode: str = "mock",
) -> Classification:
    """Classify one ticket and return measurable execution metadata."""
    prompt_version = prompt_version.upper()
    prompt = get_prompt(prompt_version)
    model = os.getenv("MISTRAL_MODEL", "mistral-large-4-0")
    policy_json = json.dumps(lookup_policy(), sort_keys=True)
    user_message = f"POLICY:\n{policy_json}\n\nTICKET {ticket_id}:\n{ticket_text}"
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user_message},
    ]

    start = time.perf_counter()
    trace_context = (
        _langfuse_generation(model, prompt_version, messages)
        if mode == "live"
        else nullcontext(None)
    )
    with trace_context as generation:
        if mode == "mock":
            decision = _mock_decision(ticket_text)
            input_tokens = _estimate_tokens(prompt + user_message)
            output_text = json.dumps(decision)
            output_tokens = _estimate_tokens(output_text)
        elif mode == "live":
            api_key = os.getenv("MISTRAL_API_KEY")
            if not api_key:
                raise RuntimeError("MISTRAL_API_KEY is required for --mode live")
            try:
                from mistralai.client import Mistral
                from pydantic import BaseModel
            except ImportError as exc:
                raise RuntimeError("Install requirements.txt to use live mode") from exc

            class TicketDecision(BaseModel):
                category: str
                priority: str
                route: str
                reason: str

            response = Mistral(api_key=api_key).chat.parse(
                model=model,
                messages=messages,
                temperature=0,
                max_tokens=1024,
                reasoning_effort="low",
                response_format=TicketDecision,
            )
            parsed = response.choices[0].message.parsed
            if parsed is None:
                choice = response.choices[0]
                raise ValueError(
                    "Mistral returned no parsed ticket decision. "
                    f"finish_reason={choice.finish_reason!r}; "
                    f"content={choice.message.content!r}"
                )
            decision = parsed.model_dump()
            output_text = json.dumps(decision)
            input_tokens = int(response.usage.prompt_tokens)
            output_tokens = int(response.usage.completion_tokens)
        else:
            raise ValueError("mode must be 'mock' or 'live'")

        decision = _validate_decision(decision)
        total_tokens = input_tokens + output_tokens
        if generation is not None:
            generation.update(
                output=decision,
                usage_details={
                    "input": input_tokens,
                    "output": output_tokens,
                    "total": total_tokens,
                },
                metadata={"agent": "support_worker", "prompt_version": prompt_version},
            )

    latency = time.perf_counter() - start
    return Classification(
        ticket_id=ticket_id,
        category=decision["category"],
        priority=decision["priority"],
        route=decision["route"],
        reason=decision["reason"],
        prompt_version=prompt_version,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        latency_seconds=round(latency, 4),
        mode=mode,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one AgentWatch support-worker call")
    parser.add_argument("--ticket-id", default="DEMO-1")
    parser.add_argument("--ticket", default="I was charged twice for my subscription.")
    parser.add_argument("--prompt", choices=("V1", "V2"), default="V2")
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    args = parser.parse_args()
    result = classify_ticket(args.ticket_id, args.ticket, args.prompt, args.mode)
    print(json.dumps(asdict(result), indent=2))


if __name__ == "__main__":
    main()
