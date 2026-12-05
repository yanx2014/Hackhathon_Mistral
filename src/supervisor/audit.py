import json, os
from datetime import datetime

def sync_audit(controls):
    '''Retryable outbox: use FINAL when reading the ClickHouse audit table.'''
    from dotenv import load_dotenv
    import clickhouse_connect
    load_dotenv()
    client=clickhouse_connect.get_client(host=os.environ['CLICKHOUSE_HOST'],port=int(os.getenv('CLICKHOUSE_PORT','8443')),username=os.environ['CLICKHOUSE_USER'],password=os.environ['CLICKHOUSE_PASSWORD'],database=os.getenv('CLICKHOUSE_DATABASE','agentwatch'),secure=True)
    try:
        with controls.tx() as c:
            rows=c.execute('SELECT * FROM audit WHERE sent=0').fetchall()
        if not rows: return 0
        events=[json.loads(r['payload']) for r in rows]
        client.insert('supervisor_audit',[[e['event_id'],datetime.fromisoformat(e['timestamp']),e['recommendation_id'],e['agent_id'],e['status'],e['actor'],json.dumps(e)] for e in events],column_names=['event_id','event_time','recommendation_id','agent_id','status','actor','payload'])
        with controls.tx() as c: c.executemany('UPDATE audit SET sent=1 WHERE id=?',[(e['event_id'],) for e in events])
        return len(events)
    finally: client.close()
