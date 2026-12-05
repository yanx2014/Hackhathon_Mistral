"""Exercise the actual dashboard page and reopen its conversation from the worker CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def test_customer_chat_and_cli_share_worker_state(tmp_path, monkeypatch):
    for key, value in {
        "AGENTWATCH_CHECKPOINT_DB": str(tmp_path / "sessions.sqlite"),
        "AGENTWATCH_RUN_DIR": str(tmp_path / "events"),
        "AGENTWATCH_CHAT_DB": str(tmp_path / "operator.sqlite"),
        "AGENTWATCH_FORCE_SAMPLE": "1", "AGENTWATCH_SUPPORT_MODE": "mock",
        "AGENTWATCH_LEARN_SEARCH": "0", "CLICKHOUSE_HOST": "",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("AGENTWATCH_STATE_DB", raising=False)
    at = AppTest.from_file(str(ROOT / "src/dashboard/views/assistant.py"), default_timeout=45).run()
    at.radio[0].set_value("Customer support").run()
    assert not at.exception
    sid = at.session_state["support_sid"]
    assert any("OneDrive" in m.value for m in at.markdown)
    at.chat_input[0].set_value("I need access to SharePoint").run()
    assert any("external guest?" in m.value for m in at.markdown)
    at.chat_input[0].set_value("An employee").run()
    assert any("workspace_owner" in m.value for m in at.caption)
    proc = subprocess.run([sys.executable, "-m", "agentwatch_support.runner", "session", "history",
                           "--session-id", sid], cwd=ROOT / "src/worker", env=os.environ.copy(),
                          capture_output=True, check=True, text=True, timeout=45)
    turns = json.loads(proc.stdout)
    assert [turn["turn_id"] for turn in turns] == [1, 2]
    assert turns[1]["final_response"]["citations"] == ["m365_internal_workspace_access"]
    next(b for b in at.button if b.label == "New support conversation").click().run()
    assert at.session_state["support_sid"] != sid and len(at.chat_message) == 1
    assert not at.exception

    # Connected dashboards use the same gate as the CLI, including when the
    # dashboard selected its default DB and no environment override exists.
    from src.dashboard import backend
    from src.supervisor.controls import Controls
    gate = Controls(str(tmp_path / "supervisor.sqlite"))
    gate.init_worker("support-agent")
    with gate.tx() as conn:
        conn.execute("UPDATE worker SET paused=1 WHERE agent_id='support-agent'")
    monkeypatch.setattr(backend, "is_live", lambda: True)
    monkeypatch.setattr(backend, "controls", lambda: gate)
    at.chat_input[0].set_value("My OneDrive is not syncing").run()
    assert any("paused" in notice.value for notice in at.warning)
    assert len(at.chat_message) == 1 and not at.exception
