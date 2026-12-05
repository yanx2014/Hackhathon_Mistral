"""Langfuse root trace helper. It becomes a no-op without credentials."""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator


@contextmanager
def trace_agent_run(run_id: str, mode: str, version: str) -> Iterator[Any]:
    if mode != "live" or not os.getenv("LANGFUSE_PUBLIC_KEY") or not os.getenv("LANGFUSE_SECRET_KEY"):
        yield None
        return
    from langfuse import get_client

    client = get_client()
    with client.start_as_current_observation(
        name="agentwatch-support-agent",
        as_type="agent",
        trace_context={"trace_id": run_id.replace("-", "")},
        input={"run_id": run_id},
        metadata={"agent_role": "worker", "graph_version": "3.0.0", "mode": mode, "run_id": run_id, "prompt_version": version},
    ) as observation:
        yield observation
    client.flush()
