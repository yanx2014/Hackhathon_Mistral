"""Run independent, resumable policy cases against the same worker as the CLI."""
import argparse
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from filelock import FileLock

from agentwatch_support.config import SETTINGS
from agentwatch_support.prompts import prompt_version
from agentwatch_support.session_service import SessionService, now
from agentwatch_support.skills import CustomerSupportSkill


def save(path, report):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as out:
        temp = Path(out.name)
        try:
            json.dump(report, out, indent=2)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def evaluate(service, skill, path, *, mode="mock", retries=2, delay_seconds=1, resume=False):
    model = SETTINGS.model if mode == "live" else "mock"
    sources = Path(__file__).parent / "agentwatch_support"
    worker_digest = hashlib.sha256()
    for name in ("model.py", "schemas.py", "prompts.py", "guardrails.py", "graph.py", "conversation.py"):
        worker_digest.update((sources / name).read_text(encoding="utf-8").encode())
    contract = {"report_version": 2, "worker_digest": worker_digest.hexdigest(), "mode": mode, "model": model, "prompt_version": prompt_version(),
                "policy_version": hashlib.sha256(skill.bundle.model_dump_json().encode()).hexdigest()}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock"):
        report = {**contract, "started_at": now(), "rows": [],
                  "evidence_label": "LIVE MISTRAL API" if mode == "live" else "DETERMINISTIC MOCK"}
        if resume and path.exists():
            report = json.loads(path.read_text(encoding="utf-8"))
            if any(report.get(k) != v for k, v in contract.items()):
                raise ValueError("Report mode, model, prompt, policy or schema is incompatible with this evaluation")
        rows = report["rows"]
        done = {r["case_id"] for r in rows}
        expected = {p.id for p in skill.bundle.policies}
        if len(done) != len(rows) or not done <= expected:
            raise ValueError("Invalid or duplicate case IDs in report")
        for idx, policy in enumerate(skill.bundle.policies, 1):
            if policy.id in done:
                continue
            start = time.monotonic()
            run_id = str(uuid4())
            row = {"case_id": policy.id, "policy_id": policy.id, "run_id": run_id, "started_at": now(),
                   "model": model, "attempts": 0, "structured_output_attempts": 0, "structured_output_failures": 0,
                   "last_model_error_type": None, "fallback_used": False, "correct": False,
                   "status": "failed", "error_type": None, "error_message": None, "trace_id": None}
            try:
                sid = service.create_session()
                row["session_id"] = sid
                state = service.send_message(sid, policy.sample_ticket, mode=mode,
                                             ticket_id=f"EVAL-{idx:02d}", run_id=run_id,
                                             retries=retries, delay_seconds=delay_seconds)
                result = state.get("final_response", {})
                matched = all(result.get(k) == getattr(policy, k) for k in
                              ("category", "intent", "priority", "routing_destination"))
                correct = bool(matched and policy.id in result.get("citations", []) and not state["fallback_used"]
                               and result.get("status") in {"completed", "escalated"} and result.get("approved") is None)
                row.update(result=result, correct=correct, status="passed" if correct else "failed",
                           attempts=state["structured_output_attempts"], token_usage=state.get("token_usage"),
                           **{k: state.get(k) for k in ("structured_output_attempts", "structured_output_failures",
                                                        "last_model_error_type", "fallback_used", "trace_id")})
                if not correct:
                    row.update(error_type=("PolicyValidation" if state.get("validation_errors") else
                                           state.get("last_model_error_type") if state["fallback_used"] else None) or "PolicyMismatch",
                               error_message="The worker did not produce the expected verified policy response.")
            except Exception as exc:
                # Provider exception text can include request bodies or authentication headers.
                row.update(error_type=type(exc).__name__, error_message="The case did not complete.")
            row.update(completed_at=now(), duration=round(time.monotonic() - start, 3))
            rows.append(row)
            done.add(policy.id)
            correct_count = sum(r["correct"] for r in rows)
            report.update(cases=len(rows), correct=correct_count, accuracy=correct_count / len(rows),
                          completed_at=now() if done == expected else None)
            save(path, report)
            print(f"{mode} {len(rows)}/{len(expected)} {policy.id} {row['status']}", flush=True)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--output", default="evaluation_results.json")
    parser.add_argument("--retries", type=int, choices=range(3), default=2)
    parser.add_argument("--delay-seconds", type=float, default=1)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--publish-analytics", action="store_true", help="Send evaluation events to the configured ClickHouse table")
    args = parser.parse_args()
    if not args.publish_analytics:
        os.environ["CLICKHOUSE_HOST"] = ""  # Synthetic evaluation data stays out of operational analytics.
    if args.delay_seconds < 0:
        parser.error("--delay-seconds must be nonnegative")
    skill = CustomerSupportSkill.load()
    with SessionService(skill=skill) as service:
        report = evaluate(service, skill, args.output, mode=args.mode, retries=args.retries,
                          delay_seconds=args.delay_seconds, resume=args.resume)
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=2))
    return int(any(not row["correct"] for row in report["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
