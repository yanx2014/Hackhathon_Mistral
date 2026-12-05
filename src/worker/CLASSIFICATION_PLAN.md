# Support worker: request classification, topic conversations, operator telemetry tools

## Status (implemented on `feat/worker-classification`)

| Phase | State |
|---|---|
| 0 Env + baseline | Done. Baseline on main: 60 passed + 1 skipped, mock eval 10/10. `scripts/test-agentwatch.sh`, root `pytest.ini`. |
| 1 Topic catalog | Done: `skills/customer_support/topics.json`, `topics.py`, `Classification` schemas. Policy intents may add catalog `phrases` (extra recall without changing the versioned `policies.json`). |
| 2 Hybrid classifier | Done: `classifier.py`. The Mistral layer runs only when the keyword scorer is below the threshold (or with `--force-llm` in evaluation). Post-checks live in `RequestClassifier.post_check` (the planned `validate_classification`). |
| 3 Graph + roles | Done: `classify`, `ops_tools`, `ops_answer` nodes; `sessions.role` migration; `--operator` CLI, `--role operator` MCP. |
| 4 Telemetry tools | Done: `telemetry.py` (SQLite read-only, ClickHouse fixed SELECT). Operator telemetry turns are excluded from workload stats. |
| 5 Guardrails | Done: `validate_ops_answer`. Live ops answers fall back to the deterministic template when invalid. |
| 6 Observability | Done: `agent_role="worker"` on root, decision, classification and ops generations; graph_version unified to 3.0.0; new JSONL fields; ClickHouse `user_role`, `topic`, `classified_intent` via `ADD COLUMN IF NOT EXISTS`. |
| 7 Docs | Done: README, FRONTEND_HANDOFF, PROJECT_CONTEXT. |
| Tests | 173 passed + 1 skipped (113 new). Classifier eval (mock): 78/80, macro-F1 0.977, OOS recall 1.0, role gate 1.0. |
| Not yet run | Live classifier eval (`evaluate_classifier.py --mode live --force-llm`) and a live operator turn checked in Langfuse; `verify_live.py` not extended. Both need Mistral/Langfuse keys. |


## Context
The support worker (`src/worker/agentwatch_support`, Part D) is a read-only LangGraph + Mistral agent.

What it does today:
- It matches a customer ticket to one of 10 policies and copies that policy's labels (category, intent, priority, route).
- `validate_final_step` enforces that the answer matches the policy.
- **There is no real classifier.** The only pre-classification is regex `direct_intent` (capabilities / out_of_scope / clarify).
- **Scope is decided differently by mode.** In live mode the model decides scope from one prompt sentence (`model.py:112`). In mock mode it's keyword `match_phrases`.

What it can't do:
- Hold a topic-scoped conversation.
- Answer questions about its **own execution**: runs, latency, tokens, cost, fallbacks, escalations. That data already exists in SQLite `turns.body`, daily JSONL events and ClickHouse `agent_events`, but no tool reads it.

**Goal.** Add a hybrid **request classifier** over a config-driven **topic catalog**, with:
- **sticky topic conversations**
- **operator-only, read-only telemetry tools** answering questions about the agent's own runs
- **expanded guardrails**

The agent stays read-only. Every existing behaviour, and all existing tests (baseline on main: 60 passed, 1 skipped), keep passing.

**Decisions (from you):**
- Telemetry is **operators only**: session role `customer | operator`.
- Classifier: **hybrid rules + LLM**.
- Topics: **topic catalog + sticky topic**.

**Research basis:**
- Classify-then-route, with the router restricting which tools load per category.
- A rule layer first, because LLM-only out-of-scope detection is weak.
- Confidence threshold leading to clarify, instead of guessing.
- Evaluate **per intent** (precision/recall, out-of-scope F1), not just overall accuracy.

## Ownership and branch
- `src/worker` is Part D's code. Work on a branch `feat/worker-classification` off `main`, and open a PR for D to review. Never push to `main` directly.
- Keep D's patterns: deterministic mock mode, `extra="forbid"` schemas, allowlisted tools, bounded loops, a JSONL/ClickHouse event outbox.

## Phase 0: Test environment and baseline (before any code change)
- Create D's own venv as their scripts intend, on Linux:
  - `python3.11 -m venv src/worker/.venv && src/worker/.venv/bin/pip install -r src/worker/requirements.txt`
  - This is isolated from the dashboard `.venv`. **I'll ask before installing.**
