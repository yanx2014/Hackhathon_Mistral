"""Interactive support chat, scriptable session commands and the original ticket CLI."""
import argparse
import json
from uuid import uuid4

from .session_service import SessionService
from .prompts import prompt_version
from .supervisor_state import WorkerControlUnavailable, WorkerPaused, control_enabled


def public_response(state):
    """JSON-safe frontend contract, for a completed customer turn."""
    keys = ("session_id", "run_id", "turn_id", "status", "token_usage", "final_response",
            "trace_id", "pending_action", "approval_status", "prompt_version", "fallback_used",
            "user_role", "topic", "classification")
    result = {key: state.get(key) for key in keys}
    return result


def display(state):
    response = state["final_response"]
    print("Assistant:", response["answer"])
    print("Status:", response["status"], "| Citations:", ", ".join(response["citations"]) or "none")


def run_ticket(ticket_id, ticket, mode="mock", auto_approve=False):
    with SessionService() as service:
        sid = service.create_session()
        return service.send_message(sid, ticket, ticket_id=ticket_id, mode=mode)


CHAT_HELP = ("/new  /sessions  /open SESSION_ID  /history  /status  /retry  /close  /mode mock|live\n"
             "/prompt support-v1|support-v2  /help  /quit")


def show_opening(metadata):
    if metadata["turn_id"] == 0 and metadata["opening_message"]:
        print("Assistant:", metadata["opening_message"]["content"])


def chat_main(argv=None):
    parser = argparse.ArgumentParser(description="AgentWatch support chat")
    parser.add_argument("--session-id")
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--operator", action="store_true",
                        help="Start operator sessions: support topics plus read-only run telemetry.")
    args = parser.parse_args(argv)
    mode = args.mode
    role = "operator" if args.operator else "customer"
    version = None if control_enabled() else prompt_version()
    with SessionService() as service:
        sid = args.session_id or service.create_session(role)
        print("AgentWatch | Session", sid, "|", mode, "|", service.get_session(sid).get("role", "customer"))
        print(CHAT_HELP)
        metadata = service.get_session(sid)
        show_opening(metadata)
        while True:
            try:
                line = input("You> ").strip()
                if not line:
                    continue
                command, _, arg = line.partition(" ")
                if command == "/quit":
                    return
                if command == "/help":
                    print(CHAT_HELP)
                elif command == "/new":
                    sid = service.create_session(role)
                    print("Session", sid)
                    show_opening(service.get_session(sid))
                elif command == "/sessions":
                    print(json.dumps(service.list_sessions(), indent=2))
                elif command == "/open":
                    metadata = service.get_session(arg)
                    sid = arg
                    print("Session", sid)
                    show_opening(metadata)
                elif command == "/close":
                    service.close_session(sid)
                    print("Session closed. Use /new or /open.")
                elif command == "/mode":
                    if arg not in ("mock", "live"):
                        raise ValueError("Choose live or mock")
                    mode = arg
                    print("Mode", mode)
                elif command == "/prompt":
                    if control_enabled():
                        print("Worker prompt is managed by the supervisor.")
                    else:
                        version = prompt_version(arg)
                        print("Worker prompt", version)
                elif command == "/retry":
                    state = service.retry(sid)
                    display(state)
                elif command == "/status":
                    metadata = service.get_session(sid)
                    print(json.dumps(metadata, indent=2))
                elif command == "/history":
                    for message in service.get_messages(sid):
                        label = "You" if message["role"] == "user" else "Assistant"
                        print(f"{label}: {message['content']}")
                elif line.startswith("/"):
                    print(CHAT_HELP)
                else:
                    state = service.send_message(sid, line, mode=mode, version=version)
                    display(state)
            except (EOFError, KeyboardInterrupt):
                print()
                return
            except ValueError as exc:
                print(str(exc))
            except (WorkerPaused, WorkerControlUnavailable) as exc:
                print(str(exc))
            except RuntimeError as exc:
                print(f"Worker unavailable ({type(exc).__name__}). Check configuration and use /retry.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticket-id")
    parser.add_argument("--ticket", default="I was charged twice for my subscription.")
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--auto-approve", action="store_true", help=argparse.SUPPRESS)  # Legacy no-op.
    sub = parser.add_subparsers(dest="command")
    session = sub.add_parser("session").add_subparsers(dest="op", required=True)
    session.add_parser("create").add_argument("--role", choices=("customer", "operator"), default="customer")
    for op in ("send", "get", "history", "messages", "close"):
        child = session.add_parser(op)
        child.add_argument("--session-id", required=True)
        if op == "send":
            child.add_argument("--message", required=True)
            child.add_argument("--run-id")
            child.add_argument("--mode", choices=("mock", "live"), default=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.command is None:
        result = run_ticket(args.ticket_id or str(uuid4()), args.ticket, args.mode, args.auto_approve)
    else:
        with SessionService() as service:
            if args.op == "create":
                result = service.get_session(service.create_session(args.role))
            elif args.op == "send":
                result = service.send_message(args.session_id, args.message, mode=args.mode, run_id=args.run_id)
            elif args.op == "messages":
                result = service.get_messages(args.session_id)
            elif args.op == "close":
                service.close_session(args.session_id)
                result = {"closed": True}
            elif args.op == "history":
                result = service.get_history(args.session_id)
            else:
                result = service.get_session(args.session_id)
    if isinstance(result, dict) and "token_usage" in result:
        result = public_response(result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
