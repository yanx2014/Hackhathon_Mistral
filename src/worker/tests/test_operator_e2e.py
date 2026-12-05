"""End to end: CLI and MCP processes with operator/customer roles, and the classifier evaluation gate."""
import asyncio
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from telemetry_seed import seed

ROOT = Path(__file__).resolve().parents[1]


def chat(tmp, text, *args):
    env = {**os.environ, "AGENTWATCH_CHECKPOINT_DB": str(tmp / "db"), "AGENTWATCH_RUN_DIR": str(tmp / "runs"),
           "CLICKHOUSE_HOST": ""}
    return subprocess.run([sys.executable, str(ROOT / "support_chat.py"), *args], input=text, text=True,
                          capture_output=True, env=env, check=True, timeout=60).stdout


def test_cli_operator_and_customer(tmp_path):
    seed(tmp_path / "db")
    operator = chat(tmp_path, "How many runs in the last hour?\n/quit\n", "--operator")
    assert "| operator" in operator and "4 runs" in operator and "get_run_stats" in operator
    customer = chat(tmp_path, "How many runs in the last hour?\n/quit\n")
    assert "| customer" in customer and "I can only help with support questions" in customer
    assert "get_run_stats" not in customer


def test_mcp_roles(tmp_path):
    seed(tmp_path / "db")

    async def session(role_args, message):
        params = StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "support_mcp.py"), "chat", *role_args],
            env={"AGENTWATCH_CHECKPOINT_DB": str(tmp_path / "db"), "AGENTWATCH_RUN_DIR": str(tmp_path / "runs"),
                 "CLICKHOUSE_HOST": "", "PYTHONUTF8": "1"})
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            created = (await client.call_tool("create_session", {})).structuredContent
            result = await client.call_tool("send_message", {"session_id": created["session_id"], "message": message,
                                                             "run_id": str(uuid4())})
            return created, result

    async def scenario():
        created, result = await session(["--role", "operator"], "How many runs in the last hour?")
        assert created["role"] == "operator" and not result.isError
        reply = result.structuredContent
        assert reply["final_response"]["citations"] == ["get_run_stats"] and reply["topic"] == "agent_operations"
        _, refused = await session([], "How many runs in the last hour?")
        assert refused.structuredContent["final_response"]["intent"] == "out_of_scope"
        # A customer server can't drive an operator conversation, even with its ID.
        params = StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "support_mcp.py"), "chat"],
            env={"AGENTWATCH_CHECKPOINT_DB": str(tmp_path / "db"), "AGENTWATCH_RUN_DIR": str(tmp_path / "runs"),
                 "CLICKHOUSE_HOST": "", "PYTHONUTF8": "1"})
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            crossed = await client.call_tool("send_message", {"session_id": created["session_id"],
                                                              "message": "Show recent runs", "run_id": str(uuid4())})
            assert crossed.isError

    asyncio.run(asyncio.wait_for(scenario(), 120))


def test_classifier_evaluation_meets_its_gates(tmp_path):
    from evaluate_classifier import GATES, main
    import json
    output = tmp_path / "classification.json"
    assert main(["--mode", "mock", "--output", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["cases"] >= 80 and all(report["gates"].values())
    assert report["role_gate_accuracy"] == GATES["role_gate_accuracy"] == 1.0
    assert report["per_label"]["out_of_scope"]["recall"] >= GATES["oos_recall"]
