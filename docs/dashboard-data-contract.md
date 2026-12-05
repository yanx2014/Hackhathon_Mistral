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
recommend(forecast_b, decision_context, evaluations=None, *, min_quality_samples=None) -> dict
Controls(path).init_worker(agent_id) / get_worker(agent_id) / register(rec) / decide(id, *, approved, actor)
```

- The dashboard reads A's persisted nine-field forecast in LIVE. The separate seven-field
  context follows [Part B's schema](../src/supervisor/README.md): worker ID, active prompt
  (`V1`/`V2`), next-ten-minute budget, recent cost rate, measured accuracy and its sample
  size, and approved quality floor. The recent rate averages only known costs among the
  last five minute buckets. No known costs means null, not zero.
- Set `AGENTWATCH_QUALITY_MINIMUM` to the team's agreed accuracy floor (0–1) in LIVE.
  Set `AGENTWATCH_MIN_QUALITY_SAMPLES` only once the team has agreed a positive minimum;
  otherwise quality-driven actions and rollback stay unavailable. SAMPLE uses a 0.90
  floor and 10 fixture tickets and never calls Langfuse, ClickHouse or Mistral for decisions.
- Budget risk uses only the next-ten-minute P50 total, strictly greater than the budget;
  historical spend and P90 are not added. The request stays disabled while the forecast
  or worker spend is unavailable.
- Wait for a live cutoff to start. Request and approve within the controls TTL (120 s)
  of that cutoff. Use a separate forecast ID for the mature ten-minute backtest.
  The state DB is `AGENTWATCH_STATE_DB` (default `agentwatch.db`); use the same absolute
  path for dashboard and worker on the demo host. SAMPLE uses a separate temporary DB.

## Part D: `src/worker/evaluate.py`

```python
def get_prompt_evals() -> list[dict]:
    """Block 4 before/after. One PromptEval per prompt version on the same ticket set:
    prompt_version: 'v1'|'v2', tickets: int, correct: int,
    avg_tokens: float | None, avg_cost_usd: float | None, median_latency_ms: float | None"""
```
The dashboard converts these to B's `{accuracy_v1, accuracy_v2, avg_cost_v1, avg_cost_v2}` using
`contracts.to_b_evaluations`. Missing numbers are left out, not set to 0.

## Local demo without live data

1. Install `requirements.txt` and launch `python -m streamlit run src/dashboard/app.py`
   without ClickHouse credentials (or set `AGENTWATCH_FORCE_SAMPLE=1`). Select **demo: full story**.
   The dashboard SAMPLE series, old illustrative holdout example, and decisions are fixtures,
   not model or worker performance. With the demo budget below its ten-minute P50 total,
   request a recommendation, then explicitly approve or reject. Approval changes V2 to V1
   in the temporary SQLite DB; rejection leaves V2 unchanged. Reset sample approvals to repeat.
2. Separately, install the native CPU Torch wheel and `requirements-agentwatch.txt`. Run
   `python demo_timestral_synthetic.py` from the repository root. This runs pinned Timestral-5M
   on 60 fixture minutes (2 masked), converts P50 through A → B, and validates a synthetic
   recommendation and rejection in temporary SQLite. The labelled JSON is local only;
   no hosted calls, no persistence, and no use of the live `--for-b` export.
