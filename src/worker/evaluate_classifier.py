"""Evaluate the request classifier on the labelled golden set (per-label precision/recall, OOS, role gate).

    python evaluate_classifier.py --mode mock --output classification_results.mock.json
    python evaluate_classifier.py --mode live --force-llm --output classification_results.live.json   # needs MISTRAL_API_KEY
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from agentwatch_support.classifier import RequestClassifier
from agentwatch_support.session_service import now
from agentwatch_support.skills import CustomerSupportSkill
from evaluate_agent import save

DATASET = Path(__file__).parent / "datasets" / "classification_golden.jsonl"
GATES = {"macro_f1": 0.9, "oos_recall": 0.95, "role_gate_accuracy": 1.0}


def label(c):
    return c["intent"] if c["scope"] == "in_scope" else c["scope"]


def load(path=DATASET):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def metrics(rows):
    pairs = [(label(r["expected"]), label(r["predicted"])) for r in rows]
    labels = sorted({p for pair in pairs for p in pair})
    per = {}
    for name in labels:
        tp = sum(e == name and p == name for e, p in pairs)
        fp = sum(e != name and p == name for e, p in pairs)
        fn = sum(e == name and p != name for e, p in pairs)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per[name] = {"precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3), "support": tp + fn}
    supported = [v["f1"] for v in per.values() if v["support"]]
    gate_rows = [r for r in rows if r["expected"].get("reason") == "operator_only"]
    return {
        "cases": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "accuracy": round(sum(r["correct"] for r in rows) / len(rows), 3) if rows else 0.0,
        "macro_f1": round(sum(supported) / len(supported), 3) if supported else 0.0,
        "oos_recall": per.get("out_of_scope", {}).get("recall", 0.0),
        "role_gate_accuracy": round(sum(r["correct"] for r in gate_rows) / len(gate_rows), 3) if gate_rows else 1.0,
        "per_label": per,
        "confusions": [{"expected": e, "predicted": p, "count": n}
                       for (e, p), n in Counter((e, p) for e, p in pairs if e != p).most_common()],
    }


def evaluate(classifier, cases, *, mode="mock", force_llm=False):
    rows = []
    for index, case in enumerate(cases):
        context = case.get("context") or {}
        state = {"ticket_text": case["text"], "user_role": case["role"], "mode": mode, "retries": 1,
                 "delay_seconds": 1, "run_id": None, "topic": context.get("topic"),
                 "verified_facts": {"last_citations": context.get("last_citations", []),
                                    "last_intent": context.get("last_intent")}}
        result, meta = classifier.classify(state, force_llm=force_llm)
        predicted = result.model_dump(include={"scope", "topic", "intent", "confidence", "reason"})
        expected = case["expected"]
        correct = all(predicted[k] == expected[k] for k in ("scope", "topic", "intent"))
        if expected.get("reason"):
            correct = correct and predicted["reason"] == expected["reason"]
        rows.append({"case": index, "text": case["text"], "role": case["role"], "expected": expected,
                     "predicted": predicted, "layer": meta["layer"], "fallback": meta["fallback"], "correct": correct})
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--force-llm", action="store_true", help="live: skip the keyword shortcut")
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--output", default="classification_results.json")
    args = parser.parse_args(argv)
    started = now()
    rows = evaluate(RequestClassifier(CustomerSupportSkill.load()), load(args.dataset),
                    mode=args.mode, force_llm=args.force_llm)
    summary = metrics(rows)
    gates = {name: summary[name] >= floor for name, floor in GATES.items()}
    report = {"report_version": 1, "mode": args.mode, "force_llm": args.force_llm, "dataset": Path(args.dataset).name,
              "started_at": started, "completed_at": now(), **summary, "gates": gates, "rows": rows}
    output = Path(args.output).resolve()
    save(output, report)
    print(json.dumps({k: report[k] for k in ("mode", "cases", "correct", "accuracy", "macro_f1", "oos_recall",
                                             "role_gate_accuracy", "gates")}, indent=2))
    for row in rows:
        if not row["correct"]:
            print("MISS", row["text"], "| expected", row["expected"], "| got", row["predicted"])
    return 0 if all(gates.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
