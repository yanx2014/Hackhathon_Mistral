"""AgentWatch Assistant: read-only Q&A over the dashboard's 4 data blocks.

Mistral Large 4 with function tools that wrap backend.py getters. No tool can change
anything: approvals stay on the Dashboard's buttons.

stream_turn() yields the same event protocol as the Agora89 assistant UI:
  {"type": "status", "text"}            a tool is running ("Looking up the forecast…")
  {"type": "token",  "text"}            streamed reply text
  {"type": "sources","items": [...]}    data blocks used: {"label", "source"}
  {"type": "error",  "text"}            the turn failed; nothing invented
  {"type": "done"}

Tracing: one Langfuse span per turn, a generation per Mistral round and a span per tool
call. All are tagged agent_role="supervisor" so Part A's ingest keeps them out of worker
spend without making worker minutes unavailable (any other role becomes 'unknown').
"""
from __future__ import annotations

import contextlib
import json
import os
from typing import Any, Iterator, Optional

from src.common.contracts import budget_check
from src.dashboard import backend

MODEL = os.getenv("MISTRAL_MODEL", "mistral-large-4")
MAX_ROUNDS = 4
TRACE_META = {"agent_role": "supervisor", "component": "assistant-chat"}

SYSTEM_PROMPT = """You are the AgentWatch assistant. AgentWatch monitors an AI support agent (the
"worker"): its cost, tokens and latency, a Timestral forecast of the next 10 minutes of cost, and a
supervisor (Mistral Large 4) that recommends KEEP, ROLLBACK_PROMPT (V2 -> V1) or PAUSE.

Rules:
- You are read-only. Use the tools to look up data; never invent or estimate numbers that the tools
  did not return. If a value is null it is UNAVAILABLE. Say so, and never treat it as 0.
- Worker spending counts only agent_role='worker' calls. Calls with agent_role='unknown' are
  "unattributed" and excluded. Explain this when costs are unavailable.
- Every tool result has "source": LIVE or SAMPLE. If any data you use is SAMPLE, say clearly that it is
  sample data, not a real result.
- Forecast totals are sums of per-minute quantiles, not a quantile of the total.
- The budget check compares the forecast P50 total for the next 10 minutes with the operator's budget
  for that window.
- You cannot approve, reject or change anything. For actions, point the user to the Dashboard page
  (Supervision & impact: "Ask supervisor", then Approve/Reject).
- Be concise. Use short markdown: bullets and small tables. Quote IDs and timestamps (UTC) when useful."""

_NUM = {"type": "integer", "minimum": 5, "maximum": 240,
        "description": "Window length in minutes (default 60)."}
TOOL_SPECS = {
    "get_worker_metrics": ("worker metrics", "Looking up worker metrics…",
                           "Block 1: worker request count, cost, input/output tokens, latency p50/p95 "
                           "and unattributed calls over the last N minutes.",
                           {"minutes": _NUM}),
    "get_cost_history": ("history", "Reading the cost history…",
                         "Block 2: worker cost per minute (null = unavailable) with requests, "
                         "unattributed calls, tokens, latency and prompt version.", {"minutes": _NUM}),
    "get_forecast": ("forecast", "Looking up the forecast…",
                     "Block 3: latest Timestral forecast: id, cutoff, P10/P50/P90 per minute and totals "
                     "for the next 10 minutes, model, revision and input coverage.", {}),
    "get_backtest": ("backtest", "Checking the backtest…",
                     "Block 3: frozen 10-minute holdout backtest: MAE of Timestral vs the "
                     "last-5-minute baseline, coverage, protocol.", {}),
    "get_supervision_state": ("supervision", "Checking the supervisor…",
                              "Block 4: active prompt (V1/V2), paused state, pending and latest "
                              "supervisor recommendation, decision history and the budget check.", {}),
    "get_prompt_evals": ("before/after", "Reading the V1 vs V2 evaluation…",
                         "Block 4: V1 vs V2 results on the same tickets: accuracy, avg tokens, "
                         "avg cost, median latency.", {}),
}
TOOLS = [{"type": "function", "function": {
    "name": name, "description": desc,
    "parameters": {"type": "object", "properties": props, "required": []}}}
    for name, (_, _, desc, props) in TOOL_SPECS.items()]


