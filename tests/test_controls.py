import pytest
from src.supervisor.controls import Controls
from tests.test_supervisor import make

@pytest.fixture
def controls(tmp_path):
    c=Controls(str(tmp_path/'state.db')); c.init_worker('support-agent'); return c

def test_approval(controls):
    r=make(); rid=controls.register(r)
    assert controls.get_worker('support-agent')['prompt']=='V2'
    assert controls.decide(rid,approved=True,actor='tester')=='EXECUTED'
    assert controls.get_worker('support-agent')['prompt']=='V1'
    assert controls.decide(rid,approved=True,actor='tester')=='EXECUTED'
    assert controls.get_worker('support-agent')['revision']==1

def test_rejection(controls):
    rid=controls.register(make()); assert controls.decide(rid,approved=False,actor='tester')=='REJECTED'
    assert controls.decide(rid,approved=True,actor='tester')=='REJECTED'
    assert controls.get_worker('support-agent')['prompt']=='V2'

def test_unknown(controls):
    with pytest.raises(ValueError): controls.decide('unknown',approved=True,actor='tester')

def test_stale(controls):
    a=controls.register(make()); b=controls.register(make()); controls.decide(a,approved=True,actor='tester')
    with pytest.raises(ValueError): controls.decide(b,approved=True,actor='tester')

def test_expired(controls):
    rid=controls.register(make()); controls.ttl=-1
    with pytest.raises(ValueError): controls.decide(rid,approved=True,actor='tester')

def test_pause(controls):
    rid=controls.register(make('PAUSE')); controls.decide(rid,approved=True,actor='tester'); assert controls.get_worker('support-agent')['paused']==1


def test_rejection_and_duplicate_approval_are_audited_once(controls):
    rid = controls.register(make())
    assert controls.decide(rid, approved=False, actor="tester") == "REJECTED"
    assert controls.decide(rid, approved=True, actor="tester") == "REJECTED"
    with controls.tx() as c:
        assert c.execute("SELECT COUNT(*) FROM audit").fetchone()[0] == 2


def test_register_revalidates_budget(controls):
    r = make()
    r["context"]["decision_context"]["budget_usd_next_10_min"] = 1
    with pytest.raises(ValueError, match="Unsafe rollback"):
        controls.register(r)


def test_existing_lowercase_worker_state_remains_compatible(controls):
    with controls.tx() as c:
        c.execute("UPDATE worker SET prompt='v2'")
    assert controls.get_worker("support-agent")["prompt"] == "V2"
    rid = controls.register(make())
    assert controls.decide(rid, approved=True, actor="tester") == "EXECUTED"
    assert controls.get_worker("support-agent")["prompt"] == "V1"


def test_clickhouse_outbox_retries_unsent_events(controls, monkeypatch):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock
    from src.supervisor.audit import sync_audit

    rid = controls.register(make())
    controls.decide(rid, approved=True, actor="tester")
    client = Mock()
    client.insert.side_effect = [RuntimeError("test failure"), None]
    monkeypatch.setitem(sys.modules, "dotenv", SimpleNamespace(load_dotenv=Mock()))
    monkeypatch.setitem(sys.modules, "clickhouse_connect", SimpleNamespace(get_client=lambda **_: client))
    for key in ("CLICKHOUSE_HOST", "CLICKHOUSE_USER", "CLICKHOUSE_PASSWORD"):
        monkeypatch.setenv(key, "test")
    monkeypatch.setenv("CLICKHOUSE_PORT", "443")

    with pytest.raises(RuntimeError, match="test failure"):
        sync_audit(controls)
    assert sync_audit(controls) == 3
    assert sync_audit(controls) == 0
    failed, retried = client.insert.call_args_list
    assert failed == retried
    assert {row[4] for row in retried.args[1]} == {"PENDING", "APPROVED", "EXECUTED"}


@pytest.mark.parametrize("factor, action", [(1, "KEEP"), (0.5, "PAUSE")])
def test_part_a_forecast_into_b_controls(controls, factor, action):
    import json
    from datetime import datetime, timezone
    from pathlib import Path

    from src.forecasting.forecast_adapter import to_part_b_forecast

    path = Path(__file__).resolve().parents[1] / "examples/agentwatch-forecast.fixture.json"
    payload = json.loads(path.read_text())
    forecast = to_part_b_forecast(payload)
    # Refresh the synthetic forecast for the approval TTL while keeping A's UTC format.
    forecast["cutoff_timestamp"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    recommendation = make(action, forecast=forecast, context={
        "budget_usd_next_10_min": forecast["predicted_total"] * factor,
    }, evaluations=None)
    assert recommendation["context"]["forecast"] == forecast
    assert recommendation["context"]["budget_at_risk"] is (factor < 1)
    rid = controls.register(recommendation)
    assert controls.decide(rid, approved=False, actor="tester") == "REJECTED"
    assert controls.get_worker("support-agent")["revision"] == 0
