"""Shared objects ("plugs") between AgentWatch components.

Owned by Part C (interface/integration). Tell C before changing anything here.
The dashboard is organised in 4 data blocks; see docs/dashboard-data-contract.md.

  1 Worker metrics        -> WorkerMetrics
  2 History               -> list[HistoryPoint]
  3 Forecast              -> Forecast (+ Backtest)
  4 Supervision & impact  -> SupervisionState, Recommendation, Approval, PromptEval

Conventions
- Timestamps are timezone-aware UTC datetimes.
- Money is USD. A missing value is None (= unavailable), never 0.
- Only agent_role='worker' billable generations count as worker spending.
  agent_role='unknown' is counted separately as "unattributed" and excluded.
- `Forecast` mirrors Part A's issue #1 wire JSON exactly, so
  forecast_adapter.adapt_forecast(payload, contract=Forecast) round-trips unchanged.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field

HORIZON = 10
AGENT_ID = "support-agent"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class Action(str, Enum):
    KEEP = "KEEP"                        # continue with the current configuration
    ROLLBACK_PROMPT = "ROLLBACK_PROMPT"  # return to the tested concise prompt
    PAUSE = "PAUSE"                      # stop the monitored workload after approval


# --------------------------------------------------------------------------- 1. worker metrics
class WorkerMetrics(_Model):
    """Totals over a window for billable worker generations (Part A / ClickHouse)."""
    window_start_utc: datetime
    window_end_utc: datetime
    request_count: int                    # worker generations
    unattributed_count: int = 0           # agent_role='unknown': excluded from worker spend
    cost_usd: Optional[float] = None      # None if no worker call, or any worker call is unpriced
    cost_known_requests: int = 0          # worker calls with a provider cost
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    latency_p50_ms: Optional[float] = None
    latency_p95_ms: Optional[float] = None


# --------------------------------------------------------------------------- 2. history
class HistoryPoint(_Model):
    """One UTC minute of worker activity. Gap-filled: a minute with no data has cost None."""
    minute_utc: datetime
    cost_usd: Optional[float] = None      # None = unavailable (unpriced call, unattributed call, or no data)
    requests: int = 0
    unattributed: int = 0
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    avg_latency_ms: Optional[float] = None
    prompt_version: Optional[str] = None  # dominant worker prompt version in that minute


# --------------------------------------------------------------------------- 3. forecast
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

    @property
    def p10(self) -> list[float]:
        return self.quantiles.p10

    @property
    def p50(self) -> list[float]:
        return self.quantiles.p50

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
    cutoff_utc: Optional[datetime] = None
    timestamps: list[datetime] = Field(default_factory=list)
    actual: list[Optional[float]] = Field(default_factory=list)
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


# --------------------------------------------------------------------------- 4. supervision & impact
class PromptEval(_Model):
    """One prompt version on the fixed ticket set (Part D)."""
    prompt_version: str
    tickets: int
    correct: int
    avg_tokens: Optional[float] = None
    avg_cost_usd: Optional[float] = None
    median_latency_ms: Optional[float] = None

    @property
    def accuracy(self) -> float:
        return self.correct / self.tickets if self.tickets else 0.0


def to_b_evaluations(evals: list[PromptEval], *, min_samples: int | None = None) -> dict:
    """Part B's `evaluations` dict. Missing numbers are left out, never sent as 0."""
    out: dict = {}
    for e in evals:
        version = e.prompt_version.strip().lower()
        if version in ("v1", "v2") and (min_samples is None or e.tickets >= min_samples):
            if e.tickets:
                out[f"accuracy_{version}"] = e.accuracy
            if e.avg_cost_usd is not None:
                out[f"avg_cost_{version}"] = e.avg_cost_usd
    return out


class Recommendation(_Model):
    """Part B's recommendation dict (src/supervisor/supervisor.py:recommend)."""
    model_config = ConfigDict(frozen=True, extra="allow")   # keeps B's `context`
    recommendation_id: str
    forecast_id: str
    agent_id: str
    created_at: datetime
    cutoff_timestamp: datetime
    current_prompt: str                   # "V1" | "V2"
    target_prompt: Optional[str] = None
    status: str                           # PENDING | EXECUTED | REJECTED
    action: Action
    reason: str
    predicted_total: Optional[float] = None          # sum of the ten P50 values (USD)
    budget_usd_next_10_min: Optional[float] = None
    trace_url: Optional[str] = None


class Approval(_Model):
    """One decision event (Part B audit log)."""
    recommendation_id: str
    approved: bool
    timestamp: datetime
    execution_result: str                 # EXECUTED | REJECTED | …
    decided_by: str = "operator"
    action: Optional[str] = None


class BudgetCheck(_Model):
    """Part B's rule: the forecast P50 total for the next 10 minutes vs the operator's
    budget for that window. at_risk is None when no forecast is available.
    Recorded spend is context only (it may be unavailable)."""
    budget_usd_next_10_min: float
    forecast_p50_usd: Optional[float] = None
    forecast_p90_usd: Optional[float] = None
    spend_usd: Optional[float] = None
    at_risk: Optional[bool] = None        # P50 total > budget (what the supervisor uses)
    p90_at_risk: Optional[bool] = None    # conservative view, shown next to it
    reason: str = ""


def budget_check(budget_usd_next_10_min: float, forecast: Optional[Forecast],
                 spend_usd: Optional[float] = None) -> BudgetCheck:
    base = dict(budget_usd_next_10_min=budget_usd_next_10_min, spend_usd=spend_usd)
    if forecast is None:
        return BudgetCheck(**base, reason="unavailable: no forecast yet")
    p50, p90 = forecast.total_p50, forecast.total_p90
    return BudgetCheck(**base, forecast_p50_usd=p50, forecast_p90_usd=p90,
                       at_risk=p50 > budget_usd_next_10_min,
                       p90_at_risk=p90 > budget_usd_next_10_min,
                       reason="conditional on the workload continuing unchanged")


class SupervisionState(_Model):
    agent_id: str = AGENT_ID
    active_prompt: Optional[str] = None   # V1 | V2
    paused: bool = False
    pending: Optional[Recommendation] = None
    latest: Optional[Recommendation] = None   # most recent recommendation (any status)
    decisions: list[Approval] = Field(default_factory=list)
