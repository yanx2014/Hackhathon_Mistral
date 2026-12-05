# AgentWatch: Track 5 "Agents watching agents"

Forecast an AI support agent's running cost with **Timestral**. **Mistral Large 4** recommends a fix
(KEEP / ROLLBACK_PROMPT / PAUSE), a **human approves** it, and we measure the result. Traces go to
**Langfuse** and data and forecasts go to **ClickHouse**.

## Hackathon submission

[Run the demo and see the measured results](docs/submission-demo.md). On the prepared Mac the live dashboard runs at `http://127.0.0.1:8501`. Its worker costs come from real Mistral calls recorded in Langfuse and ClickHouse. V1 scored 10/10 on ten reference tickets. V2 scored 3/4 on the four attempted cases, with one incomplete cost.

The recorded live history has 14 of the 20 priced minutes required for a forecast. The offline walkthrough runs real Timestral inference on synthetic input. A separate integration test exercises approval in the dashboard and verifies that the next worker turn reads V1 from the shared SQLite database.

## Run the dashboard (Part C)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # fill in locally, never commit
streamlit run src/dashboard/app.py
python -m pytest -q                # A, B and C tests
```

Optional `.env` settings:
- `LANGFUSE_PROJECT_ID`: makes trace links open directly in the project.
- `AGENTWATCH_STATE_DB`: Part B's state DB (default `agentwatch.db`).
- `AGENTWATCH_SAMPLE_SCENARIO`: which sample scenario to start in when ClickHouse isn't configured, `current` or `demo`.

## Layout

| Path | Owner | Role |
|---|---|---|
| `src/common/contracts.py` | C | Shared Pydantic models. `Forecast` is Part A's issue #1 wire JSON, so A's `adapt_forecast(payload, contract=Forecast)` round-trips unchanged |
| `src/dashboard/app.py` | C | Streamlit entry point with two pages: Dashboard and Assistant |
| `src/dashboard/views/` | C | `dashboard.py` (the 4 data blocks) and `assistant.py` (the chat page, restyled from the Agora89 assistant) |
| `src/dashboard/assistant.py` | C | Chat logic: Mistral Large 4 with read-only tools over the 4 blocks, streaming, Langfuse tracing |
| `src/dashboard/backend.py` | C | The only place the UI gets data from: ClickHouse queries plus adapters over A, B and D |
| `src/dashboard/sample_data.py` | C | **Sample data only**, used until the real parts are connected. The UI shows a `SAMPLE DATA` badge with the reason |
| `src/forecasting/` | A | Langfuse to ClickHouse sync, Timestral forecast, backtest (`ingest.py`, `forecast.py`, `agentwatch_connections.py`) |
| `src/supervisor/` | B | Mistral recommendation, validation, approval/rollback |
| `src/worker/` | D | Support agent, v1/v2 prompt evaluation |

## Dashboard data blocks
The page is organised in 4 blocks: **1 Worker metrics · 2 History · 3 Forecast · 4 Supervision & impact**.
The function signatures for each part, and the rules (missing values are `None` and shown as "unavailable"; `agent_role=unknown` is never worker spend), are in
**[docs/dashboard-data-contract.md](docs/dashboard-data-contract.md)**.

Without ClickHouse the page runs on SAMPLE data. The sidebar switches between two scenarios:
- `current`: today's real state, with unattributed calls and no costs
- `demo`: the full story, which runs Part B's real `recommend()` and `Controls` on a temporary state DB with a sample decider in place of Mistral

If any real function raises, that panel shows the error. The page never swaps in fake numbers.

## Assistant page
The chat answers questions about the dashboard data: spend, history, forecast, backtest, the supervisor's state and the before/after results.
- It uses read-only tools, so it can't approve or change anything. Approvals stay on the Dashboard.
- It needs `MISTRAL_API_KEY` in `.env`. The model is set by `MISTRAL_MODEL` (default `mistral-large-4`).
- Turns are traced in Langfuse, tagged `agent_role=supervisor` and `component=assistant-chat`. That keeps them out of worker spend. Any other role would be ingested as `unknown`, which makes worker minutes unavailable.
- Slash commands: `/help`, `/new`, `/data`.
