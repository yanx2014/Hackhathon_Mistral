# AgentWatch Track 5: Data & Forecasting — Part A

Owner: Part A. This branch does not create or replace Part C's `src/common/contracts.py`. See [issue #1](https://github.com/yanx2014/Hackhathon_Mistral/issues/1). [Forecast JSON fixture](examples/agentwatch-forecast.fixture.json) is a real Timestral inference on **synthetic** input, not a result on real team traces.

## Configure and verify

Run commands from the repository root. Part A lives in `src/forecasting/`. The previous `python -m agentwatch_run` and `python -m forecast_adapter` commands still work through compatibility wrappers.

- Use Python 3.11 or 3.12. On Linux CPU: install CPU Torch 2.14.1 from the [official CPU index](https://download.pytorch.org/whl/cpu) before the requirements to avoid unrelated CUDA wheels. Use the supported native wheel on macOS, or the Linux/sponsor runtime.
- Run `python -m pip install -r requirements-agentwatch.txt`. Verified in the local proof: Python 3.12, torch 2.14.1+cpu, clickhouse-connect 1.14.0, Langfuse 5.3.0, Timestral 1.0 at the pinned Git commit.
- Copy `.env.example` to `.env` and fill it **locally**, or inject the variables from the team secret manager. Use the team's **ClickHouse Cloud service Connect panel** (TLS host only, no scheme, port shown by provider, username/password and database; permissions to create and read/write the two `agentwatch_*` tables). Use **Langfuse → team project → Settings → API Keys** (region-specific base URL, public/secret key, same project as D). Never commit or paste secrets. In a trusted shell run `set -a; . ./.env; set +a`; run `python -m src.forecasting.agentwatch_run check`. It performs SELECT 1 and one read-only Observations v2 request separately; a successful read does not prove there are worker costs yet.
- D: on each billable generation emit `metadata.agent_role` = `worker` or `supervisor`; document prompt version and attach actual provider total cost in USD. Use SPAN for aggregate wrappers or explicitly `metadata.billable=false` on any non-billable generation wrapper. Each counted generation ID represents a distinct provider call. Unknown roles in potentially billable generations make that minute unknown; never infer worker from unmarked data. B/C may pass an explicit reviewed trace-to-role map when needed. This mapping is not appropriate for a mixed worker/supervisor trace; tag individual generations there.
- The organizers' Timestral SQL starter kit is preferred if available. Ask the mentor for the link and capture the deployed model name, revision, quantiles and supported SQL interface. The public TimesFM example is not evidence that the Timestral kit works. The current fallback calls **official Timestral-5M in Python CPU** with revision `73cd6c88ad5ea05c6da29c31bc76a822c89f4cb9`. Weights SHA-256 `7ace108c4987e7f2a99a75a445240019d1d31c2117139d1bd05ffdfd25aca738`. Confirm fallback accepted with organizer. When kit is confirmed, inject a verified predictor as below; this branch does not invent an SQL function name.

- **Verified for the AgentWatch service from the Mac:** set `CLICKHOUSE_PORT=443` in the ignored local `.env` if 8443 fails and the team HTTPS endpoint accepts 443. `SELECT 1` succeeded with TLS verification left on for service/database `agentwatch`. Keep `CLICKHOUSE_HOST` as the DNS hostname only (no scheme, port or path); always use the HTTPS endpoint approved for your environment. This proves connectivity, not persistent CREATE/INSERT permissions. No global port default was changed.

## Functions for B and C

```text
sync_observations(lf, ch, *, from_utc, to_utc, database=None, trace_roles=None, ...)
    -> {observations, inserted, unchanged}
get_minute_series(ch, *, cutoff_utc, lookback_minutes, database=None,
                  complete_through_utc=None, as_of_utc=None)
    -> list[(UTC datetime, float cost or None)], ascending, ends before cutoff
forecast_next_minutes(ch, *, cutoff_utc, lookback_minutes=60, min_observed_minutes=20,
                      database=None, complete_through_utc=None,
                      predictor=None, model_name=..., model_revision=...,
                      source='langfuse', persist=True, make_forecast=None)
    -> Forecast-compatible dict by default, or output of C's make_forecast(payload)
backtest(ch, forecast, *, as_of_utc, database=None, complete_through_utc=None)
    -> JSON metrics and protocol label
```

A kit adapter is a callable `predictor(values, horizon)` returning finite, ordered `p10/p50/p90` arrays. Pass its exact model provenance. A Pydantic contract can be attached with `make_forecast=Forecast.model_validate` once C's schema is published and reviewed. If calling backtest with a validated model, pass `model_dump(mode="json")`. Structured not-ready errors are `ForecastNotReady.as_dict()`, including inadequate known history and no eligible holdout. Forecast targets use **minute starts** from cutoff inclusive, for ten consecutive minutes. Baseline is the average of known costs among the five preceding minute buckets; baseline sample count is carried with the output.

### Part B JSON projection (pending B/C confirmation)

```bash
# After loading the ignored .env and persisting a real forecast:
python -m src.forecasting.forecast_adapter --for-b "$FORECAST_ID"
```

This read-only export retrieves the existing ClickHouse row by ID and refuses missing, ambiguous, fixture or non-pinned-model results. The exact B fields are `forecast_id`, `agent_id` (`support-agent`), `metric` (`cost`), `unit` (`USD/min`), `cutoff_timestamp` (UTC), `interval_seconds` (60), `horizon` (10), `predicted_values` (the ten P50 values in minute order), and `predicted_total` (their sum in USD). The total is a sum of minute-level medians, not a separately estimated median of the total. Full quantiles, model revision and provenance remain in ClickHouse. Share real JSON only with the team.

Python: import `load_part_b_forecast` from `src.forecasting.forecast_adapter`; use `load_part_b_forecast(ch, forecast_id)` for the live demo; `to_part_b_forecast(payload)` for pure conversion or offline tests only. No fallback values, inference, or extra writes during export.

### Full Part A JSON / optional C validation

`python -m src.forecasting.forecast_adapter forecast.local.json` validates and emits the wire fields agreed in issue #1: metric, unit, source, UTC cutoff and ten minute starts, p10/p50/p90, model revision and input-window metadata. The adapter preserves the saved forecast ID and distinguishes `langfuse` from `fixture`. It never persists an additional row. Use the B projection above for Part B. Keep the original file for the backtest. The real payload belongs in the team’s private workspace, not this public repository.

Python: `adapt_forecast(payload)`. When C’s actual Pydantic `src.common.contracts.Forecast` is published, test explicitly with `adapt_forecast(payload, contract=Forecast)` or `python -m src.forecasting.forecast_adapter forecast.local.json --validate-contract`. No competing contract file; no claim that C’s unpublished type has been exercised.

## Prospective 10-minute worker proof

1. Run overlapping syncs from the indexed team project, using UTC bounds and polling provider where allowed. Example command shape: `python -m src.forecasting.agentwatch_run sync --from-utc "$HISTORY_START_UTC" --to-utc "$HISTORY_END_UTC"`. Keep the workload and prompts fixed during the holdout; one real worker cost generation per minute makes the counts interpretable. Wait for usage/cost and flush at D. The ingest cutoff uses observation start time, so allow overlap to acquire updates. Never treat a slow exporter as idle.
2. Run `python -m src.forecasting.agentwatch_run forecast > forecast.local.json` before the next UTC minute, or pass an explicitly future minute via `--cutoff-utc`. Check command succeeded and the **saved** forecast with its cutoff and ID was verified in ClickHouse before target start. Warm the model first if necessary; a run created at/after cutoff is scored as chronological replay, not prospective. Tell B/C the run ID; don't paste live observations into this public repo.
3. At cutoff+10 minutes or later, after D flushes and labels mature, sync the holdout interval again. Run `python -m src.forecasting.agentwatch_run backtest forecast.local.json`. Score both methods only on the same eligible minutes, with N, MAE, coverage and totals for those minutes. `prospective_candidate` is a time check, not an assertion that the workload was unchanged or that the persisted row was checked in time. No held-out observations means no score.
4. Link a score to the actual evaluation/supervisor trace with the team Langfuse project: e.g. in the trace UI add numerical score `agentwatch.backtest.mae_usd_per_min` and record `forecast_id`, baseline MAE and N in the trace/evaluation note. Confirm it is visible by trace ID. Do not write a fixture score into the live project. Part B owns supervisor tracing; Parts B/C should pass the actual trace ID, not synthesize one.

## Data quality and queries

`agentwatch_observations` stores snapshots of normalized metadata and costs, never prompts or inputs/outputs. Latest observation ID wins as of the query cutoff; unchanged re-syncs are skipped and duplicate storage rows from concurrent sync cannot multiply aggregate cost. Only worker billable generations count. An unpriced generation stays unknown (including mixed known/unknown costs). Positive amounts in otherwise usable buckets are the **recorded** spend, which may increase with later exports. Empty buckets are NULL unless the team certifies coverage through that minute via `complete_through_utc`; a certification is not inferred from clock time or HTTP 200. Only use that bound when coverage through the full requested interval is confirmed. Score on one UTC grid, not with future observations in the input windows. A backfilled snapshot first seen after a historical cutoff cannot retroactively qualify as known.

```sql
SELECT forecast_id, cutoff_utc, model_name, model_revision, source
FROM agentwatch_forecasts
ORDER BY created_at_utc DESC
LIMIT 5;
```

`python -m unittest discover -s tests -v` runs offline integration-boundary unit tests. Separately verified with public pinned weights and local persistent ClickHouse engine chDB: **58 fixture observations ingested, 0 duplicates on repeat**, ten real p10/p50/p90 values saved/read back, and ten synthetic holdout labels scored against the fixed baseline. No Langfuse/ClickHouse Cloud qualification or real-traffic improvement claimed. Cloud access and project IDs must be confirmed by the team. No main merge.

## Initialize and check ClickHouse forecast storage without a forecast

From the repository root with the existing virtual environment active and the
ignored local `.env` loaded, use database `agentwatch` and the team's verified
HTTPS port `443`:

```sh
python -m src.forecasting.storage_probe
python -m src.forecasting.storage_probe --probe
```

The first command creates `agentwatch.agentwatch_forecasts` only if absent and
checks the existing ordered column names/types. It never replaces, alters or
inserts into an existing table. The second includes that initialization, checks
the current role's INSERT/SELECT grants on the canonical table without writing
to it, and actually creates, writes and reads one labelled `fixture` in a
randomly named isolated MergeTree table. It drops only the probe table it
confirmed creating. If cleanup is denied, the report identifies that probe
table; do not drop the canonical table. The probe makes no inference or hosted
model calls and leaves `--for-b` fixture rejection unchanged.

`status=ok` plus `probe_insert`, `probe_select` and `probe_cleanup` all
`ok` is the readiness receipt. `canonical_grants_unconfirmed` means the probe
worked but canonical grants are not established. Do not treat either a `SELECT 1`
or a successful isolated probe alone as a live forecast write.
