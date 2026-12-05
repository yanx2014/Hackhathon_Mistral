# Verified live baseline

This is the successful real Mistral API result produced before the LangGraph
redesign. The corresponding trace was received in Langfuse.

```json
{
  "ticket_id": "DEMO-1",
  "category": "billing",
  "priority": "medium",
  "route": "billing_team",
  "reason": "Customer reports duplicate charge on subscription.",
  "prompt_version": "V2",
  "model": "mistral-large-4-0",
  "input_tokens": 490,
  "output_tokens": 607,
  "total_tokens": 1097,
  "latency_seconds": 11.1266,
  "mode": "live"
}
```

This record proves the original native `Mistral.chat.parse` and Langfuse path.
It is not a benchmark and should not be generalized beyond that single call.
