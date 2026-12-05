# AgentWatch project context

The handoff below records the earlier design. For the current direct-reply workflow and integration contract, see [the change report](CHAT_WORKFLOW_REPORT.md) and [frontend handoff](FRONTEND_HANDOFF.md).

**Handoff · 5 December 2026 · Person D, monitored support agent**

Resume in `AgentWatch_Support_Agent_Complete`. The current worker handles one ticket through a bounded LangGraph loop. Its deterministic baseline is green. The first unfinished milestone is **keeping a live evaluation running when Mistral returns an invalid structured response**. Durable conversations, reusable run records and the team’s spending forecast depend on reliable evidence from that worker.

## What AgentWatch is demonstrating

A developer runs a support agent whose classifications can stay correct even when a verbose prompt increases costs. AgentWatch observes the worker, forecasts spending for the next ten minutes, recommends a tested change, asks an operator to approve it, then measures the next real calls. There are two independent approvals. A support reviewer can approve a proposed ticket route. A supervisor operator can approve a prompt rollback. A ticket approval grants no authority to change the worker configuration.

| Team role from the Track 5 plan | Deliverable and handoff |
|---|---|
| A · data and forecasting | Ingest Langfuse observations into ClickHouse, deduplicate observation IDs, aggregate by minute and provide a saved Timestral forecast with cutoff, metric, timestamps and predicted values. |
| B · supervisor and controls | Use Mistral Large 4 with the forecast, budget and prompt-test evidence. Python validates `KEEP`, `ROLLBACK_PROMPT` or `PAUSE`, checks freshness and records the operator decision. A repeated approval applies the change once. |
| C · interface and integration | Connect the workflow in Streamlit. Show current spend, remaining budget, actuals and forecast with cutoff, quality and latency, active prompt, recommendation, approval history, backtest and trace links. |
| D · worker, evaluation and pitch | This folder. Supply versioned worker traces, expected ticket answers, comparable V1/V2 measurements, and a trace showing the selected prompt on the next request. The legacy worker already has a two-prompt harness. The graph worker still needs a version selector to be the subject of that intervention. |

The plan budgets four hours, aims for one integrated journey by 90 minutes and reserves the final stretch for evidence, four slides, a backup recording and submission. A/B/C components are team dependencies. Their implementation status outside the inspected project is unknown.

## What the evidence supports today

| Evidence | Finding and interpretation |
|---|---|
| Offline tests rerun for this handoff | **19 passed** in the project’s existing Python 3.11 environment. Coverage includes policy examples, tool restrictions, deterministic validation, graph approval paths and the shape of one successful SDK request using a fake client. |
| Current graph evaluation rerun in mock mode | **10/10** on the sample ticket embedded in each policy. The score checks category, intent, priority, route and presence of the expected citation. The mock selector can see these same sample tickets. This is a regression fixture with no independent measurement of generalization or live quality. |
| Earlier live worker | The archived record reports a V2 duplicate-charge classification using 490 input and 607 output tokens, 1,097 total, in 11.1266 seconds, with a Langfuse trace received. Its older policy assigned medium priority. The current policy assigns high priority and requires approval. Preserve the two policy contracts when comparing results. |
| Earlier prompt comparison | The sibling starter’s saved V1/V2 report is labelled mock. Its 1,990-token difference over ten paired tickets is a deterministic estimate. A measured live saving, latency change and accuracy comparison still need a paired experiment. |
| Current live graph | The supplied transcript shows 19 offline tests passing before the live evaluator aborts inside SDK JSON parsing. The folder contains a mock report and no completed live report. No paid call or external trace inspection was performed for this handoff. |

## Current code and data flow

