"""Compare prompt V1 and V2 on the same fixed ticket set."""

from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import asdict
from pathlib import Path
from typing import Any

from worker import classify_ticket


ROOT = Path(__file__).resolve().parent


def load_tickets() -> list[dict[str, str]]:
    return json.loads((ROOT / "tickets.json").read_text(encoding="utf-8"))


def is_correct(result: dict[str, Any], ticket: dict[str, str]) -> bool:
    return all(
        (
            result["category"] == ticket["expected_category"],
            result["priority"] == ticket["expected_priority"],
            result["route"] == ticket["expected_route"],
        )
    )


def run_version(version: str, mode: str, repeats: int) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    tickets = load_tickets()
    for repeat in range(repeats):
        for ticket in tickets:
            result = asdict(
                classify_ticket(ticket["id"], ticket["text"], version, mode)
            )
            result["repeat"] = repeat + 1
            result["correct"] = is_correct(result, ticket)
            rows.append(result)

    return {
        "prompt_version": version,
        "mode": mode,
        "requests": len(rows),
        "correct": sum(bool(row["correct"]) for row in rows),
        "accuracy": round(sum(bool(row["correct"]) for row in rows) / len(rows), 4),
        "total_input_tokens": sum(int(row["input_tokens"]) for row in rows),
        "total_output_tokens": sum(int(row["output_tokens"]) for row in rows),
        "total_tokens": sum(int(row["total_tokens"]) for row in rows),
        "median_latency_seconds": round(
            statistics.median(float(row["latency_seconds"]) for row in rows), 4
        ),
        "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare AgentWatch prompts")
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output", default="evaluation_results.json")
    args = parser.parse_args()
    if args.repeats < 1:
        raise ValueError("--repeats must be at least 1")

    v1 = run_version("V1", args.mode, args.repeats)
    v2 = run_version("V2", args.mode, args.repeats)
    summary = {
        "status": "MOCK ESTIMATE - DO NOT PRESENT AS API EVIDENCE"
        if args.mode == "mock"
        else "LIVE API MEASUREMENT",
        "v1": v1,
        "v2": v2,
        "comparison": {
            "input_tokens_saved_by_v1": v2["total_input_tokens"] - v1["total_input_tokens"],
            "total_tokens_saved_by_v1": v2["total_tokens"] - v1["total_tokens"],
            "accuracy_change_v1_minus_v2": round(v1["accuracy"] - v2["accuracy"], 4),
            "median_latency_change_v1_minus_v2": round(
                v1["median_latency_seconds"] - v2["median_latency_seconds"], 4
            ),
        },
    }
    output_path = ROOT / args.output
    output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    printable = {**summary, "v1": {k: v for k, v in v1.items() if k != "rows"}, "v2": {k: v for k, v in v2.items() if k != "rows"}}
    print(json.dumps(printable, indent=2))
    print(f"\nFull results: {output_path}")


if __name__ == "__main__":
    main()
