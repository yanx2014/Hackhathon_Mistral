import pytest
from src.supervisor.controls import Controls
from tests.test_supervisor import make

@pytest.fixture
def controls(tmp_path):
    c=Controls(str(tmp_path/'state.db')); c.init_worker('support-agent'); return c

def test_approval(controls):
    r=make(); rid=controls.register(r)
    assert controls.get_worker('support-agent')['prompt']=='v2'
    assert controls.decide(rid,approved=True,actor='tester')=='EXECUTED'
    assert controls.get_worker('support-agent')['prompt']=='v1'
    assert controls.decide(rid,approved=True,actor='tester')=='EXECUTED'
    assert controls.get_worker('support-agent')['revision']==1

def test_rejection(controls):
    rid=controls.register(make()); assert controls.decide(rid,approved=False,actor='tester')=='REJECTED'
    assert controls.decide(rid,approved=True,actor='tester')=='REJECTED'
    assert controls.get_worker('support-agent')['prompt']=='v2'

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
