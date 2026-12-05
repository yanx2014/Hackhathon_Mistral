"""Small lifecycle hooks for auditability and safe tool execution."""

from __future__ import annotations

from typing import Any

from .config import SETTINGS
from .guardrails import validate_ticket
from .tools import ALLOWED_TOOLS


def before_agent(state: dict[str, Any]) -> dict[str, Any]:
    return {"ticket_text": validate_ticket(state["ticket_text"])}


def before_model(state: dict[str, Any]) -> None:
    if state.get("model_calls", 0) >= SETTINGS.max_model_calls:
        raise RuntimeError("Model-call budget exhausted")


def after_model(state: dict[str, Any], usage: dict[str, int]) -> dict[str, Any]:
    previous = state.get("token_usage", {"input": 0, "output": 0, "total": 0})
    return {
        "model_calls": state.get("model_calls", 0) + 1,
        "token_usage": {
            "input": previous.get("input", 0) + usage.get("input", 0),
            "output": previous.get("output", 0) + usage.get("output", 0),
            "total": previous.get("total", 0) + usage.get("total", 0),
        },
    }


def before_tool(state: dict[str, Any], tool_name: str) -> None:
    if tool_name not in ALLOWED_TOOLS and tool_name != "search_microsoft_learn":
        raise ValueError(f"Blocked non-allowlisted tool: {tool_name}")
    if state.get("tool_calls", 0) >= SETTINGS.max_tool_calls:
        raise RuntimeError("Tool-call budget exhausted")


def after_tool(state: dict[str, Any]) -> dict[str, int]:
    return {"tool_calls": state.get("tool_calls", 0) + 1}
