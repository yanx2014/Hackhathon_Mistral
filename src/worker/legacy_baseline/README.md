# AgentWatch - Person D module

This module provides the monitored support agent, its fixed evaluation tickets,
two prompt versions and the before/after evaluator.

## 1. Verify the logic without spending credits

```bash
cd agentwatch_d
python3 worker.py --mode mock --prompt V2
python3 evaluate.py --mode mock
```

Mock token counts are estimates. Never present them as real API evidence.

## 2. Run against Mistral and trace in Langfuse

```bash
cd agentwatch_d
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill the event credentials in `.env`, then run:

```bash
python3 worker.py --mode live --prompt V2
python3 evaluate.py --mode live --repeats 1
```

Start with one live call. Check it appears in Langfuse with model, prompt version,
input tokens, output tokens and latency before running the full evaluation.

## Integration contract for teammates

Import `classify_ticket` from `worker.py`. The returned dataclass contains:

- ticket ID and classification;
- prompt version and model;
- input, output and total tokens;
- latency and execution mode.

The dashboard teammate can read `evaluation_results.json`. The data teammate can
retrieve the same generation observations from Langfuse and load them into
ClickHouse.
