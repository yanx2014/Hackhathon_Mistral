"""Export redacted candidates and record an explicit, per-example dataset decision."""
import argparse
import json
import re
from pathlib import Path
from uuid import UUID

from filelock import FileLock

from agentwatch_support import redaction
from agentwatch_support.session_service import now
from evaluate_agent import save


def eligible(event):
    return (event.get("schema_version") == "1.0" and event.get("redaction_status") == "complete"
            and event.get("policy_validated") is True and event.get("guardrails_resolved") is True
            and event.get("policy_id") in event.get("citations", []) and bool(event.get("answer"))
            and event.get("status") in {"approved", "completed", "escalated"}
            and event.get("approval_status") != "rejected"
            and (event.get("approval_status") in {"approved", "edited"} or event.get("feedback") == "positive"))


def candidate(event):
    if not eligible(event):
        return None
    data = {k: event[k] for k in ("run_id", "policy_id", "policy_source", "policy_version", "model",
                                  "prompt_version", "approval_status", "citations")}
    data.update(question=redaction.redact(event["user_message_redacted"]), answer=redaction.redact(event["answer"]))
    return data


def run_export(root, runs, *, decision=None, run_id=None, reviewer=None, version=None):
    root, runs = Path(root), Path(runs)
    for name in ("approved", "rejected", "candidates"):
        (root / name).mkdir(parents=True, exist_ok=True)
    if decision:
        if decision not in ("approve", "reject") or not reviewer or not reviewer.strip():
            raise ValueError("An explicit decision and reviewer are required")
        run_id = str(UUID(run_id))
        if not version or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", version):
            raise ValueError("Supply a dataset version")
    count = 0
    with FileLock(str(root / ".review.lock")):
        for path in sorted(runs.glob("*/agentwatch-runs.jsonl")):
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.endswith("\n"):
                        break
                    event = json.loads(line)
                    ident = str(UUID(event["run_id"]))
                    if decision and ident != run_id:
                        continue
                    pending = root / "candidates" / (ident + ".json")
                    rejected = root / "rejected" / pending.name
                    reviewed = rejected.exists() or any((root / "approved").glob("*/" + pending.name))
                    if reviewed:
                        pending.unlink(missing_ok=True)
                        if decision:
                            raise ValueError("Example already reviewed")
                        continue
                    record = candidate(event)
                    if record is None:
                        pending.unlink(missing_ok=True)
                        continue
                    if not decision:
                        save(pending, record)
                        count += 1
                        continue
                    # Re-read the event and require the exact candidate the reviewer inspected.
                    if not pending.exists() or record != json.loads(pending.read_text(encoding="utf-8")):
                        raise ValueError("Export and inspect the current candidate before review")
                    audit = {"reviewer": reviewer.strip(), "reviewed_at": now(), "dataset_version": version,
                             "run_id": ident, "decision": decision}
                    if decision == "reject":
                        save(rejected, audit)
                    else:
                        destination = root / "approved" / version
                        destination.mkdir(parents=True, exist_ok=True)
                        save(destination / pending.name, {**record, **audit})
                    pending.unlink()
                    return 1
    if decision:
        raise ValueError("No eligible event for this run")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", default="datasets")
    parser.add_argument("--runs", default="data/runs")
    parser.add_argument("--decision", choices=("approve", "reject"))
    parser.add_argument("--run-id")
    parser.add_argument("--reviewer")
    parser.add_argument("--version")
    args = parser.parse_args()
    print(run_export(args.datasets, args.runs, decision=args.decision, run_id=args.run_id,
                     reviewer=args.reviewer, version=args.version))
