# AgentWatch Supervisor

Part B consumes the nine-field cost forecast from
`src.forecasting.forecast_adapter.load_part_b_forecast`. Pass it directly to
`recommend(forecast, decision_context, evaluations=None, *, telemetry=None,
min_quality_samples=None)`. The forecast total is the sum of ten minute-level
P50 estimates.

The separate decision context must contain exactly these fields.

| Field | Meaning |
| --- | --- |
| `agent_id` | Same identifier as the cost forecast |
| `active_prompt_version` | Worker prompt ID, `V1` or `V2` |
| `budget_usd_next_10_min` | Budget for the forecast window in USD |
| `recent_actual_cost_usd_per_min` | Historical cost rate in USD/min, or null |
| `quality_accuracy` | Accuracy of the active prompt in [0, 1], or null with zero observations |
| `quality_sample_size` | Number of observations behind current accuracy |
| `quality_minimum` | Required accuracy in [0, 1] |

Budget risk means `forecast["predicted_total"] > decision_context["budget_usd_next_10_min"]`.
Historical cost is informational. Supply the team's approved positive integer
as `min_quality_samples` once agreed. Until then, leave it unset. An unset
threshold or an insufficient sample prevents rollback and leaves quality risk
unknown. Quality below the minimum with enough observations can justify
recommending PAUSE.

The optional comparative `evaluations` mapping uses the existing Part B fixture
fields `accuracy_v1`, `accuracy_v2`, `avg_cost_v1`, and `avg_cost_v2`. Supply
comparable measurements from a trusted source. Part D's worker and evaluation
producer were unavailable in this checkout and the local support branch.
Confirm the integration before wiring those measurements. Rollback requires
an over-budget forecast, active V2, adequate quality sampling, and all four
comparative measurements. V1 must be cheaper and meet both measured accuracy
benchmarks and the quality minimum.

Part A currently ingests `duration_ms`, `input_tokens`, and `output_tokens` but
only forecasts cost. The optional Part B `telemetry` mapping accepts these
three observed metrics, a `duration_limit_ms`, and the optional forecast series
`predicted_duration_ms`, `predicted_input_tokens`, and
`predicted_output_tokens`. Each series contains ten values aligned with the
cost forecast window. The caller must provide metrics for the same worker and
use comparable latency statistics for the observed duration, forecasts and limit.
Use request-level durations for end-to-end latency and generation-level token
counts to avoid counting both wrapper and child observations. Missing metrics
are null. Latency risk compares the highest available duration with the limit.
A latency limit also blocks rollback while comparable V1 latency is unavailable.
Token counts provide context for the recommendation.

## Integration and approval

The trusted server registers recommendations with `Controls.register(r)` and
calls `Controls.decide(id, approved=True, actor=...)` only after authenticating
and authorizing the human who explicitly approves. Pass `approved=False` for a
rejection. The worker must read `Controls.get_worker(agent_id)` before each run
and honor `prompt` and `paused`. New prompt IDs are uppercase. Older lowercase
worker rows are readable, and pending approvals under the old budget contract
must be regenerated. SQLite transactions bind execution to the checked worker
revision and write approval and execution events to the audit outbox.

Apply `sql/supervisor_audit.sql` to the configured ClickHouse database before
calling `src.supervisor.audit.sync_audit(controls)`. Query
`supervisor_audit FINAL` to deduplicate retries. The Mistral call is traced in
Langfuse as `agentwatch-supervisor` with role `supervisor`; response usage is
attached when the provider supplies it. Verify duration and cost attribution in
the configured Langfuse project when running live.

## Local verification

```sh
python3 -m pip install -r requirements-supervisor.txt
python3 -m pytest -q
printf 'APPROVE\n' | python3 demo_supervisor.py
python3 demo_supervisor.py --live
```

The demo uses fictitious data and a demo-only threshold of 20. Both modes use a
temporary SQLite database. The live mode calls Mistral and sends a Langfuse
trace when configured.