1. [runner.py](agentwatch_support/runner.py) creates a graph for each ticket and uses `ticket_id` as the LangGraph thread ID. A risky request can pause and resume inside that invocation. The CLI accepts yes/no. The graph also accepts an edited answer in a resume payload.
2. [graph.py](agentwatch_support/graph.py) validates intake, asks for a typed step, dispatches tools, validates a final answer and routes to review or completion. It compiles with `InMemorySaver`. [state.py](agentwatch_support/state.py) holds ticket-local evidence, counters, approval and output. Reusing the same ticket ID in a second CLI process does not restore conversation history.
3. [model.py](agentwatch_support/model.py) calls native `mistralai.client.Mistral.chat.parse` with `AgentStep`, temperature 0, low reasoning effort and 1,024 completion tokens. Each decision receives the ticket, a compact catalog of all policies, search results, retrieved evidence and previous validation errors. The model chooses search, exact lookup, finish or escalate.
4. [tools.py](agentwatch_support/tools.py) exposes two read-only operations, `search_policies` and `lookup_policy`. The [policy bundle](skills/customer_support/policies.json) contains ten fictional policies. Search supplies candidates. Lookup supplies the authoritative classification fields and policy text. Execution produces a route proposal. No customer accounts are modified.
5. [guardrails.py](agentwatch_support/guardrails.py) checks matching classification fields, presence of the chosen citation, selected prohibited wording and the deterministic human-review flag. High/critical priority, security, duplicate charges, refunds and cancellation trigger review. [config.py](agentwatch_support/config.py) and [hooks.py](agentwatch_support/hooks.py) set four model calls, four tool calls, one correction and a 4,000-character ticket limit. Budget exhaustion currently raises. Free-text grounding, extra citations and the exact proposed-action string have narrower validation than the original design envisioned.
6. [observability.py](agentwatch_support/observability.py) wraps interactive live runs in a Langfuse root observation when configured. The model records nested generations and token usage. [evaluate_agent.py](evaluate_agent.py) invokes the graph directly, bypassing that root wrapper. It auto-approves, holds all rows in memory and writes once after the loop. Normal CLI runs print their result. There is no durable application turn log.
7. [requirements.txt](requirements.txt) pins the tested environment. [legacy_baseline/](legacy_baseline/) preserves the working original SDK call, paired evaluator, fixtures and presentation notes. The sibling `AgentWatch_Person_D_Starter` also exists. The current graph package and the starter have different entry points and fixture contracts.

## Next change · make live evaluation recoverable

The recorded exception is `JSONDecodeError: Unterminated string` inside `chat.parse()`, before the SDK returns an `AgentStep`. The existing validation correction only runs after a step exists. The transcript establishes where parsing failed. It does not establish why the response was incomplete.

- **Model boundary.** Start in `SupportModel._live_decide`. Preserve the validated success path. The implementation plan proposes one initial request plus at most two retries for malformed output, validation failures, timeouts, HTTP 429 or transient 5xx. Use short backoff (1s, 2s), a compact correction prompt and a 2,048-token retry allowance. Authentication, authorization and invalid-model errors take a non-retrying error path. Exhausted recoverable attempts should produce a typed escalation requiring review. Count physical requests separately from graph decisions so retry cost stays visible.
- **Evaluation boundary.** In `evaluate_agent.py`, isolate each policy case, write the report by atomic replacement after every case, and resume by stable policy ID. The proposed flags are `--retries`, `--delay-seconds`, `--resume` and `--output`. Record status, timing, model, case ID, attempts, fallback, sanitized error and trace ID. Finish all cases before returning a failing exit code. Make report compatibility explicit on resume so a mock or different-model run cannot satisfy a live run. Ensure the PowerShell wrapper propagates native failures.
- **Evidence boundary.** Retain `structured_output_attempts`, `structured_output_failures`, `last_model_error_type` and `fallback_used` in state, traces and results. An evaluation auto-approval can currently turn the generic fallback draft into an “approved” response. Score that case as a fallback/failure even if execution reached the end. Use synthetic tickets for live smoke testing until trace payloads have been reviewed for redaction.
- **First regression tests.** Start with malformed-then-valid and all-three-malformed fake SDK responses. Add 429-then-success, non-retrying auth failure, one bad case followed by a good case, and resume after a partial report. Preserve the 19 existing tests and the normal 1,024-token first-request contract. Completion evidence is a report with all ten distinct policy IDs and explicit outcomes even when one case fails.

## Roadmap after the evaluator

| Phase | Change proposed in the implementation plan | Evidence required to close it |
|---|---|---|
| 1 · durable conversations | Use a long-lived graph with a SQLite checkpointer at configurable `AGENTWATCH_CHECKPOINT_DB`. Give the conversation a `session_id`, each execution a `run_id`, each ordered exchange a `turn_id`, and retain the optional business `ticket_id`. Add create/send/get/history/close operations in `session_service.py` and expose the session CLI. Append messages with a reducer, retain 6–10 relevant recent messages, summarize older ones, and preserve verified facts, policy citations, approval decisions and pending actions separately. | Two sessions remain isolated. Multiple turns preserve order and fit the context budget. After a PowerShell restart, history and an outstanding approval resume under the same session ID. Reset per-turn counters, drafts and evidence deliberately so an earlier answer or approval cannot finalize a new ticket. |
| 2 · reusable events | At completion write one redacted, versioned JSONL event to `data/runs/YYYY-MM-DD/agentwatch-runs.jsonl`. Carry session/run/turn IDs, classification, route, citation, answer, review outcome, model/prompt version, usage, latency, errors, retries, trace ID and feedback. Mask sensitive fields in inputs, outputs and errors, cap stored text and record the redaction rule version. On redaction failure persist metadata only. Send operational fields to ClickHouse and retain local JSONL when analytics is unavailable. Ignore checkpoint, run and candidate data in Git. | Retrying or resuming a turn produces one logical event. A run can be correlated across checkpoint, JSONL, Langfuse and ClickHouse. Known sensitive fixtures are absent. Storage failures are observable and the customer still receives a response. The current model tracing receives prompt messages directly, so redaction needs a check at that boundary too. |
| 3 · reviewed dataset | Export eligible redacted events to `datasets/candidates/`. Require valid policy evidence, resolved guardrails, redaction and suitable outcome evidence. A reviewer explicitly admits a candidate to versioned `datasets/approved/`. Preserve corrected answers, policy/model/prompt versions, source run, reviewer and date. Keep rejection metadata and a dataset card covering purpose, limitations, redaction and licensing. | No rejected, auto-approved-only or unreviewed output enters the approved export. Every approved example is traceable. Tests exclude sensitive fixtures and rejected examples. A human approving a support route is distinct from a reviewer approving reuse of the example. |

