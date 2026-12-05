# AgentWatch conversation workflow and integration report

Verified on 5 December 2026 in the Python 3.11 virtual environment inside `AgentWatch_Support_Agent_Complete`.

## Customer experience

Every new session stores an assistant introduction in the same SQLite transaction that creates the session. It explains the supported topics, what the assistant can do and how to start. Creating the session consumes zero model calls. The intro appears in the transcript before the first user message, survives restart and leaves the first customer turn numbered 1.

The worker now returns a terminal answer for every handled request. A sensitive request gets a policy-grounded next step and a suggested specialist team immediately. An unrelated request gets an explanation of scope, and an ambiguous issue can receive a clarifying question. Exhausted model retries produce a safe general-support reply. The worker's tools can read policies; customers use the official channels to carry out account operations.

## Implementation and compatibility

| Component | Change |
|---|---|
| Classification and retrieval | Version 1.1 of `skills/customer_support/policies.json` contains ten policies with match phrases, classification fields, routes and customer guidance. Offline matching uses the JSON phrases. Live decisions use the same search candidates, exact lookup and deterministic evidence checks. |
| LangGraph and guardrails | Scope handling, model decisions, read-only tools, validation and finalization run in a bounded graph. Lifecycle hooks enforce intake and tool/model budgets. Sensitive replies use the policy's customer copy. The guardrail can replace unsupported claims about dispatch or account changes with verified guidance. |
| Storage and recovery | Legacy approval checkpoints resolve on access after the saved evidence is checked. Existing completed history retains its recorded status. The new `get_messages` operation includes the opening and subsequent user and assistant messages; `get_history` keeps the turn-level contract. |
| CLI and frontend | Removed the review prompts and review commands. New results expose the answer immediately with status `completed` or `escalated`. Both are final. `approved`, `approval_status` and `pending_action` are null for new turns. The previous auto-approval option is accepted as a compatibility no-op. |
| MCP and skills | Added local stdio servers for conversations and read-only policies, plus the `agentwatch-chat` and `agentwatch-policy` integration skills. MCP clients share the session service and retrieved policy data used by the CLI. The official MCP SDK is pinned to 1.30.0 and installed in the project virtual environment. |
| Dataset workflow | A delivered chat reply supplies no evidence of consent for dataset use. Dataset admission still requires a separate reviewer decision. The exporter continues to recognize eligible historical reviewed records. |

The LangGraph worker owns the bounded policy task end to end. Both MCP servers call the worker’s existing services. No additional Deep Agents runtime or model delegate was needed for either interface.

## Verification results

| Check | Result |
|---|---|
| Full unit and integration suite, including hosted ClickHouse | **54 passed, zero skipped**. Covers role-ordered greetings, immediate replies, scope, classification, action claims, tool boundaries, session isolation, old checkpoints, CLI restart, idempotency, redaction, export and MCP clients. |
| Mock and live ten-policy evaluations | **10/10 each**. All ten live trace IDs resolved in Langfuse. Five live cases returned specialist guidance and five returned ordinary completions. All supplied a cited answer immediately. Two structured-output failures were recovered across 26 requests, with zero final fallbacks. [Live results](reports/live.json) |
| Live chat MCP | A stdio client created a conversation, received the assistant opening, submitted a synthetic duplicate-charge request, and received the billing policy citation and an immediate specialist response. The run ID matched its redacted event and live observation. |
| Cross-store smoke test | Reopened an enterprise-plan session, verified a contextual follow-up, received immediate security guidance, and redirected an unrelated geography question. The follow-up matched in SQLite, JSONL, Langfuse and a session-local ClickHouse table. |
| Dependencies and skill packaging | Both skill files passed the skill validator. The project interpreter's `pip check` passed. |

The live tests used synthetic tickets. ClickHouse write/read verification used temporary tables. A final read-only check confirmed that the persistent `agent_events` table was absent. The ten policy samples are a regression fixture; broader traffic can still trigger the fallback.

## Run and integrate

From the project directory, start the interactive chat with `.\.venv\Scripts\python.exe support_chat.py --mode live`. Use `/new` to see a fresh opening. The [frontend handoff](FRONTEND_HANDOFF.md) contains the Python API, MCP configuration, server launch modes and response fields.
