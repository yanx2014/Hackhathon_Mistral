"""Shared objects ("plugs") between AgentWatch components.

Owned by C (interface/integration). Tell C before changing anything here:
ingest.py, forecast.py, supervisor.py, controls.py, worker.py, evaluate.py and
app.py all depend on these shapes.

Conventions
- Timestamps are timezone-aware UTC datetimes.
- Money is USD (float). Missing cost is None (= unknown), never 0.
- Durations are in milliseconds.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Literal, Optional


class Action(str, Enum):
    KEEP = "KEEP"                        # continue with the current configuration
    ROLLBACK_PROMPT = "ROLLBACK_PROMPT"  # return to the tested concise prompt
    PAUSE = "PAUSE"                      # stop the monitored workload after approval


Role = Literal["worker", "supervisor"]


@dataclass(frozen=True)
class Observation:
    """One Langfuse observation (A: ingest.py -> ClickHouse)."""
    id: str
    trace_id: str
    timestamp: datetime
    role: Role
    model: str
    prompt_version: str          # e.g. "v1", "v2"
    input_tokens: int
    output_tokens: int
    cost_usd: Optional[float]    # None = unknown
    duration_ms: float
    success: bool

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class MinuteSummary:
    """One-minute rollup of *worker* observations (A: ClickHouse query)."""
    minute: datetime
    runs: int
    tokens: int
    cost_usd: float
    avg_duration_ms: float       # root-run duration, not summed tool spans
    prompt_version: str          # dominant version in that minute


@dataclass(frozen=True)
class Forecast:
    """A saved Timestral forecast (A: forecast.py)."""
    id: str
    created_at: datetime
    cutoff: datetime             # last observed minute used as input
    metric: str                  # "cost_usd_per_min" (primary)
    model: str                   # Timestral model size/name
    timestamps: list[datetime]
    p50: list[float]
    p10: Optional[list[float]] = None
    p90: Optional[list[float]] = None

    @property
    def total_p50(self) -> float:
        return float(sum(self.p50))

    @property
    def total_p90(self) -> Optional[float]:
        return float(sum(self.p90)) if self.p90 else None


@dataclass(frozen=True)
class PromptEval:
    """Result of running one prompt version on the fixed ticket set (D: evaluate.py)."""
    prompt_version: str
    tickets: int
    correct: int
    avg_tokens: float
    avg_cost_usd: float
    median_latency_ms: float

    @property
    def accuracy(self) -> float:
        return self.correct / self.tickets if self.tickets else 0.0


@dataclass(frozen=True)
class Recommendation:
    """Structured output of the Mistral Large 4 supervisor, validated by Python (B)."""
    id: str
    created_at: datetime
    action: Action
    current_prompt_version: str
    proposed_prompt_version: Optional[str]
    explanation: str
    forecast_id: str
    evidence: list[PromptEval] = field(default_factory=list)
    trace_url: Optional[str] = None  # Langfuse trace of the supervisor run


@dataclass(frozen=True)
class Approval:
    """Human decision on a recommendation (B: controls.py)."""
    recommendation_id: str
    approved: bool
    timestamp: datetime
    execution_result: str        # e.g. "applied", "rejected: no change", "already applied"
    decided_by: str = "operator"


@dataclass(frozen=True)
class Backtest:
    """Frozen chronological holdout test (A)."""
    forecast_id: str
    cutoff: datetime
    timestamps: list[datetime]   # the holdout minutes
    actual: list[float]
    predicted: list[float]       # Timestral p50
    baseline: list[float]        # previous-5-min average repeated forward
    predicted_p10: Optional[list[float]] = None
    predicted_p90: Optional[list[float]] = None
    history_timestamps: list[datetime] = field(default_factory=list)
    history: list[float] = field(default_factory=list)  # training input shown for context

    @staticmethod
    def _mae(a: list[float], b: list[float]) -> float:
        return sum(abs(x - y) for x, y in zip(a, b)) / len(a) if a else 0.0

    @property
    def mae_model(self) -> float:
        return self._mae(self.actual, self.predicted)

    @property
    def mae_baseline(self) -> float:
        return self._mae(self.actual, self.baseline)
