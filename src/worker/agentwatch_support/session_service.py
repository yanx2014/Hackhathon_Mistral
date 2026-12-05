"""Durable conversation operations shared by the ticket CLI and evaluator."""
import hashlib
import json
import logging
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from filelock import FileLock
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from . import event_store
from .graph import build_graph
from .guardrails import validate_ticket
from .conversation import OPERATOR_WELCOME, WELCOME
from .observability import trace_agent_run
from .prompts import prompt_version
from .supervisor_state import approved_prompt
from .skills import CustomerSupportSkill, PROJECT_ROOT
from .telemetry import default_store

ROLES = ("customer", "operator")

LOG = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc).isoformat()


class SessionService:
    def __init__(self, path=None, run_dir=None, skill=None, telemetry=None):
        self.path = PROJECT_ROOT / (path or os.getenv("AGENTWATCH_CHECKPOINT_DB", "data/checkpoints/agentwatch.sqlite"))
        self.run_dir = PROJECT_ROOT / (run_dir or os.getenv("AGENTWATCH_RUN_DIR", "data/runs"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, closed INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS session_openings (
                session_id TEXT PRIMARY KEY REFERENCES sessions(session_id), content TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS run_requests (
                run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, message_hash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS turns (
                session_id TEXT, turn_id INTEGER, run_id TEXT UNIQUE, body TEXT NOT NULL,
                event TEXT, delivered INTEGER DEFAULT 0, PRIMARY KEY(session_id, turn_id));
        """)
        # Migration: sessions created before roles existed are customer sessions.
        if "role" not in {row[1] for row in self.connection.execute("PRAGMA table_info(sessions)")}:
            self.connection.execute("ALTER TABLE sessions ADD COLUMN role TEXT NOT NULL DEFAULT 'customer'")
            self.connection.commit()
        skill = skill or CustomerSupportSkill.load()
        self.policy_version = hashlib.sha256(skill.bundle.model_dump_json().encode()).hexdigest()
        self.telemetry = telemetry or default_store(self.path)
        self.graph = build_graph(skill, checkpointer=SqliteSaver(self.connection), telemetry=self.telemetry)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.connection.close()

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=30)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def list_sessions(self):
        with self._db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM sessions ORDER BY created_at DESC")]

    def create_session(self, role="customer"):
        """`role` is a trusted, launch-time choice (CLI flag / MCP server flag), never read from messages."""
        if role not in ROLES:
            raise ValueError(f"Unknown role: {role}")
        sid = str(uuid4())
        with self._db() as db:
            db.execute("INSERT INTO sessions(session_id,created_at,role) VALUES (?,?,?)", (sid, now(), role))
            db.execute("INSERT INTO session_openings VALUES (?,?)",
                       (sid, OPERATOR_WELCOME if role == "operator" else WELCOME))
        return sid

    def _lock(self, sid):
        return FileLock(str(self.path) + "." + str(UUID(sid)) + ".lock")

    @staticmethod
    def _config(sid):
        return {"configurable": {"thread_id": sid}}

    def _metadata(self, sid):
        with self._db() as db:
            row = db.execute("SELECT s.*, o.content FROM sessions s LEFT JOIN session_openings o USING(session_id) "
                             "WHERE s.session_id=?", (sid,)).fetchone()
        if row is None:
            raise ValueError("Unknown session")
        metadata = dict(row)
        content = metadata.pop("content")
        metadata["opening_message"] = {"role": "assistant", "content": content} if content else None
        return metadata

    def get_session(self, sid):
        with self._lock(sid):
            metadata = self._metadata(sid)
            snapshot = self._sync(sid)
            metadata["status"] = snapshot.values.get("status", "empty")
            metadata.update(turn_id=snapshot.values.get("turn_id", 0), pending_action=snapshot.values.get("pending_action"),
                            run_id=snapshot.values.get("run_id"))
            return metadata

    def _snapshot(self, sid):
        config = self._config(sid)
        snapshot = self.graph.get_state(config)
        if snapshot.next in {("human_review",), ("prepare_review",)}:
            # Release only obsolete review checkpoints. Other interrupted work
            # keeps its explicit retry semantics. The new nodes never execute a route.
            self.graph.invoke(Command(resume=True) if snapshot.interrupts else None,
                              config=config, durability="sync")
            snapshot = self.graph.get_state(config)
        return snapshot

    def _sync(self, sid):
        snapshot = self._snapshot(sid)
        state = snapshot.values
        if state.get("completed_at") and not snapshot.next:
            body = {k: state.get(k) for k in ("session_id", "turn_id", "run_id", "ticket_id", "ticket_text",
                    "started_at", "completed_at", "final_response", "approval_status", "token_usage",
                    "trace_id", "prompt_version", "fallback_used", "last_model_error_type", "structured_output_attempts",
                    "structured_output_failures", "status", "mode", "auto_approve", "user_role", "topic",
                    "classification")}
            try:
                event = json.dumps(event_store.make_event(state, self.policy_version))
            except Exception as exc:
                LOG.warning("Event construction failed for %s (%s)", state["run_id"], type(exc).__name__)
                event = None
            with self._db() as db:
                db.execute("INSERT INTO turns(session_id,turn_id,run_id,body,event) VALUES (?,?,?,?,?) "
                           "ON CONFLICT(session_id,turn_id) DO UPDATE SET event=coalesce(turns.event,excluded.event)",
                           (sid, state["turn_id"], state["run_id"], json.dumps(body), event))
        with self._db() as db:
            for row in db.execute("SELECT run_id,event FROM turns WHERE session_id=? AND delivered=0 AND event IS NOT NULL", (sid,)):
                try:
                    event_store.append_event(json.loads(row["event"]), self.run_dir)
                except Exception as exc:
                    LOG.warning("Event delivery pending for %s (%s)", row["run_id"], type(exc).__name__)
                else:
                    db.execute("UPDATE turns SET delivered=1 WHERE run_id=?", (row["run_id"],))
        return snapshot

    def get_history(self, sid):
        with self._lock(sid):
            self._metadata(sid)
            self._sync(sid)
            with self._db() as db:
                return [json.loads(row[0]) for row in db.execute(
                    "SELECT body FROM turns WHERE session_id=? ORDER BY turn_id", (sid,))]

    def get_messages(self, sid):
        """Chronological transcript, including the durable assistant opening."""
        opening = self._metadata(sid)["opening_message"]
        messages = [opening] if opening else []
        for turn in self.get_history(sid):
            messages.extend([{"role": "user", "content": turn["ticket_text"]},
                             {"role": "assistant", "content": turn["final_response"]["answer"]}])
        return messages

    def close_session(self, sid):
        with self._lock(sid):
            self._metadata(sid)
            if self._sync(sid).next:
                raise ValueError("Resolve the pending turn before closing")
            with self._db() as db:
                db.execute("UPDATE sessions SET closed=1 WHERE session_id=?", (sid,))

    def send_message(self, sid, message, *, ticket_id="", mode="mock", auto_approve=False,
                     run_id=None, retries=2, delay_seconds=1, version=None):
        message = validate_ticket(message)
        run_id = str(UUID(run_id)) if run_id else str(uuid4())
        with self._lock(sid):
            metadata = self._metadata(sid)
            snapshot = self._sync(sid)
            with self._db() as db:
                row = db.execute("SELECT body FROM turns WHERE run_id=?", (run_id,)).fetchone()
            if row:
                previous = json.loads(row[0])
                if previous["session_id"] != sid or previous["ticket_text"] != message:
                    raise ValueError("Run ID already used for a different request")
                return previous
            if metadata["closed"]:
                raise ValueError("Session is closed")
            if snapshot.next and snapshot.values.get("run_id") != run_id:
                raise ValueError("Resolve or resume the pending turn first")
            # Read the B gate once per new invocation, before reserving a request.
            # An interrupted turn may resume only if unpaused, with its checkpointed prompt.
            selected = approved_prompt()
            if not snapshot.next and selected is None:
                selected = prompt_version(version)
            # Reserve caller-supplied UUIDs across sessions before any model request.
            digest = hashlib.sha256(message.encode()).hexdigest()
            with self._db() as db:
                db.execute("INSERT OR IGNORE INTO run_requests VALUES (?,?,?)", (run_id, sid, digest))
                owner = db.execute("SELECT session_id,message_hash FROM run_requests WHERE run_id=?", (run_id,)).fetchone()
                if tuple(owner) != (sid, digest):
                    raise ValueError("Run ID already used for a different request")
            if snapshot.next:
                if snapshot.values.get("run_id") != run_id or snapshot.values.get("ticket_text") != message:
                    raise ValueError("Resolve or resume the pending turn first")
                return self._invoke(sid, run_id, snapshot.values["mode"], None)
            messages = [HumanMessage(content=message)]
            if not snapshot.values.get("turn_id") and metadata["opening_message"]:
                messages.insert(0, AIMessage(content=metadata["opening_message"]["content"], id=f"welcome-{sid}"))
            initial = {
                "session_id": sid, "run_id": run_id, "turn_id": snapshot.values.get("turn_id", 0) + 1,
                "ticket_id": ticket_id or "", "ticket_text": message, "mode": mode, "auto_approve": False,
                "prompt_version": selected, "messages": messages, "started_at": now(), "completed_at": "",
                "trace_id": run_id.replace("-", "") if mode == "live" and os.getenv("LANGFUSE_PUBLIC_KEY")
                            and os.getenv("LANGFUSE_SECRET_KEY") else None,
                "tool_calls": 0, "model_calls": 0, "corrections": 0, "evidence": [], "search_results": [],
                "final_response": {}, "current_step": {}, "validation_errors": [], "pending_action": None,
                "approved": None, "edited_answer": None, "approval_status": None,
                "token_usage": {"input": 0, "output": 0, "total": 0}, "fallback_used": False,
                "structured_output_attempts": 0, "structured_output_failures": 0, "last_model_error_type": None,
                "retries": retries, "delay_seconds": delay_seconds,
                # Per-turn classification; `topic` is deliberately not reset so conversations stay on topic.
                "user_role": metadata.get("role") or "customer", "classification": {}, "topic_policy_ids": [],
                "telemetry_results": {}, "ops_answer_source": None,
            }
            return self._invoke(sid, run_id, mode, initial)

    def retry(self, sid):
        """Continue a checkpointed execution after an interrupted CLI process."""
        with self._lock(sid):
            self._metadata(sid)
            snapshot = self._sync(sid)
            if snapshot.interrupts or not snapshot.next:
                raise ValueError("No interrupted execution to retry")
            approved_prompt()  # Pause blocks resumption; do not replace the pinned checkpoint prompt.
            return self._invoke(sid, snapshot.values["run_id"], snapshot.values["mode"], None)

    def _invoke(self, sid, run_id, mode, command):
        version = command["prompt_version"] if isinstance(command, dict) else self.graph.get_state(self._config(sid)).values["prompt_version"]
        with trace_agent_run(run_id, mode, version) as observation:
            result = self.graph.invoke(command, config=self._config(sid), durability="sync")
            if observation is not None:
                observation.update(output={"status": result.get("status")}, metadata={
                    key: result.get(key) for key in ("run_id", "turn_id", "session_id", "structured_output_attempts",
                                                     "structured_output_failures", "last_model_error_type", "fallback_used")})
        self._sync(sid)
        return result
