# AgentWatch demo

The live worker sent Mistral generations to Langfuse and ClickHouse. The dashboard displayed six worker requests, $0.0100 of tariff-calculated spend in the selected ten-minute window, a $0.05 ten-minute budget and active prompt V2 during the live UI check. A window containing an unpriced call shows its total as unavailable. The supervision panel reads the shared SQLite state.

| Prompt | Reference cases attempted | Accuracy on attempted cases | Fully priced tickets | Total USD | Average USD |
|---|---:|---:|---:|---:|---:|
| V1 | 10 of 10 | 10/10 | 10 | 0.03733100 | 0.00373310 |
| V2 | 4 of 10 | 3/4 | 3 | Unknown | Unknown |

The three fully priced V2 cases total $0.01085308 and average $0.00361769. A fourth case, technical login, fell back after a malformed response. One of its two calls was priced. The known subtotal across the four cases is $0.01174782. The six remaining V2 cases were password reset, dashboard support, sales upgrade, billing invoice, unauthorized access and enterprise sales. The versions have different coverage, so this run establishes no cost or quality gain from rollback.

Ten V1 correctness scores were read back from Langfuse. A separate V2 ticket verified two billed generations with $0.00323694 of tariff-calculated cost. The final live readiness check found 14 of 20 required priced minutes. The forecast walkthrough uses real local Timestral inference on clearly labelled synthetic input. Its supervisor decision is simulated.

## Present on the prepared Mac

Run from the existing repository. The live dashboard is already listening at http://127.0.0.1:8501. To start it again after stopping it:

```sh
cd /Users/abdallahnassur/dev/hackathons/hack-mistral/agentwatch-part-a
AGENTWATCH_FORCE_SAMPLE=0 .venv/bin/python -m streamlit run src/dashboard/app.py --server.address 127.0.0.1 --server.port 8501
```

Open **Spend** and **Before / after** to inspect live metrics and the partial comparison. The worker and dashboard use the same absolute SQLite path from the ignored local environment file. On this Mac the private trace ledger is in `data/private/live-cohorts-hx6kgji2/submission-evidence.md`.

To demonstrate the forecast and approval without sending a provider request, run:

```sh
HF_HOME="$HOME/.cache/agentwatch-timestral" HF_HUB_OFFLINE=1 HF_HUB_DISABLE_XET=1 TIMESTRAL_LOCAL_FILES_ONLY=1 .venv/bin/python rehearsal_synthetic.py
```

For the interactive walkthrough, start the sample dashboard on a separate port, select **Demo story**, click **Ask supervisor (sample)** and approve or reject:

```sh
AGENTWATCH_FORCE_SAMPLE=1 AGENTWATCH_SAMPLE_SCENARIO=demo .venv/bin/python -m streamlit run src/dashboard/app.py --server.address 127.0.0.1 --server.port 8502
```

The sample dashboard shows an illustrative forecast. The rehearsal command injects its freshly computed Timestral forecast into the dashboard test. To show that the next worker turn consumes an approved prompt, run the focused integration test. It exercises the worker graph, dashboard approval handler and real temporary SQLite database with offline model decisions:

```sh
PYTHONPATH=.:src/worker .venv/bin/python -m pytest -q src/worker/tests/test_supervisor_state.py::test_dashboard_approval_changes_next_worker_ticket
```

The operational worker stayed on V2. The ten-case minimum applies to both versions.