- Add `src/worker/scripts/test-agentwatch.sh`, a Linux twin of `Test-AgentWatch.ps1`: `cd src/worker && .venv/bin/python -m pytest -q tests && evaluate_agent.py --mode mock`.
- **Baseline:** recorded: 60 passed + 1 skipped (ClickHouse live), with `PYTHONPATH=<repo root>` for the supervisor-state tests and that mock eval is 10/10 *before* changes.
- Add a root `pytest.ini` with `addopts = --ignore=src/worker` (or `norecursedirs`), so the repo-root `pytest` (A/B/C) stops failing on D's deps. D's suite runs from its own venv.

## Phase 1: Topic catalog and classification contract
**`skills/customer_support/topics.json`** (JSON, so no new dependency; validated by Pydantic `TopicCatalog`):
- **`topics`**: `id`, `label`, `roles` (`customer` / `operator`), `description`, `handler` (`policy` | `telemetry`), `keywords[]`, `intents[]`.
  - Each intent has `id`, `description`, `examples[]` (≥3), and for policy topics `policy_ids[]`. For telemetry intents, `tools[]`.
- **Topics:**
  - `billing`, `account`, `technical`, `sales`, `security`: customer and operator, `handler=policy`. Intents map 1:1 to today's 10 policies, plus a `topic_question` intent per topic for general Q&A grounded in that topic's policies.
  - `agent_operations`: **operator only**, `handler=telemetry`. Intents:
    - `run_volume` (how many runs, by status/version)
    - `latency`
    - `token_usage_cost`
    - `failures_fallbacks`
    - `escalations`
    - `prompt_version_comparison`
    - `recent_runs`
- **Validation rules:** unique IDs; every `policy_id` exists in `policies.json`; every policy covered exactly once; telemetry tools are allowlisted.

**`schemas.py`: new `Classification` (extra=forbid)**
- `scope`: `in_scope | out_of_scope | clarify | capabilities`
- `topic`
- `intent`
- `confidence` (0–1)
- `topic_switch: bool`
- `entities`: a small typed model with `window_minutes`, `prompt_version`, `status`, `limit`
- `reason`

## Phase 2: Hybrid classifier (`agentwatch_support/classifier.py`)
`classify(state, catalog, *, role, mode) -> Classification`. Each layer can short-circuit.

1. **Rules (free, deterministic).** Reuse `conversation.direct_intent`: greetings/capabilities, injection, creative, vague and follow-up regexes. Then add:
   - **Role gate:** an operator-only topic in a customer session gives `out_of_scope` with reason `operator_only`. It's checked *again* after the LLM layer.
   - Stronger injection patterns: role-play / "you are now" / system-prompt exfiltration / "show me other customers' runs".
2. **Classifier.**
   - **mock:** a deterministic keyword/phrase scorer over the catalog's `keywords` and `examples`, filtered by role. It reuses `CustomerSupportSkill._phrase_score`-style word-boundary matching.
   - **live:** one `client.chat.parse(response_format=Classification, temperature=0)`.
     - The prompt holds *only the role-allowed* topics/intents with 1–2 examples each, plus the current sticky topic and the last 2 messages.
     - The model comes from `AGENTWATCH_CLASSIFIER_MODEL` (default `SETTINGS.model`).
     - Same retry/backoff contract as `model.py`.
     - On failure, fall back to the mock scorer (marked `classifier_fallback=True`).
3. **Post-checks (deterministic).**
   - The intent must belong to the topic and be allowed for the role, otherwise clarify.
   - `confidence < AGENTWATCH_CLASSIFIER_THRESHOLD` (default 0.6) gives `clarify`, scoped to the current topic ("Did you mean A or B?").
   - **Sticky topic:** if the state has a `topic`, the message is a follow-up (`FOLLOW_UP` or a low-confidence in-topic match) and `topic_switch` is false, keep the topic.
   - An explicit switch or a high-confidence other topic replaces it.
4. **Tracing.** A Langfuse generation `support-request-classification` with metadata `agent_role="worker"`, `component="classifier"`, topic, intent, confidence and layer.

## Phase 3: Graph changes (`graph.py`, `state.py`, `session_service.py`)
**New state fields:** `user_role`, `topic`, `classification`, `telemetry_results`. They're reset per turn in `session_service.py:199-211`, except `topic`, which persists for the session.

**Flow:**
```
START → intake → (direct reply?) respond
              ↘ classify → route_classification:
                   out_of_scope / clarify / capabilities / operator_only → respond
                   handler=policy    → agent → (existing tools/validate loop, unchanged)
                   handler=telemetry → ops_agent → ops_tools → validate_ops → finalize
```

