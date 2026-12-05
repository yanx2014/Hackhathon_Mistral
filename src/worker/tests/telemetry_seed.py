"""Shared helper: seed a worker SQLite DB with known run events (relative to now)."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import uuid4

BASE = {"status": "completed", "prompt_version": "support-v1", "latency_seconds": 1.0, "input_tokens": 100,
        "output_tokens": 20, "estimated_cost_usd": None, "usage_complete": True, "fallback_used": False,
        "structured_output_failures": 0, "last_model_error_type": None, "model": "mistral-large-4-0", "topic": "billing",
        "user_message_redacted": "SECRET TEXT", "answer": "SECRET ANSWER"}

# 4 runs inside the last hour, 1 operator telemetry turn (excluded), 1 run two days ago (outside 24h).
RUNS = [
    dict(minutes_ago=5, latency_seconds=1.0, input_tokens=100, output_tokens=20),
    dict(minutes_ago=10, latency_seconds=2.0, input_tokens=200, output_tokens=40, status="escalated", prompt_version="support-v2"),
    dict(minutes_ago=20, latency_seconds=3.0, input_tokens=300, output_tokens=60, fallback_used=True,
         structured_output_failures=2, last_model_error_type="HTTP429", status="escalated", prompt_version="support-v2"),
    dict(minutes_ago=50, latency_seconds=4.0, input_tokens=400, output_tokens=80),
    dict(minutes_ago=1, latency_seconds=0.01, input_tokens=0, output_tokens=0, topic="agent_operations"),
    dict(minutes_ago=2 * 1440, latency_seconds=99.0, input_tokens=9999, output_tokens=9999),
]


def seed(path, runs=RUNS, now=None):
    now = now or datetime.now(timezone.utc)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS turns (session_id TEXT, turn_id INTEGER, run_id TEXT UNIQUE, "
                   "body TEXT NOT NULL, event TEXT, delivered INTEGER DEFAULT 0, PRIMARY KEY(session_id, turn_id))")
        sid = str(uuid4())
        for turn, run in enumerate(runs, 1):
            run = dict(run)
            ts = now - timedelta(minutes=run.pop("minutes_ago"))
            rid = str(uuid4())
            event = {**BASE, **run, "timestamp": ts.isoformat(), "run_id": rid, "session_id": sid}
            db.execute("INSERT INTO turns(session_id,turn_id,run_id,body,event) VALUES (?,?,?,?,?)",
                       (sid, turn, rid, "{}", json.dumps(event)))
