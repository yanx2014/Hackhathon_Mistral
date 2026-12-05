"""Run either AgentWatch MCP server over local stdio using the project interpreter."""
import argparse
from typing import Any
from uuid import UUID

from mcp.server.fastmcp import FastMCP

from agentwatch_support.guardrails import validate_ticket
from agentwatch_support.runner import public_response
from agentwatch_support.session_service import SessionService
from agentwatch_support.skills import CustomerSupportSkill
from agentwatch_support.tools import lookup_policy, search_policies


def policy_server(skill):
    server = FastMCP("AgentWatch policies")

    @server.tool(name="search_policies")
    def search(query: str) -> list[dict[str, str]]:
        """Find candidate policies for a product support question. Confirm candidates with lookup_policy."""
        return search_policies(skill, validate_ticket(query))

    @server.tool(name="lookup_policy")
    def lookup(policy_id: str) -> dict[str, Any]:
        """Read the exact classification fields, guidance and source policy for one known ID."""
        evidence = lookup_policy(skill, policy_id)
        return {**evidence, "customer_guidance": skill.by_id(policy_id).customer_guidance}

    @server.resource("agentwatch://policies/catalog", mime_type="application/json")
    def catalog() -> dict[str, Any]:
        """List the version and policy IDs available to this server."""
        return {"schema_version": skill.bundle.schema_version, "policies": skill.compact_catalog()}

    return server


def chat_server(service, mode, role="customer"):
    """`role` is fixed when the server is launched; MCP clients cannot change it."""
    server = FastMCP("AgentWatch conversations")

    @server.tool()
    def create_session() -> dict[str, Any]:
        """Start a new conversation and return its first assistant message."""
        return service.get_session(service.create_session(role))

    @server.tool()
    def send_message(session_id: UUID, message: str, run_id: UUID) -> dict[str, Any]:
        """Answer one user message. Reuse its run UUID when retrying the same submission."""
        if service.get_session(str(session_id)).get("role", "customer") != role:
            raise ValueError("This conversation belongs to a different role")
        return public_response(service.send_message(str(session_id), message, mode=mode, run_id=str(run_id)))

    @server.tool()
    def get_messages(session_id: UUID) -> list[dict[str, str]]:
        """Read the ordered assistant and user transcript of the selected conversation."""
        return service.get_messages(str(session_id))

    @server.tool()
    def retry_turn(session_id: UUID) -> dict[str, Any]:
        """Continue a checkpointed execution after the worker process was interrupted."""
        return public_response(service.retry(str(session_id)))

    @server.tool()
    def close_session(session_id: UUID) -> dict[str, Any]:
        """Close a conversation while retaining its transcript."""
        service.close_session(str(session_id))
        return {"session_id": str(session_id), "closed": True}

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="server", required=True)
    sub.add_parser("policies")
    chat = sub.add_parser("chat")
    chat.add_argument("--mode", choices=("mock", "live"), default="mock")
    chat.add_argument("--role", choices=("customer", "operator"), default="customer",
                      help="operator sessions may ask about the worker's own run telemetry (read-only)")
    args = parser.parse_args()
    if args.server == "policies":
        policy_server(CustomerSupportSkill.load()).run(transport="stdio")
    else:
        with SessionService() as service:
            chat_server(service, args.mode, args.role).run(transport="stdio")


if __name__ == "__main__":
    main()
