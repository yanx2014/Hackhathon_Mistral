# AgentWatch worker inventory and frontend integration

The Python worker runs as a local support chat or as a service called by a trusted backend. Each new conversation gets its own SQLite thread. A submitted message goes through the agent loop, policy retrieval and validation before the interface receives a customer-facing answer.

## Feature inventory

| Frontend capability | Implementation | What the interface can show or do |
|---|---|---|
| Start, switch and reopen conversations | `SessionService.create_session()`, `list_sessions()`, `get_session(id)`, `close_session(id)` | Store the new UUID and render `get_session(id).opening_message`. The CLI and MCP create responses include it directly. New Chat creates a fresh UUID. Closing prevents future messages and retains history. |
| Send a message | `send_message(id, text, run_id=uuid, mode="live")` | Generate a UUID for each submission. Reuse that UUID if delivery of the same request is uncertain. Show the returned turn number and status. |
| Read conversation | `get_messages(id)` and `get_history(id)` | Use messages for chronological chat bubbles, including the first assistant message. Use history for completed-turn metadata, results and citations. |
| Maintain context | Message reducer, eight recent messages, capped extractive summary, verified citations and last routing facts | Follow-ups can refer to an earlier turn. Older messages remain in local history. The model input drops older context first when approaching the configured character budget. |
| Resolve interrupted execution | `retry(id)` or interactive `/retry` | Resume a checkpointed run after process interruption. |
| Classify and propose a route | Bounded LangGraph loop with search and exact policy lookup | Show policy citation, category, intent, priority, proposed route and customer answer. The worker proposes internal routes for fourteen support policies. |
| Answer sensitive requests | Immediate `escalated` response | Display the verified guidance and suggested specialist team. No reviewer interaction or account mutation occurs. |
| Recover from malformed output and rate limits | Native typed Mistral decisions, two bounded retries, failure metadata, safe terminal fallback | Show the returned official support next step on exhaustion. A complete answer after lookup has a non-null policy ID, grounded fields, citations and customer text. |
| Choose worker mode and version | `mode="mock"` or `"live"`, `version="support-v1"` or `"support-v2"` | Mock is deterministic. Live uses the configured Mistral model. Each turn pins its prompt version. Expose prompt configuration only to the appropriate operator. |
| Inspect usage and tracing | `token_usage`, `trace_id`, prompt version and retry counters | Group model generations by trace ID. SDK parsing failures can hide billable usage. The event flags incomplete usage and leaves estimated cost empty without complete live usage and pricing. |
| Persist operational data | SQLite checkpoints, daily JSONL, optional asynchronous ClickHouse publisher | Join on run ID. Use finalized JSONL records for redacted exports and ClickHouse for operational metrics. Local conversation history includes original text and needs restricted access. |
| Evaluate the worker | `evaluate_agent.py` with `--mode`, `--output`, `--resume`, `--retries`, `--delay-seconds` | Results are saved per policy ID. Resume keeps completed outcomes, including failures, and checks configuration compatibility. Use a fresh output for a new comparison. Evaluation publishes to ClickHouse only with `--publish-analytics`. |
| Review dataset candidates | `export_training_candidates.py`, followed by explicit per-example review | A validated positive-feedback event or eligible historical human-reviewed event can become a candidate. A dataset reviewer decides admission. Delivery alone supplies no dataset-review consent. Review instructions are in the dataset card. |

See the [current change and test report](CHAT_WORKFLOW_REPORT.md) for the verified release.

## Microsoft 365 in the dashboard

Select **Assistant → Customer support**. This mode calls the worker's `SessionService` directly and starts with its persisted welcome. The CLI can reopen the same session when it uses the same checkpoint database. **New support conversation** creates a fresh session.

| Intent | Suggested route | Public documentation |
|---|---|---|
| `internal_workspace_access` | `workspace_owner` | Local policy |
| `external_guest_access` | `external_collaboration_team` | Local policy, specialist review |
| `teams_meeting_support` | `collaboration_support` | Microsoft Learn meeting, join, device or recording articles |
| `onedrive_sync` | `workplace_it` | Microsoft Learn sync articles |

The answer includes verified links when available. `final_response.citations` contains policy IDs. For machine-readable links use `public_response(state, include_documentation=True)` or the chat MCP's `include_documentation` option. The additional `documentation` object contains `status` and `urls` for eligible cases. Other requests return an empty object. Lookup failures retain local guidance. The worker sends fixed topic searches and excludes ticket text, search snippets and external hosts.

### Verification on Windows

The repository suite passed 204 tests and five subtests with the ClickHouse integration enabled. The deterministic evaluator and the live Mistral evaluator each matched all 14 synthetic policy cases. The original ten-ticket cost comparison retains its fixed membership.

