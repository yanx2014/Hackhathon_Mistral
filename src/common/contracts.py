"""Shared objects ("plugs") between AgentWatch components.

Owned by Part C (interface/integration). Tell C before changing anything here.

Conventions
- Timestamps are timezone-aware UTC datetimes.
- Money is USD (float). Missing cost is None (= unknown), never 0.
- Durations are in milliseconds.
- `Forecast` mirrors Part A's issue #1 wire JSON exactly, so A can call
  `forecast_next_minutes(..., make_forecast=Forecast.model_validate)` and
  `forecast_adapter.adapt_forecast(payload, contract=Forecast)` round-trips unchanged.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field

HORIZON = 10


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class Action(str, Enum):
    KEEP = "KEEP"                        # continue with the current configuration
    ROLLBACK_PROMPT = "ROLLBACK_PROMPT"  # return to the tested concise prompt
    PAUSE = "PAUSE"                      # stop the monitored workload after approval


Role = Literal["worker", "supervisor", "unknown"]


# --------------------------------------------------------------------------- data (A, D)
class Observation(_Model):
    """One Langfuse observation as stored in ClickHouse `agentwatch_observations` (A)."""
    id: str
    trace_id: str
    timestamp: datetime
    role: Role
    model: str
    prompt_version: str
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cost_usd: Optional[float] = None     # None = unknown
    duration_ms: Optional[float] = None
    success: Optional[bool] = None


class MinuteSummary(_Model):
    """One-minute rollup of billable *worker* generations."""
    minute: datetime
    runs: int
    tokens: Optional[int] = None
    cost_usd: Optional[float] = None     # None = at least one billable call had unknown cost
    avg_duration_ms: Optional[float] = None
    prompt_version: Optional[str] = None  # dominant version in that minute

    @property
    def unknown_cost(self) -> bool:
        return self.cost_usd is None


# --------------------------------------------------------------------------- forecast (A)
class Baseline(_Model):
    model_config = ConfigDict(frozen=True, extra="allow")
    name: str
    value: float
    n: int


class InputWindow(_Model):
    # Timestamps stay strings so the wire JSON round-trips byte-identical for A's adapter.
    model_config = ConfigDict(frozen=True, extra="allow")
    start_utc: str
    end_exclusive_utc: str
    minutes: int
    observed_minutes: int
    missing_minutes: int
    baseline: Baseline


class Quantiles(_Model):
    p10: list[float] = Field(min_length=HORIZON, max_length=HORIZON)
    p50: list[float] = Field(min_length=HORIZON, max_length=HORIZON)
    p90: list[float] = Field(min_length=HORIZON, max_length=HORIZON)


class Forecast(_Model):
    """A saved Timestral forecast: Part A issue #1 wire format."""
    forecast_id: str
    cutoff_utc: datetime                  # first forecast minute; inputs end strictly before it
    metric: str                           # "worker_cost_usd_per_minute"
    unit: str                             # "USD/min"
    future_timestamps_utc: list[datetime] = Field(min_length=HORIZON, max_length=HORIZON)
    quantiles: Quantiles
    model_name: str
    model_revision: str
    created_at_utc: datetime
    input_window: InputWindow
    source: Literal["langfuse", "fixture"]

    # convenience for the UI (not part of the wire)
    @property
    def p50(self) -> list[float]:
        return self.quantiles.p50

    @property
    def p10(self) -> list[float]:
        return self.quantiles.p10

    @property
    def p90(self) -> list[float]:
        return self.quantiles.p90

    @property
    def total_p50(self) -> float:
        return float(sum(self.quantiles.p50))

    @property
    def total_p90(self) -> float:
        return float(sum(self.quantiles.p90))


class Backtest(_Model):
    """Part A `forecast.backtest()` metrics, plus per-minute arrays for the chart."""
    forecast_id: str
    source: str
    protocol: str                         # prospective_candidate | chronological_replay | fixture
    as_of_utc: datetime
    n_observed: int
    n_targets: int
    mae_usd_per_min: float
    baseline_mae_usd_per_min: float
    actual_total_usd_observed_minutes: float
    predicted_total_usd_observed_minutes: float
    baseline_total_usd_observed_minutes: float
    p10_p90_coverage: float
    # chart data (filled by the dashboard backend)
    cutoff_utc: Optional[datetime] = None
    timestamps: list[datetime] = Field(default_factory=list)
    actual: list[Optional[float]] = Field(default_factory=list)   # None = unknown minute
    predicted: list[float] = Field(default_factory=list)
    predicted_p10: list[float] = Field(default_factory=list)
    predicted_p90: list[float] = Field(default_factory=list)
    baseline: list[float] = Field(default_factory=list)
    history_timestamps: list[datetime] = Field(default_factory=list)
    history: list[Optional[float]] = Field(default_factory=list)

    @computed_field
    @property
    def model_beats_baseline(self) -> bool:
        return self.mae_usd_per_min <= self.baseline_mae_usd_per_min


# --------------------------------------------------------------------------- evaluation (D)
class PromptEval(_Model):
    """Result of running one prompt version on the fixed ticket set."""
    prompt_version: str
    tickets: int
    correct: int
    avg_tokens: float
    avg_cost_usd: Optional[float]
    median_latency_ms: float

    @property
    def accuracy(self) -> float:
        return self.correct / self.tickets if self.tickets else 0.0


# --------------------------------------------------------------------------- supervisor (B)
class Recommendation(_Model):
    """Structured output of the Mistral Large 4 supervisor, validated by Python."""
    id: str
    created_at: datetime
    action: Action
    current_prompt_version: str
    proposed_prompt_version: Optional[str] = None
    explanation: str
    forecast_id: str
    evidence: list[PromptEval] = Field(default_factory=list)
    trace_url: Optional[str] = None       # Langfuse trace of the supervisor run


class Approval(_Model):
    """Human decision on a recommendation."""
    recommendation_id: str
    approved: bool
    timestamp: datetime
    execution_result: str                 # "applied: …", "rejected: no change", "already decided: no change"
    decided_by: str = "operator"
