"""Read the supervisor's single-host SQLite gate; never create or change it."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path

AGENT_ID = "support-agent"
PROMPTS = {"V1": "support-v1", "V2": "support-v2"}


class WorkerPaused(RuntimeError):
    """The supervisor has paused this worker."""


class WorkerControlUnavailable(RuntimeError):
    """The explicitly configured supervisor state could not be read safely."""


def control_enabled():
    return "AGENTWATCH_STATE_DB" in os.environ


def approved_prompt(path=None):
    """Return one immutable turn-start snapshot, or None in standalone mode."""
    raw_path = os.getenv("AGENTWATCH_STATE_DB") if path is None else str(path)
    if raw_path is None:
        return None
    if not raw_path.strip():
        raise WorkerControlUnavailable("Configure AGENTWATCH_STATE_DB with the supervisor SQLite path.")
    try:
        # mode=ro distinguishes bad/missing paths from an empty initialized DB.
        uri = Path(raw_path).expanduser().resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as conn:
            row = conn.execute(
                "SELECT prompt, paused FROM worker WHERE agent_id = ?", (AGENT_ID,),
            ).fetchone()
    except (OSError, ValueError, sqlite3.Error):
        raise WorkerControlUnavailable("Supervisor SQLite state is unavailable; no worker turn started.") from None
    if row is None:
        raise WorkerControlUnavailable("Initialize support-agent in the shared supervisor database before starting a turn.")
    prompt, paused = row
    if type(paused) is not int or paused not in (0, 1):
        raise WorkerControlUnavailable("Invalid pause flag in supervisor SQLite state.")
    if paused:
        raise WorkerPaused("The support-agent worker is paused by the supervisor.")
    selected = PROMPTS.get(prompt.upper()) if isinstance(prompt, str) else None
    if selected is None:
        raise WorkerControlUnavailable("Invalid prompt in supervisor SQLite state; expected V1 or V2.")
    return selected
