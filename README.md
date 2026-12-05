# AgentWatch: Track 5 "Agents watching agents"

Forecast an AI support agent's running cost with **Timestral**. **Mistral Large 4** recommends a fix
(KEEP / ROLLBACK_PROMPT / PAUSE), a **human approves** it, and we measure the result. Traces go to
**Langfuse** and data and forecasts go to **ClickHouse**.

## Run the dashboard (Part C)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # fill in locally, never commit
streamlit run src/dashboard/app.py
python -m unittest discover -s tests -v
```

Optional: set `LANGFUSE_PROJECT_ID` in `.env` so trace links open directly in the project.

## Layout

| Path | Owner | Role |
|---|---|---|
| `src/common/contracts.py` | C | Shared Pydantic models. `Forecast` is Part A's issue #1 wire JSON, so A's `adapt_forecast(payload, contract=Forecast)` round-trips unchanged |
| `src/dashboard/app.py` | C | Streamlit dashboard |
| `src/dashboard/backend.py` | C | The only place the UI gets data from: ClickHouse queries plus adapters over A, B and D |
| `src/dashboard/sample_data.py` | C | **Sample data only**, used until the real parts are connected. The UI shows a `SAMPLE DATA` badge with the reason |
| `src/forecasting/` | A | Langfuse to ClickHouse sync, Timestral forecast, backtest (`ingest.py`, `forecast.py`, `agentwatch_connections.py`) |
| `src/supervisor/` | B | Mistral recommendation, validation, approval/rollback |
| `src/worker/` | D | Support agent, v1/v2 prompt evaluation |

## How the dashboard connects to each part
`backend.py` looks for each module under `src/` first (e.g. `src.forecasting.forecast`), then at the
repo root (`forecast`), so Part A's code works before and after it moves into `src/`.

| Part | What the dashboard uses |
|---|---|
| A | `agentwatch_connections.open_clickhouse()`; tables `agentwatch_observations` and `agentwatch_forecasts`; `forecast.backtest(ch, forecast, as_of_utc=…)`; `ingest.get_minute_series(ch, …)` |
| B | `supervisor.get_recommendation() -> Recommendation \| None`; `controls.decide(rec, approved) -> Approval` (idempotent); `controls.get_action_history()`; `controls.get_active_prompt_version()` |
| D | `evaluate.get_prompt_evals() -> list[PromptEval]` |

When a function exists, its panel switches from `SAMPLE DATA` to `LIVE`. If it raises, the panel shows the error.
It never falls back to fake numbers. An unknown cost (`None`) shows as a gap and is never counted as $0.
