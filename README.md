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
python -m pytest -q                # repository and worker tests
```

Open http://localhost:8501. The two big tabs at the top switch between **Dashboard** and **Assistant**;
the sidebar holds the shared settings (budget for the next 10 minutes, data mode, operator name).

### Customer support chat

On the **Assistant** tab, choose **Customer support** for employee and guest workspace access, Teams meetings, OneDrive sync and the existing billing, account, sales and technical requests. Each conversation uses the worker in `src/worker`. You can also launch its CLI from the repository root with `python src/worker/support_chat.py --mode mock`.

The support page uses live Mistral when `MISTRAL_API_KEY` is configured. Set `AGENTWATCH_SUPPORT_MODE=mock` for the deterministic worker. Microsoft Learn search defaults to on for live turns and off for mock turns. Set `AGENTWATCH_LEARN_SEARCH=1` or `0` to override it. The [worker handoff](src/worker/FRONTEND_HANDOFF.md#microsoft-365-in-the-dashboard) describes the four routes, output fields and search boundaries.

### Live data
With the `CLICKHOUSE_*` keys in `.env` (and `clickhouse-connect`, included in `requirements.txt`) the
app shows **LIVE** data. Without them it runs on clearly labelled **SAMPLE** data.

In live mode, "Ask supervisor" stays disabled until all of these are true; the action panel lists
whatever is missing:
- priced worker calls exist (the support agent has run)
- Part A's forecast job has written a forecast (it creates `agentwatch_forecasts` on its first run;
  until then the Forecast blocks say "no forecasts saved yet")
- a budget above $0 is set in the sidebar
- `AGENTWATCH_QUALITY_MINIMUM` is set in `.env`

### `.env` settings
See `.env.example` for the full list. Beyond the Mistral / Langfuse / ClickHouse keys:
- `AGENTWATCH_QUALITY_MINIMUM`: **required live**, accuracy floor in [0,1] for the supervisor (e.g. `0.9`).
- `AGENTWATCH_MIN_QUALITY_SAMPLES`: optional; without it Part B never recommends a rollback.
- `MISTRAL_MODEL`: model for the Assistant (default `mistral-large-4`).
- `LANGFUSE_PROJECT_ID`: makes trace links open directly in the project.
- `AGENTWATCH_STATE_DB`: Part B's state DB (default `agentwatch.db`).
- `AGENTWATCH_SAMPLE_SCENARIO`: which sample scenario to start in when ClickHouse isn't configured, `current` or `demo`.
- `AGENTWATCH_FORCE_SAMPLE=1`: use sample data even when ClickHouse is configured (rehearsals).

## Layout

| Path | Owner | Role |
|---|---|---|
| `src/common/contracts.py` | C | Shared Pydantic models. `Forecast` is Part A's issue #1 wire JSON, so A's `adapt_forecast(payload, contract=Forecast)` round-trips unchanged |
| `src/dashboard/app.py` | C | Streamlit entry point: Dashboard and Assistant as top tabs |
| `src/dashboard/ui.py` | C | Shared design system (sky blue / white / orange pixel theme), status tiles, sidebar |
| `src/dashboard/views/` | C | `dashboard.py` (status tiles, action panel, the 4 data blocks in tabs) and `assistant.py` (the chat page, restyled from the Agora89 assistant) |
| `.streamlit/config.toml` | C | Streamlit theme (colours, square corners, pixel heading font) |
| `src/dashboard/assistant.py` | C | Chat logic: Mistral Large 4 with read-only tools over the 4 blocks, streaming, Langfuse tracing |
| `src/dashboard/backend.py` | C | The only place the UI gets data from: ClickHouse queries plus adapters over A, B and D |
| `src/dashboard/sample_data.py` | C | **Sample data only**, used until the real parts are connected. The UI shows a `SAMPLE DATA` badge with the reason |
| `src/forecasting/` | A | Langfuse to ClickHouse sync, Timestral forecast, backtest (`ingest.py`, `forecast.py`, `agentwatch_connections.py`) |
| `src/supervisor/` | B | Mistral recommendation, validation, approval/rollback |
| `src/worker/` | D | Support agent, v1/v2 prompt evaluation |

## Dashboard
The top of the page answers the operator's two questions first:
- **Status tiles**: budget for the next 10 minutes (forecast P50 vs budget), supervisor (decision
  waiting?), worker (active prompt, running/paused) and data (LIVE/SAMPLE).
- **Flow strip**: Watch → Forecast → Decide → Approve → Measure, with the current step highlighted.
- **Action panel**: Approve / Reject the pending recommendation (with its countdown), or Ask the
  supervisor, with a checklist of anything that blocks it.

Below, the 4 data blocks sit in tabs: **Spend** (1 Worker metrics · 2 History), **Forecast** (3),
**Before / after** and **Decisions & evidence** (4 Supervision & impact).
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
- **Conversations** (Claude-app style, in the sidebar): **New conversation** starts a fresh chat;
  past conversations are listed under Today / Yesterday / Previous 7 days / Older. Click one to reopen
  and continue it; its **⋯** menu renames or deletes it (with a confirm).
- Conversations are stored locally in `agentwatch_chats.db` (repo root, gitignored; override with
  `AGENTWATCH_CHAT_DB`). They're only created once the first question is sent, and slash-command
  notes aren't stored. The store is for the single trusted operator running the app: there is no
  per-user ownership, so a hosted multi-user setup would need auth in front of it.