SQLite owns resumable application state for the hackathon. PostgreSQL is the proposed production replacement. Langfuse owns model and agent traces. ClickHouse owns operational time series. JSONL is the portable turn record. A reviewed dataset is a separately curated artifact.

## How to measure the team demonstration

- **Observations.** Share unique observation ID, trace ID, timestamp, worker/supervisor identity, model, prompt version, input/output tokens, cost, duration and success. Count each generation cost once and measure end-to-end worker latency at the root. Track supervisor overhead separately. Treat missing pricing or usage as unknown. If both turn events and Langfuse observations feed ClickHouse, establish their relationship before aggregating cost.
- **Forecast test.** The plan proposes roughly 1–2 real requests per minute, subject to credits and limits. Freeze inputs and cutoff after about 50 complete one-minute buckets. Forecast the next ten, hold workload and prompt configuration steady, and compare with the previous five minutes’ mean repeated forward. Report MAE in dollars per minute and predicted versus actual total spend. The alert condition is current spend plus forecast spend above the displayed budget.
- **Intervention test.** Separately run identical tickets on concise V1 and deliberately verbose, policy-equivalent V2. Compare measured input/output tokens, priced cost, median worker latency and correct responses. Link one trace per version. Show recommendation ID, forecast ID, current and proposed version, decision and execution result. Demonstrate rejection, duplicate approval and a subsequent worker request using V1. A lower forecast alone cannot establish realized savings.
- **Evidence for the pitch.** Use real trace links, the saved holdout forecast, baseline comparison, one approved intervention and measured before/after quality. Identify recordings and mock fixtures as such. Show the small, controlled workload and the dependence of the forecast on that workload continuing.

## Validation order and source map

From the project root, the existing offline entry point is `.\scripts\Test-AgentWatch.ps1`. After Phase 0 passes offline, the plan calls for a low-risk live enterprise ticket, a critical security ticket with an actual approval interrupt, trace inspection, then `.\scripts\Test-AgentWatch.ps1 -EvaluationMode live` for the ten cases when API usage is authorized. Later phases add restart/isolation, pending approval, cross-store correlation, redaction and dataset-review tests. The full team demonstration also needs the forecast holdout and controlled rollback measurements above.

| Source | How to use it |
|---|---|
| `Build Hackathon Plan.pdf`, pp. 1–5 | Historical StockAhead retail-demand proposal. Track 5 changes the subject on p. 6. |
| Same PDF, pp. 6–12 | AgentWatch product, team ownership, four-hour schedule, integration contracts, forecast/intervention tests and pitch. Person D takes up the worker on p. 12. |
| Same PDF, pp. 13–64 | Starter setup, mock comparison, SDK debugging and first live worker result. The reusable outcome is the native structured-output baseline. The intervening repair scripts belong to earlier versions. |
| Same PDF, pp. 65–79 | Worker redesign, proposed tools and budgets, packaged graph, test results and suggested smoke checks. The actual checkout determines the implemented tools and limits. |
| Same PDF, pp. 80–87 | Persistence and context gaps, desired data roles and the recorded failure of the graph’s live evaluation. |
| `AgentWatch_Persistence_Context_and_Live_Evaluation_Implementation_Plan (1).md` | Detailed proposed phases 0–3, file map and acceptance criteria. The commands and estimates in the attachments describe planned work. This handoff records analysis and fresh offline checks. |
| [Test report](TEST_REPORT.md) · [saved mock results](reports/mock.json) · [archived live record](legacy_baseline/SUCCESSFUL_LIVE_RUN.md) | Local evidence for the scope of each result. |

Both supplied planning documents were read from the user's Downloads folder. Relative code and evidence links above resolve from this project directory.
