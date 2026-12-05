import json
from pathlib import Path
from datetime import datetime, timezone
import pytest
from src.supervisor.supervisor import recommend

def fixture():
    p=Path(__file__).parent/'fixtures'
    f=json.loads((p/'mock_forecast.json').read_text()); f['cutoff_timestamp']=datetime.now(timezone.utc).isoformat()
    return f,json.loads((p/'mock_evaluations.json').read_text())

def make(action='ROLLBACK_PROMPT',budget=1):
    f,e=fixture()
    return recommend(f,.65,budget,'v2',e,decider=lambda _: {'action':action,'reason':'test evidence'})

def test_recommend():
    r=make(); assert r['projected_cost_usd']==1.37 and r['status']=='PENDING'

def test_unknown():
    with pytest.raises(ValueError): make('DELETE')

def test_no_risk():
    with pytest.raises(ValueError): make(budget=5)

def test_bad_quality():
    f,e=fixture(); e['accuracy_v1']=.5
    with pytest.raises(ValueError): recommend(f,.65,1,'v2',e,decider=lambda _: {'action':'ROLLBACK_PROMPT','reason':'bad'})

def test_bad_total():
    f,e=fixture(); f['predicted_total']=0
    with pytest.raises(ValueError): recommend(f,.65,1,'v2',e,decider=lambda _: {})