**Policy path:** the only change is that the agent's `policy_candidates` and `search_policies` results are **restricted to the classified topic's `policy_ids`** (tool scoping). `validate_final_step` stays as is.

**`respond`:** new `REPLIES`:
- `operator_only`: "I can only help with support questions here."
- a topic-scoped `clarify` that lists the topic's intents
- `topic_switched` acknowledgement text

These close today's gap, where any unknown action falls back to a generic escalation.

**Telemetry path (operators):**
- `ops_agent` uses a new `OpsStep` schema: action is one of the telemetry tools or `finish`, with `answer` and `citations` (tool names).
- Mock mode is deterministic: intent maps to its tool, then a templated answer from the tool result.
- Budgets reuse `max_model_calls` and `max_tool_calls`.

**`SessionService`:**
- `create_session(role="customer")`. Add a `sessions.role` column with an `ALTER TABLE … ADD COLUMN` migration that defaults to customer, so old DBs keep working.
- `send_message` reads the role from the DB. **Role is never taken from message text.**
- The MCP `chat` server gets a launch flag `--role operator`, and the CLI gets `support_chat.py --operator`. Both are trusted launch-time choices.

## Phase 4: Read-only telemetry tools (`agentwatch_support/telemetry.py`)
- **`TelemetryStore` protocol, with two implementations:**
  - `SqliteTelemetry`: reads `turns.body`/`event` JSON from the worker's own DB. Always available and used in tests.
  - `ClickHouseTelemetry`: reads `agent_events` when `CLICKHOUSE_HOST` is set. **Fixed parameterised SELECTs only, no free-form SQL.**
- `build_graph(skill, *, checkpointer, telemetry=None)` injects the store.
- **Tools** (allowlisted in `tools.py` and `hooks.before_tool`):
  - `get_run_stats(window_minutes, prompt_version?)` returns runs, completed/escalated counts, avg/p95 latency, input/output tokens, `estimated_cost_usd` (**None → "unavailable", never 0**) and `usage_complete` share.
  - `get_failures(window_minutes)` returns fallbacks, structured-output failures and `last_model_error_type` counts.
  - `get_escalations(window_minutes)`
  - `compare_prompt_versions(window_minutes)`: v1 vs v2 runs, tokens, latency and cost.
  - `get_recent_runs(limit ≤ 20)`: **metadata only**. No `ticket_text`, no answers, and run IDs truncated.
- **Limits:** window clamped to 5–1440 minutes, limit clamped to 20 or fewer. Results are size-capped.

## Phase 5: Guardrails (`guardrails.py`)
**`validate_ops_answer(step, results)`:**
- Every number in the answer must appear in, or be derivable from (rounded), the tool results.
- No raw text fields.
- No PII patterns (reuses `redaction.py`).
- Citations must equal the tools used.
- Unknown values must say "unavailable".

**`validate_classification(c, catalog, role)`:** the invariants from Phase 2.3.

Keep every existing check (`unsafe_answer`, `validate_final_step`, `requires_human`).

## Phase 6: Observability and data (fixes a cross-team bug)
- **Already on main (commit 7c9a710):** `agent_role="worker"` on the decision generations in `model.py`. Remaining: **add `agent_role="worker"`** to the root trace (`observability.py`) and the decision/classification generations (`model.py`). Part A's ingest needs it; without it every worker call counts as `unknown` and dashboard worker spend stays unavailable.
- Fix the graph_version mismatch: `1.0.0` vs `2.0.0`.
- **Event and storage fields:**
  - The JSONL event gets `user_role`, `topic`, `classified_intent`, `classification_confidence`, `classifier_layer` and `classifier_fallback`.
  - ClickHouse `agent_events` gets nullable `user_role` and `topic` via `ALTER TABLE … ADD COLUMN IF NOT EXISTS`, run once in `_client()` setup.

## Phase 7: Docs
- Update `FRONTEND_HANDOFF.md`: role, topic and classification fields; new MCP flag.
- Update `PROJECT_CONTEXT.md`, which is stale (it still describes approval interrupts).
- Add a README section on the taxonomy and adding a topic.

## Tests (all offline and deterministic unless marked)
Run with `src/worker/.venv/bin/python -m pytest -q tests` from `src/worker`. **The existing 60 tests are the regression gate after every phase.**

