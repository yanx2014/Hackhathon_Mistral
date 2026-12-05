---
name: agentwatch-policy
description: Inspect AgentWatch policy evidence through its read-only policy MCP server when implementing or checking support classification and routing.
---

Read `agentwatch://policies/catalog` for the installed bundle version and known IDs. Use `classify_request` to identify a local policy or a clarification request. For Teams meetings and OneDrive sync, `search_microsoft_learn` returns scoped public links after classification. Use `search_policies` to find candidates from the customer’s issue, then use `lookup_policy` on a relevant candidate. A search ranking alone provides insufficient evidence for a classification.

Check category, intent, priority and proposed destination against the returned record. Use its policy ID as the citation and its customer guidance for specialist next steps. If none of the candidates describe the issue, ask which part of the service is affected or explain the supported scope. The chat server runs this decision flow for customer conversations.
