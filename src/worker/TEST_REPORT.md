# Test report

See [the direct-reply workflow report](CHAT_WORKFLOW_REPORT.md) for the latest tests, including the MCP servers.

## Previous worker verification · 5 December 2026

| Check | Observed result |
|---|---|
| Installed Python environment | Python 3.11 in the project's `.venv`. Pinned dependencies installed. `pip check` passed. Both SQLite and PostgreSQL checkpoint drivers imported. SQLite was exercised as the application backend. |
| Unit and integration suite | **40 passed, 0 skipped** with `scripts/Test-AgentWatch.ps1 -ClickHouseIntegration`. Includes subprocess CLI restart, context rollover, concurrent replay, pending review, dataset decisions, outage recovery and a real ClickHouse round trip. |
| Deterministic fixtures | **10/10** policy IDs passed on the final worker revision. |
| Live Mistral fixtures | **10/10** passed with `mistral-large-4-0` and `support-v1`. The report records 21 structured requests, zero structured parsing failures and zero fallbacks. All ten trace IDs resolved to agent and generation observations in Langfuse. |
| Live multi-turn conversation | The enterprise follow-up retained its policy after reopening the SQLite database. Run `synthetic-run` matched across the checkpoint, redacted JSONL, Langfuse and the hosted ClickHouse temporary table. |
| Live reviewer flow | A synthetic critical security ticket paused for review. After reopening the service, a scripted rejection completed the turn. |
| Hosted database impact | Verified TLS connectivity, typed inserts and readback using session-local Memory tables. The persistent `agent_events` table was absent before and after the checks. The account's persistent table creation and retention behavior remain unverified. |

The initial live reports preserved failures while later cases continued. One run scored 9/10, including a false positive on a password safety reminder. An intermediate run scored 1/10 and exposed missing fields in post-lookup decisions. The final worker requires a complete typed draft after lookup and validates every route against retrieved evidence. The final report is `evaluation_results.live.json`. These ten embedded fixtures establish regression coverage for this run.

See [the frontend integration inventory](FRONTEND_HANDOFF.md) for the application contract and the commands that reproduce the checks.

## Archived single-ticket baseline

The following observations describe the earlier build.

### Automated verification

- Clean isolated virtual environment: passed.
- Dependency installation from pinned `requirements.txt`: passed.
- Python compilation: passed.
- Pytest suite: **19 passed**.
- End-to-end mock graph: passed.
- Ten supplied policy examples: **10/10 correct** in deterministic mock mode.
- Duplicate-charge approval path: passed.
- Security interrupt path: passed.
- Low-risk direct-completion path: passed.
- Native Mistral structured-output call contract: passed with a fake network client.
- Attached policy copy: byte-for-byte identical.
- Policy SHA-256: `efb9258f9244ba65cf82d168593a1a5f816ddbb74239aa84728390ad5b995096`.

### Live coverage in the earlier build

The redesigned LangGraph live path was not sent to the paid Mistral endpoint in
this build environment because no user API secret was available. Its SDK call
shape is covered by an automated contract test and reuses the native
`Mistral.chat.parse` configuration from the earlier successful live baseline.
Run `scripts\\Run-AgentWatch.ps1 -Mode live` locally to perform the final
credentialed smoke test and create a fresh Langfuse trace.

Mock results are deterministic software tests, not evidence of live model
quality, latency, or cost.