# --------------------------------------------------------------------------- tools
def _dump(x: Any) -> Any:
    if hasattr(x, "model_dump"):
        return x.model_dump(mode="json")
    if isinstance(x, list):
        return [_dump(v) for v in x]
    return x


def _minutes(args: dict) -> int:
    try:
        return max(5, min(240, int(args.get("minutes", 60))))
    except (TypeError, ValueError):
        return 60


def run_tool(name: str, args: dict, *, budget: float) -> tuple[dict, str]:
    """Execute one read-only tool. Returns (payload, source)."""
    if name == "get_worker_metrics":
        r = backend.get_worker_metrics(_minutes(args))
        data = _dump(r.value)
    elif name == "get_cost_history":
        r = backend.get_cost_history(_minutes(args))
        data = [{"minute_utc": p.minute_utc.strftime("%H:%M"), "cost_usd": p.cost_usd,
                 "requests": p.requests, "unattributed": p.unattributed,
                 "prompt": p.prompt_version} for p in r.value]
    elif name == "get_forecast":
        r = backend.get_latest_forecast()
        fc = r.value
        data = None if fc is None else {
            "forecast_id": fc.forecast_id, "cutoff_utc": fc.cutoff_utc.isoformat(),
            "model": f"{fc.model_name}@{fc.model_revision[:12]}", "source_of_inputs": fc.source,
            "minutes": [t.strftime("%H:%M") for t in fc.future_timestamps_utc],
            "p10": fc.p10, "p50": fc.p50, "p90": fc.p90,
            "total_p10": sum(fc.p10), "total_p50": fc.total_p50, "total_p90": fc.total_p90,
            "input_window": fc.input_window.model_dump(mode="json")}
    elif name == "get_backtest":
        r = backend.get_backtest()
        bt = r.value
        data = None if bt is None else {k: v for k, v in _dump(bt).items()
                                        if k not in ("history", "history_timestamps")}
    elif name == "get_supervision_state":
        r = backend.get_supervision()
        fc = backend.get_latest_forecast().value
        spend = backend.get_worker_metrics().value.cost_usd
        sup = _dump(r.value)
        if sup:
            for key in ("pending", "latest"):
                if sup.get(key):
                    sup[key].pop("context", None)   # keep the payload small
        data = {"state": sup, "budget_check": _dump(budget_check(budget, fc, spend))}
    elif name == "get_prompt_evals":
        r = backend.get_prompt_evals()
        data = [dict(_dump(e), accuracy=e.accuracy) for e in r.value]
    else:
        return {"error": f"unknown tool {name}"}, backend.SAMPLE
    return {"source": r.source, "note": r.note, "data": data}, r.source


# --------------------------------------------------------------------------- clients
def unavailable_reason() -> Optional[str]:
    if not os.getenv("MISTRAL_API_KEY"):
        return "MISTRAL_API_KEY is not set in .env"
    try:
        _mistral_class()
    except ImportError:
        return "the `mistralai` package is not installed (pip install -r requirements.txt)"
    return None


def _mistral_class():
    try:
        from mistralai.client import Mistral   # mistralai >= 2
    except ImportError:
        from mistralai import Mistral          # older SDKs
    return Mistral


def make_client():
    return _mistral_class()(api_key=os.environ["MISTRAL_API_KEY"])


def tracing_enabled() -> bool:
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY", "").startswith("pk-lf-")
                and os.getenv("LANGFUSE_SECRET_KEY", "").startswith("sk-lf-")
                and "..." not in os.getenv("LANGFUSE_PUBLIC_KEY", ""))


def make_langfuse():
    if not tracing_enabled():
        return None
    from langfuse import get_client
    return get_client()


