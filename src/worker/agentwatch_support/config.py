"""Configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    model: str = os.getenv("MISTRAL_MODEL", "mistral-large-4-0")
    context_chars: int = int(os.getenv("AGENTWATCH_CONTEXT_CHARS", "18000"))
    max_model_calls: int = 4
    max_tool_calls: int = 4
    max_corrections: int = 1
    max_ticket_chars: int = 4_000


SETTINGS = Settings()
