# AgentWatch Support Agent

A complete, bounded support-agent loop for the Mistral + ClickHouse “Ahead of
Time” hackathon. It classifies support requests from the supplied policy JSON,
retrieves exact evidence, produces typed output, traces live runs in Langfuse,
and answers the customer immediately with policy guidance or a suggested specialist team.

## Start a conversation

```powershell
.\.venv\Scripts\python.exe support_chat.py --mode live
```

Each launch creates a new SQLite-backed conversation. Use `--mode mock` for deterministic offline operation. Use `/new` to start another conversation, `/sessions` to list sessions, `/open ID` to switch and `/history` to read the ordered turns. Launch with `--session-id ID` to resume after restarting PowerShell. Each new conversation opens with a saved assistant introduction. Type `/help` for the remaining commands.

The [frontend handoff](FRONTEND_HANDOFF.md) inventories worker features, describes the JSON response contract and records the integration checks.

## Run on Windows PowerShell

From this folder:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\scripts\Setup-AgentWatch.ps1
notepad .env
```

Offline demo (no credentials):

```powershell
.\scripts\Run-AgentWatch.ps1 -Mode mock
```

Real Mistral + Langfuse run:

```powershell
.\scripts\Run-AgentWatch.ps1 -Mode live
```

Security, billing disputes and account changes receive immediate guidance on the appropriate official channel.

Run all unit tests and the 10-case deterministic evaluation:

```powershell
.\scripts\Test-AgentWatch.ps1
```

Run a live 10-case evaluation only when you accept API usage and cost:

```powershell
.\scripts\Test-AgentWatch.ps1 -EvaluationMode live
```

## How the technologies work together

```mermaid
flowchart TD
    A[Ticket] --> B[LangGraph state]
    B --> C[Mistral structured decision]
    C --> D[Read-only policy tools]
    D --> C
    C --> E[Deterministic guardrails]
    E --> F[Customer reply with guidance or specialist next step]
```

- **LangGraph** owns the loop, state, retry limit, and checkpoints.
- **Mistral Large 4** chooses the next typed step through native `chat.parse`.
- **The supplied `policies.json`** is validated at startup and used as the only
  source for classification, priority, route, and policy citation.
- **Langfuse** records the live root agent observation and nested Mistral
  generations, including token usage. Mock mode never pretends to be API proof.
- **Deterministic Python guardrails** compare every final field with retrieved
  evidence. Sensitive cases use customer guidance from the matched JSON record.

## Agent loop

1. Validate the ticket and reject empty/oversized input.
2. Answer questions about the assistant, clarify vague requests and redirect unrelated ones.
3. For support issues, use the JSON policy bundle to select candidates and retrieve exact evidence.
4. Use allowlisted search and lookup tools. Lifecycle hooks enforce the decision and tool budgets.
5. Check every classification field, cited policy, risk flag and proposed route against the evidence.
6. Return the answer immediately. When a specialist is needed, explain the official next step. If validation or retries fail, return a safe general-support response.

## Request classification and topic conversations

Every message is classified before the agent loop (`agentwatch_support/classifier.py`):

1. **Rules** (free): greetings → capabilities; prompt injection, role-play, prompt/secret exfiltration, other people's data and creative requests → out of scope; vague text → clarify; follow-ups → keep the current topic.
2. **Keyword scorer** (free, deterministic): policy `match_phrases`, catalog phrases and topic keywords from [topics.json](skills/customer_support/topics.json). Mock mode stops here.
3. **Mistral** (live, only when the scorer is below `confidence_threshold`): one structured `Classification` call with only the topics the session's role may use. Failure falls back to the unrestricted policy agent.
4. **Post-checks** (always): known topic and intent, role gate, confidence threshold, topic switch.

Routes: policy topics → the existing grounded policy loop (search scoped to the topic); `agent_operations` (operator sessions only) → read-only telemetry tools over the worker's own run events (`agentwatch_support/telemetry.py`, SQLite by default, ClickHouse with `AGENTWATCH_TELEMETRY_SOURCE=clickhouse`); everything else → a scoped reply.

Add a topic or intent by editing `topics.json` (every policy must be covered exactly once; telemetry intents name an allowlisted tool), add golden rows to `datasets/classification_golden.jsonl`, then run `scripts/test-agentwatch.sh`. Settings: `AGENTWATCH_CLASSIFIER_MODEL` (default `MISTRAL_MODEL`), `AGENTWATCH_TELEMETRY_SOURCE` (`sqlite` | `clickhouse`).

## MCP integration

Launch the local stdio servers with the same project interpreter. The chat server defaults to mock mode. Select live mode at server startup for Mistral-backed conversations.

```powershell
.\.venv\Scripts\python.exe support_mcp.py chat --mode live
.\.venv\Scripts\python.exe support_mcp.py policies
```

The [frontend handoff](FRONTEND_HANDOFF.md) includes MCP client configuration. The [chat skill](skills/agentwatch-chat/SKILL.md) explains session ownership and replay. The [policy skill](skills/agentwatch-policy/SKILL.md) explains how to verify a classification.

## Project map

| Path | Responsibility |
|---|---|
| `agentwatch_support/graph.py` | LangGraph nodes, routing, checkpoints, and terminal replies |
| `agentwatch_support/model.py` | Proven native Mistral structured output |
| `agentwatch_support/tools.py` | Two read-only policy tools |
| `agentwatch_support/guardrails.py` | Evidence, safety, and risk checks |
| `agentwatch_support/hooks.py` | Call budgets and lifecycle controls |
| `agentwatch_support/observability.py` | Langfuse agent trace wrapper |
| `skills/customer_support/` | Reusable instructions + supplied policy JSON |
| `tests/` | Offline unit and graph tests |
| `legacy_baseline/` | The successful original worker and prompt evaluation |

## Why no Deep Agents dependency

Deep Agents is designed for planning, subagents, filesystem work, and long
multi-step tasks. This problem has one bounded workflow and two read-only tools.
Adding that abstraction would increase failure surface without improving the
demo. Custom LangGraph gives explicit control over every transition while
remaining compatible with the wider LangGraph ecosystem.

## Stable dependency policy

`requirements.txt` pins the exact versions tested for this archive on Python
3.11. Do not upgrade during the hackathon. Upgrade later in a branch and rerun
the whole suite before merging.

## Important limitations

- Policies are fictional hackathon data, not legal or commercial terms.
- Tools only propose routes; they do not touch real customer systems.
- The session service uses a local SQLite checkpointer and stores conversation text for restart.
  A multi-user deployment needs session ownership checks, retention and protected storage.
  PostgreSQL is the planned production checkpoint backend.
- Use one shared Langfuse project/key set for the team so traces are visible in
  one dashboard. Keep secrets in each teammate’s local `.env`, never in Git.

## Official references

- LangGraph overview and human-in-the-loop: https://docs.langchain.com/oss/python/langgraph/overview
- LangGraph interrupts: https://docs.langchain.com/oss/python/langgraph/interrupts
- Mistral structured outputs: https://docs.mistral.ai/capabilities/structured-output/custom_structured_output/
- Langfuse Python SDK: https://langfuse.com/docs/sdk/python/sdk-v3
- Deep Agents overview: https://docs.langchain.com/oss/python/deepagents/overview
