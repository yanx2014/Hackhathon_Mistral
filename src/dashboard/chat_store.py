"""Stored Assistant conversations (local SQLite, single trusted operator).

No Streamlit in here so it is easy to test. One file holds every conversation:
`AGENTWATCH_CHAT_DB` (default `agentwatch_chats.db` in the repo root, gitignored).
There is no per-user ownership: like Part D's local CLI, it is meant for the operator
running this app. A hosted, multi-user deployment would need auth in front of it.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]
TITLE_MAX = 48

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    sources_json TEXT,
    error INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (conversation_id, idx)
);
"""


def default_path() -> Path:
    return Path(os.getenv("AGENTWATCH_CHAT_DB") or ROOT / "agentwatch_chats.db")


def make_title(text: str) -> str:
    """First user message -> short single-line title."""
    t = re.sub(r"\s+", " ", text or "").strip() or "New conversation"
    return t if len(t) <= TITLE_MAX else t[:TITLE_MAX - 1].rstrip() + "…"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class ChatStore:
    def __init__(self, path: Optional[Path | str] = None):
        self.path = Path(path) if path else default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        # SQLite's transaction context commits or rolls back. Explicitly close
        # the handle as well so Windows can release it at the end of each operation.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    # ------------------------------------------------------------------ conversations
    def create(self, title: str) -> str:
        cid, now = str(uuid.uuid4()), _now()
        with self._db() as db:
            db.execute("INSERT INTO conversations VALUES (?, ?, ?, ?)", (cid, make_title(title), now, now))
        return cid

    def list(self) -> list[dict]:
        """Newest activity first."""
        with self._db() as db:
            rows = db.execute("SELECT id, title, created_at, updated_at FROM conversations "
                              "ORDER BY updated_at DESC").fetchall()
        return [{**dict(r), "updated_at": datetime.fromisoformat(r["updated_at"])} for r in rows]

    def get(self, cid: str) -> Optional[dict]:
        with self._db() as db:
            r = db.execute("SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
                           (cid,)).fetchone()
        return dict(r) if r else None

    def rename(self, cid: str, title: str) -> None:
        with self._db() as db:
            db.execute("UPDATE conversations SET title = ? WHERE id = ?", (make_title(title), cid))

    def delete(self, cid: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM conversations WHERE id = ?", (cid,))

    # ------------------------------------------------------------------ messages
    def append(self, cid: str, message: dict) -> None:
        """Store one chat message ({role, content, sources?, error?}) and bump the conversation."""
        with self._db() as db:
            idx = db.execute("SELECT COALESCE(MAX(idx) + 1, 0) FROM messages WHERE conversation_id = ?",
                             (cid,)).fetchone()[0]
            db.execute("INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?)", (
                cid, idx, message["role"], message.get("content") or "",
                json.dumps(message["sources"]) if message.get("sources") else None,
                int(bool(message.get("error")))))
            db.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (_now(), cid))

    def messages(self, cid: str) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT role, content, sources_json, error FROM messages "
                              "WHERE conversation_id = ? ORDER BY idx", (cid,)).fetchall()
        out = []
        for r in rows:
            m = {"role": r["role"], "content": r["content"]}
            if r["sources_json"]:
                m["sources"] = json.loads(r["sources_json"])
            if r["error"]:
                m["error"] = True
            out.append(m)
        return out


def group_label(updated_at: datetime, now: Optional[datetime] = None) -> str:
    """Claude-style recency buckets, in the operator's local time."""
    now = (now or datetime.now(timezone.utc)).astimezone()
    days = (now.date() - updated_at.astimezone().date()).days
    if days <= 0:
        return "Today"
    if days == 1:
        return "Yesterday"
    if days < 7:
        return "Previous 7 days"
    return "Older"
