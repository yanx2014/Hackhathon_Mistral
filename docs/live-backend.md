# AgentWatch backend handoff (Mac)

Run in a checkout of this branch from the repository root. Reuse your existing
virtualenv, ignored local `.env`, the team Langfuse project, and the same absolute
SQLite control path for D and B. Install `src/worker/requirements.txt` into the venv
only if the worker dependencies are not already installed. No Timestral reinstall
or download is needed if your verified cache is present.

```sh
set +x
umask 077
. .venv/bin/activate
set -a; . ./.env; set +a
export CLICKHOUSE_PORT=443
export AGENTWATCH_STATE_DB="${AGENTWATCH_STATE_DB:-$PWD/agentwatch.db}"
export HF_HOME="${HF_HOME:-$HOME/.cache/agentwatch-timestral}"
export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_XET=1 TIMESTRAL_LOCAL_FILES_ONLY=1
PROOF=$(mktemp -d "${TMPDIR:-/tmp}/agentwatch-live.XXXXXX")
```

## Ticket → Langfuse Observations v2 → ClickHouse

Run the following ticket command **once**, not in a loop. It sends a demo ticket
without any real customer data through the real Mistral worker, with the
existing four-model-step cap, zero application correction retries for calls, and
SDK retries disabled. The run receipt contains IDs, prompt and status, not the
ticket or provider answer. The commands do not unpause or reset B's state.

```sh
python -m agentwatch_backend ticket > "$PROOF/ticket.json"
cat "$PROOF/ticket.json"
python -m agentwatch_backend verify-ticket "$PROOF/ticket.json"
```

If telemetry is still arriving, repeat only `verify-ticket`, not the ticket.
It reads a bounded window in Langfuse Observations v2 filtered to the same trace,
syncs idempotently and reads the latest snapshots for that trace in ClickHouse.
Success is `worker_cost_verified`: all billable rows have the expected V1/V2
prompt, `worker` role, provider-reported input/output usage and a known cost,
with at least one positive cost. Mistral may provide tokens but not billed USD;
unless the provider explicitly sends USD, a positive cost is Langfuse's
price-based calculation, not an invoice amount. Unknown cost stays null. If
cost remains unavailable, check exact model-name pricing and the observations
for that trace rather than running more tickets.

The equivalent read-only SQL in ClickHouse, with the real trace ID substituted:

```sql
SELECT observation_id, s.1 AS agent_role, s.2 AS prompt_version, s.3 AS model,
       s.4 AS input_tokens, s.5 AS output_tokens, s.6 AS cost_usd
FROM (
    SELECT observation_id,
           argMax(tuple(agent_role, prompt_version, model, input_tokens, output_tokens, cost_usd,
                        billable_candidate), tuple(ingested_at, snapshot_hash)) AS s
    FROM agentwatch.agentwatch_observations
    WHERE trace_id = '<TRACE_ID>'
    GROUP BY observation_id
)
WHERE s.7 = 1
ORDER BY observation_id;
```

## Timestral → persisted row → nine-field export

This uses measured history only. Synchronize an overlapping window of the real
team project if a controlled workload has already generated observations.
The readiness command needs 20 known worker-cost minute buckets in 60 and at
least one in the last five. Multiple calls in one minute do not add minutes.

```sh
python -m agentwatch_run sync \
  --from-utc "$(date -u -v-60M +%Y-%m-%dT%H:%M:%SZ)" \
  --to-utc "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
python -m agentwatch_backend ready > "$PROOF/readiness.json"
cat "$PROOF/readiness.json"
```

Only when the status is `ready`, run:

```sh
CUTOFF=$(python -c 'import json,sys;r=json.load(open(sys.argv[1])); assert r["status"]=="ready"; print(r["cutoff_utc"])' "$PROOF/readiness.json") &&
python -m agentwatch_run forecast --cutoff-utc "$CUTOFF" > "$PROOF/forecast.json" &&
FORECAST_ID=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["forecast_id"])' "$PROOF/forecast.json") &&
python -m forecast_adapter --for-b "$FORECAST_ID" > "$PROOF/forecast-b.json"
```

