"""One portable redacted event per run, including recovery after an interrupted append."""
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

from filelock import FileLock

from . import clickhouse_store, redaction
from .config import SETTINGS
from .guardrails import validate_final_step
from .schemas import AgentStep


def make_event(state, policy_version):
    result = state["final_response"]
    step = AgentStep.model_validate(state["current_step"])
    if state.get("edited_answer"):
        step = step.model_copy(update={"answer": state["edited_answer"]})
    valid = not validate_final_step(step, state["evidence"])
    usage = state["token_usage"]
    classified = state.get("classification") or {}
    live = state["mode"] == "live"
    complete = live and not state["structured_output_failures"]
    price_in = os.getenv("AGENTWATCH_INPUT_USD_PER_MILLION")
    price_out = os.getenv("AGENTWATCH_OUTPUT_USD_PER_MILLION")
    cost = None
    if complete and price_in and price_out:
        cost = (usage["input"] * float(price_in) + usage["output"] * float(price_out)) / 1e6
    end = datetime.fromisoformat(state["completed_at"])
    start = datetime.fromisoformat(state["started_at"])
    event = {
        "schema_version": "1.0", "timestamp": state["completed_at"], "session_id": state["session_id"],
        "run_id": state["run_id"], "turn_id": state["turn_id"], "langfuse_trace_id": state.get("trace_id"),
        "status": result["status"], "requires_human": result["requires_human"],
        "approval_status": state.get("approval_status"), "model": SETTINGS.model if live else "mock",
        "prompt_version": state["prompt_version"], "policy_version": policy_version,
        "policy_source": "skills/customer_support/policies.json", "policy_validated": valid,
        "guardrails_resolved": valid and not state["fallback_used"], "feedback": None,
        "input_tokens": usage["input"], "output_tokens": usage["output"], "usage_complete": complete,
        "estimated_cost_usd": cost, "latency_seconds": (end - start).total_seconds(),
        "redaction_rule_version": redaction.RULE_VERSION,
        **{k: state.get(k) for k in ("tool_calls", "structured_output_attempts", "structured_output_failures",
                                      "last_model_error_type", "fallback_used")},
        # Request classification (labels and scores only, never text).
        "user_role": state.get("user_role") or "customer",
        "topic": classified.get("topic") if classified.get("scope") in {"in_scope", "clarify"} else None,
        "classification_scope": classified.get("scope"),
        "classified_intent": classified.get("intent"),
        "classification_confidence": classified.get("confidence"),
        "classifier_layer": classified.get("layer"),
        "classifier_fallback": bool(classified.get("fallback")),
    }
    try:
        fields = {"user_message_redacted": redaction.redact(state["ticket_text"]),
                  "answer": redaction.redact(result["answer"]),
                  "ticket_id": hashlib.sha256(state["ticket_id"].encode()).hexdigest() if state["ticket_id"] else None}
        # Classification fields are only portable after matching the retrieved local policy.
        if valid:
            fields.update(policy_id=step.policy_id, citations=result["citations"],
                          **{k: result[k] for k in ("category", "intent", "priority", "routing_destination")})
        event.update(fields, redaction_status="complete")
    except Exception:
        event["redaction_status"] = "metadata_only"
    return event


def append_event(event, root):
    directory = Path(root) / event["timestamp"][:10]
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "agentwatch-runs.jsonl"
    record = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
    with FileLock(str(path) + ".lock"), path.open("a+b") as output:
        output.seek(0)
        while True:
            start = output.tell()
            line = output.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                output.truncate(start)
                break
            if json.loads(line)["run_id"] == event["run_id"]:
                return
        output.write(record)
        output.flush()
        os.fsync(output.fileno())
    clickhouse_store.submit(event)