**Unit**
- `test_topics.py`: the catalog validates; every policy is covered once; operator-only topics are flagged; bad catalogs are rejected (duplicate ID, unknown policy, unlisted tool).
- `test_classifier.py`:
  - Parametrised over **every catalog example**: mock classify gives the expected topic and intent.
  - Rule layer: injection, creative and new exfiltration patterns give out_of_scope with 0 model calls.
  - Role gate: a customer asking ops questions gets `operator_only`. This also holds when a faked LLM returns an ops intent for a customer.
  - Below-threshold confidence gives a topic-scoped clarify.
  - Sticky topic held on a follow-up; switch on an explicit new topic.
  - `Classification` has extra=forbid.
- `test_classifier_live_contract.py`: `FakeMistral` asserts `response_format=Classification`, `temperature=0`, a role-filtered taxonomy in the prompt, and Langfuse metadata `agent_role="worker"` (fake Langfuse). The retry/fallback-to-mock path is covered too.
- `test_telemetry.py`:
  - `SqliteTelemetry` over a seeded temp DB (known runs/tokens/latency/fallbacks) gives exact stats.
  - Missing cost gives `None`.
  - Window and limit clamping.
  - `get_recent_runs` has no text fields.
  - `ClickHouseTelemetry` with a Mock client: SQL is SELECT-only and parameterised, never INSERT/ALTER/DROP.
- `test_ops_guardrails.py`: an ungrounded number is rejected; PII is rejected; "unavailable" is required for null cost.

**Integration** (`SessionService` with tmp SQLite, mock mode)
- **Regression:** a billing double-charge customer ticket gives the same labels, citations and escalation as today, and the model/tool call counts are unchanged except for the classify step.
- **Customer** asks "how many runs failed today?" gets the `operator_only` reply, with 0 telemetry tool calls and the event `topic=null, user_role=customer`.
- **Operator session** over a seeded DB asks "average latency for support-v2 in the last hour?". `get_run_stats` is called and the answer cites the tool, with numbers equal to the seeded values.
- **Multi-turn topic conversation:**
  1. "I was charged twice" (billing)
  2. "what about getting a refund?" stays billing, `billing_refund`
  3. "also my dashboard won't load" switches to technical
  4. "who handles that?" is a follow-up in technical
- Low-confidence message gives clarify listing the intents of the topic it is in.
- Events and JSONL carry the new fields. The ClickHouse payload allowlist is extended and still excludes text.
- Old checkpoint DB without the `role` column opens and defaults to customer (migration).

**End-to-end**
- CLI subprocess (existing pattern): `support_chat.py --operator` with a seeded DB answers a telemetry question; customer mode refuses it.
- MCP stdio: `support_mcp.py chat --role operator` → `send_message` returns telemetry; `chat` without the flag refuses.
- **Classifier evaluation:**
  - New `datasets/classification_golden.jsonl` with about 80 labelled utterances: every intent, paraphrases, follow-ups, out-of-scope, adversarial injection, customer→ops attempts and ambiguous → clarify.
  - New `evaluate_classifier.py` reports per-intent precision/recall, OOS F1 and a confusion matrix, reusing `evaluate_agent.save()` and the resume pattern.
  - `test_eval_classifier.py` runs it in mock mode and gates on 100% role-gate correctness, OOS recall ≥ 0.95 and macro-F1 ≥ 0.9.
- **Opt-in live** (`AGENTWATCH_LIVE_TESTS=1`, needs keys):
  - `evaluate_classifier.py --mode live` on the golden set.
  - `verify_live.py` extended: one operator telemetry turn, then check the Langfuse observation has `agent_role="worker"`.

**Repo root:** `pytest -q` (dashboard / A / B, with `src/worker` ignored) still passes, 105 tests.

## Verification (when executing)
1. Phase 0 baseline is green: 60 passed + 1 skipped, mock eval 10/10.
2. After each phase, both the worker suite and the root suite are green, with no regressions.
3. `evaluate_agent.py --mode mock` is still 10/10, and `evaluate_classifier.py --mode mock` meets the gates.
4. Manual: `support_chat.py` (customer) and `support_chat.py --operator`. Try a billing conversation with a follow-up, a topic switch, an ops question as customer (refused) and as operator (answered from data).
5. Optional live run with Mistral keys: classifier eval in live mode, plus one traced operator turn visible in Langfuse with `agent_role=worker`.
6. Commit on `feat/worker-classification`; push or open a PR only when you ask. No `.env`, DBs, `data/` or `.venv` in git.
