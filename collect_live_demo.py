"""Run two priced, matched ten-ticket cohorts at one ticket per minute."""
import argparse
import json
import logging
import os
import sqlite3
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

import httpx
from clickhouse_connect.driver.exceptions import OperationalError
from dotenv import load_dotenv
from filelock import FileLock

from agentwatch_backend import ch_client, controls, readiness, verify_ticket
from src.supervisor.controls import Controls


# Versioned membership keeps historical comparisons and paid cohort resumes valid.
COHORT_POLICY_IDS = (
    "billing_double_charge", "billing_refund", "account_cancellation", "technical_login",
    "technical_password_reset", "technical_dashboard", "sales_upgrade", "billing_invoice",
    "security_unauthorized_access", "sales_enterprise",
)


class TicketMeasurement(TypedDict):
    version: str
    case: str
    correct: bool
    cost_usd: float | None
    trace_id: str
    start_epoch: float


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", type=Path, help="directory of an existing private cohort")
    args = parser.parse_args()
    load_dotenv(Path(__file__).with_name(".env"))
    from langfuse import get_client

    from src.worker.agentwatch_support.session_service import SessionService
    from src.worker.agentwatch_support.skills import CustomerSupportSkill

    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    primary = controls()
    # The worker and reader share this process and its tracing-enabled SDK client.
    lf = get_client()
    root = Path("data/private")
    root.mkdir(exist_ok=True, parents=True)
    run = (args.resume or Path(tempfile.mkdtemp(prefix="live-cohorts-", dir=root))).resolve()
    if not run.is_dir():
        raise ValueError("Unknown cohort directory")
    print(run, flush=True)
    benchmark = run / "benchmark-v1.sqlite"
    Controls(str(benchmark)).init_worker("support-agent", prompt="V1")
    skill = CustomerSupportSkill.load()
    policies = [skill.by_id(pid) for pid in COHORT_POLICY_IDS]
    lock = FileLock(run / "collection.lock")
    lock.acquire(timeout=0)
    result_file = run / "results.json"
    rows: list[TicketMeasurement] = json.loads(result_file.read_bytes()) if result_file.exists() else []
    live_db = os.environ["AGENTWATCH_STATE_DB"]
    spent = sum(cost if (cost := row["cost_usd"]) is not None else 0.10 for row in rows)
    try:
        # Measure the reference version in its own state DB, then the active V2
        # through production controls. The operational worker is never switched here.
        for version in ("V1", "V2"):
            for policy in policies:
                if any(r["version"] == version and r["case"] == policy.id for r in rows):
                    continue
                if rows:
                    now = time.time()
                    time.sleep(max(0, (int(rows[-1]["start_epoch"]) // 60 + 1) * 60 + 2 - now))
                active = primary.get_worker("support-agent")
                if active["paused"] or active["prompt"] != "V2":
                    raise RuntimeError("The live control state changed; collection stopped")
                # Reserve 10 cents for the next bounded, plain-text ticket.
                if spent + 0.10 > 0.39:
                    raise RuntimeError("Collection reached its spend reserve")
                os.environ["AGENTWATCH_STATE_DB"] = str(benchmark) if version == "V1" else live_db
                ticket_id = f"demo-{version}-{policy.id}"
                saved = run / f"{version}-{policy.id}.json"
                if saved.exists():
                    with sqlite3.connect(run / "sessions.sqlite") as db:
                        row = db.execute("SELECT body FROM turns WHERE json_extract(body, '$.ticket_id') = ?",
                                         (ticket_id,)).fetchone()
                    if row is None:
                        raise RuntimeError("Ticket attempt is unresolved; inspect its receipt before continuing")
                    state = json.loads(row[0])
                    started = datetime.fromisoformat(state["started_at"])
                else:
                    started = datetime.now(UTC)
                    with saved.open("x") as f:
                        json.dump({"status": "attempt_started", "started_utc": started.isoformat()}, f)
                    with SessionService(path=run / "sessions.sqlite", run_dir=run / "runs") as service:
                        state = service.send_message(service.create_session(), policy.sample_ticket,
                                                     mode="live", ticket_id=ticket_id, retries=0)
                receipt = {"source": "live_provider_test_ticket", "trace_id": state.get("trace_id"),
                           "started_utc": started.isoformat(), "worker_prompt": state.get("prompt_version"),
                           "provider_attempts": state["structured_output_attempts"]}
                saved.write_text(json.dumps(receipt))
                if receipt["worker_prompt"] != f"support-{version.lower()}":
                    raise RuntimeError("Unexpected prompt on the worker")
                for delay in (1, 3, 5, 10, 15):
                    time.sleep(delay)
                    try:
                        ch = ch_client()
                        try:
                            result = verify_ticket(ch, lf, receipt)
                            available = readiness(ch)
                        finally:
                            ch.close()
                    except (OperationalError, httpx.TransportError) as exc:
                        print("Verification retry", type(exc).__name__, flush=True)
                        continue
                    observed = result["observations"]
                    if result["status"] == "worker_cost_verified":
                        break
                    if (state["structured_output_failures"] and len(observed) == receipt["provider_attempts"]
                            and all(r["agent_role"] == "worker" and r["prompt_version"] == version for r in observed)
                            and any(r["input_tokens"] is None or r["output_tokens"] is None for r in observed)):
                        # Preserve a real failed, unpriced call in its original cohort.
                        break
                else:
                    raise RuntimeError("Incomplete price readback; see saved receipt before retrying")
                reply = state.get("final_response") or {}
                correct = (all(reply.get(k) == getattr(policy, k) for k in
                               ("category", "intent", "priority", "routing_destination"))
                           and policy.id in reply.get("citations", []) and not state["fallback_used"]
                           and reply.get("status") in {"completed", "escalated"} and reply.get("approved") is None)
                cost = (sum(o["cost_usd"] for o in observed)
                        if result["status"] == "worker_cost_verified" else None)
                spent += 0.10 if cost is None else cost
                rows.append({"version": version, "case": policy.id, "correct": correct,
                             "cost_usd": cost, "trace_id": receipt["trace_id"],
                             "start_epoch": started.timestamp()})
                pending = result_file.with_suffix(".tmp")
                pending.write_text(json.dumps(rows, indent=2))
                pending.replace(result_file)
                print(len(rows), version, policy.id, correct, round(spent, 6), available, flush=True)
        evidence = {"source": "measured_worker_evaluation", "versions": {}}
        for version in ("V1", "V2"):
            cohort = [r for r in rows if r["version"] == version]
            known_costs = [cost for r in cohort if (cost := r["cost_usd"]) is not None]
            evidence["versions"][version] = {
                "sample_size": len(cohort), "accuracy": sum(r["correct"] for r in cohort) / len(cohort),
                "avg_cost_usd": sum(known_costs) / len(cohort) if len(known_costs) == len(cohort) else None}
        (run / "evidence.json").write_text(json.dumps(evidence, indent=2))
    finally:
        os.environ["AGENTWATCH_STATE_DB"] = live_db
        lock.release()


if __name__ == "__main__":
    main()