class _NoObs:
    def update(self, **_): pass


@contextlib.contextmanager
def _obs(lf, **kw):
    if lf is None:
        yield _NoObs()
        return
    with lf.start_as_current_observation(**kw) as o:
        yield o


# --------------------------------------------------------------------------- turn
def _text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "".join(getattr(c, "text", "") or "" for c in content)


def stream_turn(history: list[dict], *, budget: float, client=None, lf=None,
                model: Optional[str] = None) -> Iterator[dict]:
    """history: [{"role": "user"|"assistant", "content": str}, ...] ending with the user's message."""
    model = model or MODEL
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}] + [
        {"role": m["role"], "content": m["content"]} for m in history]
    sources: dict[str, str] = {}
    try:
        client = client or make_client()
        with _obs(lf, name="agentwatch-assistant", as_type="agent",
                  input=history[-1]["content"] if history else "", metadata=TRACE_META) as turn:
            reply = ""
            for _round in range(MAX_ROUNDS):
                content, calls, usage = "", {}, None
                with _obs(lf, name="assistant-mistral", as_type="generation", model=model,
                          input=messages, metadata=TRACE_META) as gen:
                    for event in client.chat.stream(model=model, messages=messages, tools=TOOLS,
                                                    tool_choice="auto"):
                        chunk = getattr(event, "data", event)
                        usage = getattr(chunk, "usage", None) or usage
                        if not chunk.choices:
                            continue
                        delta = chunk.choices[0].delta
                        text = _text(delta.content)
                        if text:
                            content += text
                            yield {"type": "token", "text": text}
                        for i, tc in enumerate(delta.tool_calls or []):
                            idx = tc.index if getattr(tc, "index", None) is not None else i
                            slot = calls.setdefault(idx, {"id": None, "name": "", "arguments": ""})
                            slot["id"] = tc.id or slot["id"]
                            slot["name"] = tc.function.name or slot["name"]
                            a = tc.function.arguments
                            slot["arguments"] += json.dumps(a) if isinstance(a, dict) else (a or "")
                    gen.update(output={"content": content, "tool_calls": list(calls.values())},
                               usage_details={k: v for k, v in {
                                   "input": getattr(usage, "prompt_tokens", None),
                                   "output": getattr(usage, "completion_tokens", None),
                                   "total": getattr(usage, "total_tokens", None)}.items()
                                   if v is not None} or None)
                reply += content
                if not calls:
                    break
                ordered = [calls[k] for k in sorted(calls)]
                messages.append({"role": "assistant", "content": content, "tool_calls": [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                    for c in ordered]})
                for c in ordered:
                    label, status, _, _ = TOOL_SPECS.get(c["name"], (c["name"], "Working…", "", {}))
                    yield {"type": "status", "text": status}
                    try:
                        args = json.loads(c["arguments"] or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    with _obs(lf, name=f"tool:{c['name']}", as_type="tool", input=args,
                              metadata=TRACE_META) as span:
                        try:
                            payload, src = run_tool(c["name"], args, budget=budget)
                        except Exception as e:  # noqa: BLE001  (the model sees the failure)
                            payload, src = {"error": f"{type(e).__name__}: {e}"}, "ERROR"
                        span.update(output=payload)
                    sources[label] = src
                    messages.append({"role": "tool", "name": c["name"], "tool_call_id": c["id"],
                                     "content": json.dumps(payload, default=str)})
            else:
                note = "\n\n_(Stopped after too many lookups. Try a narrower question.)_"
                reply += note
                yield {"type": "token", "text": note}
            turn.update(output=reply)
    except Exception as e:  # noqa: BLE001
        yield {"type": "error", "text": f"Something went wrong: {type(e).__name__}: {e}"}
        return
    finally:
        if lf is not None:
            with contextlib.suppress(Exception):
                lf.flush()
    if sources:
        yield {"type": "sources", "items": [{"label": k, "source": v} for k, v in sources.items()]}
    yield {"type": "done"}
