# Deliverable manifest

- Complete LangGraph support-agent loop with bounded model/tool calls.
- Native Mistral `chat.parse` structured output using the proven SDK path.
- Langfuse root agent observation and nested generation observations.
- Versioned JSON policy records supply classification fields, match phrases and customer guidance.
- Two allowlisted read-only tools: policy search and exact policy lookup.
- Deterministic evidence, citation, sensitive-data, promise, and risk guardrails.
- Persistent assistant opening, immediate policy replies, scope redirection and specialist guidance.
- Mock runner, live runner, policy evaluation, and PowerShell automation.
- Offline tests for all ten policy samples, tools, guardrails, graph behavior,
  scope, migration and MCP protocol behavior, and the Mistral live-call contract.
- Local chat and policy MCP servers with integration skills under `skills/`.
- Original successful worker, evaluator, tickets, notes, and live-run record in
  `legacy_baseline/` for comparison and rollback.

Secrets, virtual environments, caches, and API-generated live evaluation data
are intentionally excluded from the archive.