No fixtures can pass `--for-b`. The ID is only useful as operational evidence
after that read-back succeeds. If the cutoff is old, use this result only for
appropriate historical scoring, not an action.

## Large 4 → deliberate approval → next D request

Only run after the persisted cutoff has started, within B's 120s TTL. Set
`BUDGET_USD` and `QUALITY_FLOOR` to the team's agreed values; do not make up
measurements to force rollback. The command issues at most one hosted call with
2,048 output tokens and no retries, and skips the call if there is no measured
quality risk or projected budget breach. It returns a pending ID, not approval.

```sh
python -m agentwatch_backend recommend "${FORECAST_ID:?}" \
  --budget "${BUDGET_USD:?}" --quality-minimum "${QUALITY_FLOOR:?}"
```

For rollback to be eligible, add `--min-quality-samples "$MIN_QUALITY_SAMPLES"`
and `--measured-evidence "$EVIDENCE_JSON"`, a private file compiled only from
comparable **measured** worker evaluations. Schema: `source` is
`measured_worker_evaluation`; `versions` contains `V1` and `V2`, each with
`accuracy`, `sample_size`, and `avg_cost_usd`. Without it, do not claim a
rollback demonstration on live data.

Review the returned action, then explicitly choose **one** of approve/reject
before the TTL expires. For a live prompt change, approve only an authorized
`ROLLBACK_PROMPT`; approving PAUSE stops future worker turns.
Use the same `AGENTWATCH_STATE_DB` for the next authorized worker call.

```sh
python -m agentwatch_backend decide "$RECOMMENDATION_ID" --actor "$OPERATOR" --approve
# OR: python -m agentwatch_backend decide "$RECOMMENDATION_ID" --actor "$OPERATOR" --reject
```

After an approved rollback and separate permission for another hosted worker
ticket, repeat the bounded ticket and verify its next trace reports V1. An
`EXECUTED` SQLite result by itself is not proof of an actual worker request.
If data or timing is insufficient, report the exact blocker. The offline test
suite separately verifies the approval → new worker turn using synthetic
recommendations, real SQLite, and no LLM or database service calls.

## Local live dashboard and rollback

Run Streamlit and the support worker with the same absolute `AGENTWATCH_STATE_DB`.
The dashboard loads its initial ten-minute USD budget from `AGENTWATCH_BUDGET_USD`.
Set `AGENTWATCH_QUALITY_MINIMUM` and `AGENTWATCH_MIN_QUALITY_SAMPLES` for the
agreed accuracy floor and minimum number of cases per prompt version.

For a measured comparison, set `AGENTWATCH_MEASURED_EVIDENCE` to the absolute
path of the private JSON described above. The dashboard and backend CLI read
the same measurements. Both prompt versions must meet the minimum sample size
before a rollback can be proposed. Unknown costs and incomplete cohorts cannot
establish savings.

For an explicitly authorized demo workload, `python collect_live_demo.py`
runs the same ten reference tickets through each prompt on the real provider,
at most one ticket per minute. V1 uses its own benchmark control database. V2
reads the operational control database. Both cohorts contribute real worker
spending to the demonstration. Each completed ticket is checked against its
known policy answer and its generation costs in ClickHouse. The run writes
private receipts, results and the completed comparative evidence under
`data/private/live-cohorts-*/`. An interrupted run may contain paid tickets;
check its receipts before starting another run.
Resume that same run with `python collect_live_demo.py --resume <run-directory>`.
Recovery reads the original turn from SQLite and retries its telemetry check.
The dashboard's **Worker metrics window (minutes)** selector controls the
displayed spend. The chart and Timestral input still use the full hour.
