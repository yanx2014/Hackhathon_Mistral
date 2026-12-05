"""Real stdio clients exercise discovery, tool schemas, errors and persistent transcripts."""
import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def connect(kind, tmp):
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "support_mcp.py"), kind],
                                   env={"AGENTWATCH_CHECKPOINT_DB": str(tmp / "db"), "AGENTWATCH_RUN_DIR": str(tmp / "runs"),
                                        "CLICKHOUSE_HOST": "", "PYTHONUTF8": "1"})
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        yield client


async def call(client, name, **args):
    result = await client.call_tool(name, args)
    assert not result.isError, result.content
    return result.structuredContent


def test_policy_mcp(tmp_path):
    async def scenario():
        async with connect("policies", tmp_path) as c:
            assert {t.name for t in (await c.list_tools()).tools} == {"search_policies", "lookup_policy", "classify_request", "search_microsoft_learn"}
            match = await call(c, "classify_request", query="Our vendor needs access to a SharePoint site")
            assert match["policy_id"] == "m365_external_guest_access"
            assert (await c.call_tool("search_microsoft_learn", {"policy_id": "billing_invoice"})).isError
            resource, = (await c.list_resources()).resources
            catalog = json.loads((await c.read_resource(resource.uri)).contents[0].text)
            assert len(catalog["policies"]) == 14
            hits = (await call(c, "search_policies", query="I was billed twice"))["result"]
            policy = await call(c, "lookup_policy", policy_id=hits[0]["policy_id"])
            assert policy["policy_id"] == "billing_double_charge" and policy["customer_guidance"]
            assert (await c.call_tool("lookup_policy", {"policy_id": "missing"})).isError
    asyncio.run(asyncio.wait_for(scenario(), 45))


def test_chat_mcp(tmp_path):
    async def scenario():
        async with connect("chat", tmp_path) as c:
            assert {t.name for t in (await c.list_tools()).tools} == {
                "create_session", "send_message", "get_messages", "close_session", "retry_turn"}
            session = await call(c, "create_session")
            sid = session["session_id"]
            assert session["opening_message"]["role"] == "assistant"
            send = dict(session_id=sid, message="Someone else accessed my account.", run_id=str(uuid4()))
            turn = await call(c, "send_message", **send)
            assert turn["status"] == "escalated" and turn["final_response"]["citations"] == ["security_unauthorized_access"]
            assert (await call(c, "send_message", **send))["turn_id"] == 1
        async with connect("chat", tmp_path) as c:
            messages = (await call(c, "get_messages", session_id=sid))["result"]
            assert [m["role"] for m in messages] == ["assistant", "user", "assistant"]
            assert (await c.call_tool("retry_turn", {"session_id": sid})).isError
            assert (await call(c, "close_session", session_id=sid))["closed"]
            assert (await c.call_tool("send_message", {**send, "run_id": str(uuid4())})).isError
    asyncio.run(asyncio.wait_for(scenario(), 60))
