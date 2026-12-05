# AgentWatch: Track 5 "Agents watching agents"

Forecast an AI support agent's running cost with **Timestral**. **Mistral Large 4** recommends a fix
(KEEP / ROLLBACK_PROMPT / PAUSE), a **human approves** it, and we measure the result. Traces go to
**Langfuse** and data and forecasts go to **ClickHouse**.

## Run the dashboard

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in keys
streamlit run app.py
```

## Layout

| File | Owner | Role |
|---|---|---|
| `contracts.py` | C | Shared dataclasses: Observation, MinuteSummary, Forecast, Recommendation, Approval, PromptEval, Backtest |
| `backend.py` | C | The only place `app.py` gets data from; it lists the function each teammate must expose |
| `app.py` | C | Streamlit dashboard |
| `sample_data.py` | C | **Sample data only**, used until the real modules exist. The UI shows a `SAMPLE DATA` badge |
| `ingest.py`, `forecast.py` | A | Langfuse to ClickHouse, minute summaries, Timestral forecast, backtest |
| `supervisor.py`, `controls.py` | B | Mistral recommendation, validation, approval/rollback |
| `worker.py`, `evaluate.py` | D | Support agent, v1/v2 prompt evaluation |

### Plugging in a real module
Add the function named in the `backend.py` docstring to your module (for example `forecast.get_latest_forecast() -> Forecast`).
The dashboard picks it up automatically and that panel's badge switches to `LIVE`. If your function
raises, the panel shows the error. It never falls back to fake numbers.