A live Streamlit run opened the Assistant tab, clarified the recipient, classified external guest access, and returned scoped Learn links for Teams joining and OneDrive sync in the same session. A separate dashboard-to-CLI test reopened a dashboard conversation from the worker process and checked its persisted turns. Cross-store verification matched a reopened worker turn across SQLite, JSONL, Langfuse and a connection-local temporary ClickHouse table. The live checks used synthetic tickets, temporary checkpoints and disabled operational ClickHouse publishing.

## Trusted backend example

A Streamlit server can hold the service for the application lifetime. A separately hosted browser frontend needs a backend adapter that authenticates users and checks session ownership. The local CLI is intended for a trusted operator. It also exposes a session listing for that operator.

```python
from uuid import uuid4

from agentwatch_support.runner import public_response
from agentwatch_support.session_service import SessionService

with SessionService() as worker:
    session_id = worker.create_session()
    print(worker.get_session(session_id)["opening_message"]["content"])
    submission_id = str(uuid4())
    state = worker.send_message(
        session_id, "Someone else accessed my account.",
        run_id=submission_id, mode="mock",
    )
    reply = public_response(state)
    print(reply["final_response"]["answer"])
    transcript = worker.get_messages(session_id)
```

| Response field | Frontend contract |
|---|---|
| `session_id`, `run_id`, `turn_id` | Conversation UUID, turn execution UUID and one-based order. `ticket_id` is an optional business reference inside the final response. |
| `status` | `completed` and `escalated` are terminal. Escalated means the customer should consult the suggested specialist. Historical turns can also show `approved` or `rejected`. |
| `final_response` | On completion includes `answer`, `citations`, `category`, `intent`, `priority`, `routing_destination`, `proposed_action`, `requires_human`, `approved` and `status`. |
| `pending_action` | Null in new customer replies. Use `opening_message` from `get_session(id)` or `session create` to render the welcome at creation. |
| `approval_status` | Null for new turns. Existing reviewed records retain their historical values. Dataset review has a separate decision record. |
| `token_usage`, `trace_id`, `prompt_version`, `fallback_used` | Token counts have input, output and total fields. A configured live run has a trace ID. Mock usage is estimated. |

For a scriptable process interface use `python -m agentwatch_support.runner session` with `create`, `send`, `get`, `history`, `messages` or `close`. The interactive entry point is `python support_chat.py`. Use `/help` for conversation commands. A user sends ordinary text without a command prefix.

## Verification and release

- `scripts/Test-AgentWatch.ps1` runs offline unit and integration tests and evaluates the fourteen deterministic fixtures.
- `scripts/Test-AgentWatch.ps1 -ClickHouseIntegration -EvaluationMode live` includes the database round trip and evaluates the fourteen synthetic cases against Mistral. The database test uses a session-scoped Memory table with a random name. Evaluation leaves operational ClickHouse publishing disabled by default.
- `python verify_live.py` checks a live follow-up after reopening SQLite, reads back its Langfuse observations and matches its JSONL event against a temporary table in the configured ClickHouse account. The script removes its temporary database resources.
- `tests/test_conversations.py` covers independent sessions, context rollover, immediate specialist responses across processes, concurrent replay, redaction, event-delivery recovery and dataset decisions. `tests/test_resilience.py` covers malformed decisions, rate limits, authentication errors and evaluator restart. `tests/test_clickhouse.py` covers analytics payload selection, outage fallback and the optional real driver round trip.

Keep credentials, checkpoint databases, raw histories, local events and candidate data out of Git. The project includes ignore rules for those files. Supply the consuming developer with source, pinned requirements, the policy fixtures, tests, this contract and the dataset card. The team forecast, supervisor intervention, operator authentication and hosted frontend are separate integration components described in PROJECT_CONTEXT.md.

## MCP clients

Start the servers as local child processes. In clients that accept `mcpServers`, the following entries use the installed project interpreter. On another machine replace both absolute paths with that checkout's paths. Credentials stay in the local project environment.

```json
{
  "mcpServers": {
    "agentwatch-chat": {
      "command": "C:\\AgentWatch\\src\\worker\\.venv\\Scripts\\python.exe",
      "args": [
        "C:\\AgentWatch\\src\\worker\\support_mcp.py",
        "chat",
        "--mode",
        "mock"
      ]
    },
    "agentwatch-policies": {
      "command": "C:\\AgentWatch\\src\\worker\\.venv\\Scripts\\python.exe",
      "args": [
        "C:\\AgentWatch\\src\\worker\\support_mcp.py",
        "policies"
      ]
    }
  }
}
```

The chat tools are `create_session`, `send_message`, `get_messages`, `retry_turn` and `close_session`. Set the chat server's launch mode to `live` for real inference. The policies server exposes `classify_request`, `search_policies`, `lookup_policy`, `search_microsoft_learn` and the read-only resource `agentwatch://policies/catalog`. Both servers use the local trusted-client boundary. A browser frontend should call them through its authenticated backend.
