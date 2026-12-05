import json, argparse
from pathlib import Path
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from src.supervisor.supervisor import recommend
from src.supervisor.controls import Controls

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--live',action='store_true'); args=p.parse_args()
    root=Path(__file__).parent/'tests/fixtures'
    f=json.loads((root/'mock_forecast.json').read_text()); f['cutoff_timestamp']=datetime.now(timezone.utc).isoformat()
    e=json.loads((root/'mock_evaluations.json').read_text())
    context=json.loads((root/'mock_decision_context.json').read_text())
    print('MOCK forecast, context, evaluations and sample threshold (20); '
          + ('REAL Mistral call' if args.live else 'MOCK Mistral decision'))
    kwargs={} if args.live else {'decider':lambda _: {'action':'ROLLBACK_PROMPT','reason':'Mock evidence'}}
    r=recommend(f,context,e,min_quality_samples=20,**kwargs)
    with TemporaryDirectory() as d:
        c=Controls(str(Path(d)/'demo.db')); c.init_worker(f['agent_id']); rid=c.register(r)
        print(json.dumps(r,indent=2)); print('Before:',c.get_worker(f['agent_id']))
        choice=input('Type APPROVE to apply in sandbox, anything else rejects: ')
        print(c.decide(rid,approved=choice=='APPROVE',actor='local-demo'))
        print('After:',c.get_worker(f['agent_id']))
