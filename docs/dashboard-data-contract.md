# AgentWatch dashboard data contract (Part C)

The dashboard (`src/dashboard/app.py`) has **4 data blocks**. Each block reads one function.
The models are defined in `src/common/contracts.py`. Return either the model or a plain `dict` with the same fields; the dashboard validates it either way.

## Rules for all blocks
- All timestamps are **UTC** and timezone-aware.
- **Missing means `None`** ("unavailable" in the UI). Never use 0 for a missing cost, token count or latency.
- **Worker spending** = billable generations with `agent_role='worker'` only.
  `agent_role='unknown'` is counted separately as `unattributed`, and is **never** worker spend.
  The supervisor's own calls are excluded.
- A window or minute where any worker call is unpriced has `cost_usd=None`.
- **History** follows the same rule as `ingest.get_minute_series` (the forecast input). If a minute has any
  unattributed or unpriced billable call, or no captured calls at all, its worker cost is `None`.

## Part A: `src/forecasting/dashboard_data.py` (`ch` = `clickhouse_connect` client)

```python
def get_worker_metrics(ch, *, start_utc: datetime, end_utc: datetime,
                       database: str | None = None) -> dict:
    """Block 1. WorkerMetrics over [start_utc, end_utc):
    window_start_utc, window_end_utc,
    request_count: int,              # worker billable generations
    unattributed_count: int,         # agent_role='unknown', excluded
    cost_usd: float | None,          # None if no worker call or any is unpriced
    cost_known_requests: int,
    input_tokens: int | None, output_tokens: int | None,
    latency_p50_ms: float | None, latency_p95_ms: float | None"""

def get_cost_history(ch, *, start_utc: datetime, end_utc: datetime,
                     database: str | None = None) -> list[dict]:
    """Block 2. One HistoryPoint per minute start in [start_utc, end_utc), gap-filled, ascending:
    minute_utc, cost_usd: float | None, requests: int, unattributed: int,
    input_tokens: int | None, output_tokens: int | None,
    avg_latency_ms: float | None, prompt_version: str | None"""

def get_latest_forecast(ch, *, include_fixture: bool = False,
                        database: str | None = None) -> dict | None:
    """Block 3. Newest saved forecast in the issue #1 JSON (as written by forecast_next_minutes):
    forecast_id, cutoff_utc, metric, unit, future_timestamps_utc[10],
    quantiles{p10,p50,p90}[10], model_name, model_revision, created_at_utc,
    input_window{..., baseline{name,value,n}}, source. Only source='langfuse' unless include_fixture.
    None if nothing saved yet."""
```

Until this module exists, `src/dashboard/backend.py` runs the **reference SQL** `WORKER_METRICS_SQL` and
`HISTORY_SQL` (in `backend.py`, and also shown in the dashboard's Evidence panel) against `agentwatch_observations`. It
uses the same latest-snapshot dedupe as `ingest.py`. Part A can copy these into `dashboard_data.py` and take ownership.

Part A functions the dashboard already uses unchanged:
`agentwatch_connections.open_clickhouse()`, `forecast.backtest(ch, forecast, *, as_of_utc)`,
`ingest.get_minute_series(ch, *, cutoff_utc, lookback_minutes, as_of_utc)`,
`forecast_adapter.load_part_b_forecast(ch, forecast_id)`, `forecast_adapter.to_part_b_forecast(payload)`.

## Part B: `src/supervisor/` (used as it is)

```python
recommend(forecast_b, current_cost, budget, current_prompt, evaluations, *, decider=call_mistral) -> dict
Controls(path).init_worker(agent_id) / get_worker(agent_id) / register(rec) / decide(id, *, approved, actor)
```
- The dashboard's **Ask supervisor** button calls `recommend()` with:
  - `load_part_b_forecast` for the newest langfuse forecast
  - the block 1 worker `cost_usd`
  - the operator's budget
  - the active prompt
  - `to_b_evaluations(get_prompt_evals())`
- It then calls `Controls.register()`. The button stays disabled while spend or forecast is unavailable, so no 0 is ever sent in place of an unknown value.
- The state DB is `AGENTWATCH_STATE_DB`, defaulting to `agentwatch.db`. SAMPLE mode uses a temporary DB.
- **Request to B:** add `Controls.list_recommendations()` and `Controls.history()`. Until then the dashboard reads the
  `recommendations` and `audit` tables read-only.
- **Note for B and A:** `Controls` rejects recommendations whose forecast cutoff is older than `ttl_seconds` (120 s).
  So the live demo needs a forecast saved within the last 2 minutes before you click "Ask supervisor".

## Part D: `src/worker/evaluate.py`

```python
def get_prompt_evals() -> list[dict]:
    """Block 4 before/after. One PromptEval per prompt version on the same ticket set:
    prompt_version: 'v1'|'v2', tickets: int, correct: int,
    avg_tokens: float | None, avg_cost_usd: float | None, median_latency_ms: float | None"""
```
The dashboard converts these to B's `{accuracy_v1, accuracy_v2, avg_cost_v1, avg_cost_v2}` using
`contracts.to_b_evaluations`. Missing numbers are left out, not set to 0.
