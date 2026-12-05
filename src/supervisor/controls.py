import json, sqlite3
from datetime import datetime, timezone
from contextlib import contextmanager
from uuid import uuid4
from .supervisor import validate_decision, build_context, identifier, PROMPT_VERSIONS, parse_timestamp

class Controls:
    '''Single-host MVP. The worker must read this same SQLite state before each run.'''
    def __init__(self,path='agentwatch.db',ttl_seconds=120):
        self.path=path; self.ttl=ttl_seconds
        with self.tx() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS worker(agent_id TEXT PRIMARY KEY,prompt TEXT NOT NULL,paused INTEGER NOT NULL DEFAULT 0,revision INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS recommendations(id TEXT PRIMARY KEY,payload TEXT NOT NULL,status TEXT NOT NULL,revision INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,payload TEXT NOT NULL,sent INTEGER NOT NULL DEFAULT 0);''')
    @contextmanager
    def tx(self):
        c=sqlite3.connect(self.path,timeout=10,isolation_level=None)
        c.row_factory=sqlite3.Row
        try:
            c.execute('BEGIN IMMEDIATE'); yield c; c.commit()
        except BaseException: c.rollback(); raise
        finally: c.close()
    def init_worker(self,agent_id,prompt="V2"):
        identifier(agent_id)
        if identifier(prompt) not in PROMPT_VERSIONS:
            raise ValueError("Unknown prompt")
        with self.tx() as c: c.execute('INSERT OR IGNORE INTO worker(agent_id,prompt) VALUES (?,?)',(agent_id,prompt))
    def get_worker(self,agent_id):
        with self.tx() as c:
            row=c.execute('SELECT * FROM worker WHERE agent_id=?',(agent_id,)).fetchone()
            if row is None: raise ValueError('Unknown worker')
            return {**dict(row), "prompt": row["prompt"].upper()}
    def _audit(self,c,r,status,actor):
        event={'event_id':str(uuid4()),'timestamp':datetime.now(timezone.utc).isoformat(),'recommendation_id':r['recommendation_id'],'agent_id':r['agent_id'],'status':status,'actor':actor,'recommendation':r}
        c.execute('INSERT INTO audit(id,payload) VALUES (?,?)',(event['event_id'],json.dumps(event)))
    def _fresh(self,r):
        now=datetime.now(timezone.utc)
        for key in ('created_at','cutoff_timestamp'):
            age=(now-parse_timestamp(r[key])).total_seconds()
            if not 0<=age<=self.ttl: raise ValueError('Expired or future recommendation/forecast')
    def register(self,r):
        # Trusted server-side call only; never register a browser-supplied payload.
        identifier(r["recommendation_id"])
        ctx = r["context"]
        rebuilt = build_context(
            ctx["forecast"], ctx["decision_context"], ctx["evaluations"],
            telemetry=ctx["telemetry"], min_quality_samples=ctx["min_quality_samples"],
        )
        decision = {key: r[key] for key in ("action", "reason")}
        validate_decision(decision, rebuilt)
        forecast = rebuilt["forecast"]
        expected = {
            "agent_id": forecast["agent_id"],
            "forecast_id": forecast["forecast_id"],
            "cutoff_timestamp": forecast["cutoff_timestamp"],
            "current_prompt": rebuilt["decision_context"]["active_prompt_version"],
            "target_prompt": "V1" if decision["action"] == "ROLLBACK_PROMPT" else None,
            "status": "PENDING",
            "predicted_total": forecast["predicted_total"],
            "budget_usd_next_10_min": rebuilt["decision_context"]["budget_usd_next_10_min"],
        }
        if ctx != rebuilt or any(r[key] != value for key, value in expected.items()):
            raise ValueError("Inconsistent recommendation")
        self._fresh(r)
        with self.tx() as c:
            w=c.execute('SELECT * FROM worker WHERE agent_id=?',(r['agent_id'],)).fetchone()
            if not w or w['prompt'].upper()!=r['current_prompt'] or w['paused']: raise ValueError('Worker state mismatch')
            c.execute('INSERT INTO recommendations VALUES (?,?,?,?)',(r['recommendation_id'],json.dumps(r),'PENDING',w['revision']))
            self._audit(c,r,'PENDING','supervisor')
        return r['recommendation_id']
    def decide(self,recommendation_id,*,approved,actor):
        # Dashboard must authenticate/authorize actor and call only on explicit click.
        if type(approved) is not bool or not isinstance(actor,str) or not actor.strip(): raise ValueError('Explicit decision and actor required')
        with self.tx() as c:
            row=c.execute('SELECT * FROM recommendations WHERE id=?',(recommendation_id,)).fetchone()
            if not row: raise ValueError('Unknown recommendation')
            if row['status']!='PENDING': return row['status']
            r=json.loads(row['payload'])
            status='REJECTED'
            if approved:
                if "decision_context" not in r["context"]:
                    raise ValueError("Recommendation uses an obsolete decision contract")
                self._fresh(r)
                w=c.execute('SELECT * FROM worker WHERE agent_id=?',(r['agent_id'],)).fetchone()
                if not w or w['revision']!=row['revision'] or w['prompt'].upper()!=r['current_prompt'] or w['paused']: raise ValueError('Stale worker state')
                self._audit(c,r,'APPROVED',actor)
                if r['action']=='ROLLBACK_PROMPT': c.execute('UPDATE worker SET prompt=?,revision=revision+1 WHERE agent_id=?',(r['target_prompt'],r['agent_id']))
                elif r['action']=='PAUSE': c.execute('UPDATE worker SET paused=1,revision=revision+1 WHERE agent_id=?',(r['agent_id'],))
                status='EXECUTED'
            c.execute('UPDATE recommendations SET status=? WHERE id=?',(status,recommendation_id))
            self._audit(c,r,status,actor)
            return status
