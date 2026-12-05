import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from src.forecasting.ingest import sync_observations, get_minute_series

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

def observation(id, role=None, cost=0.1, kind="GENERATION"):
    return {"id": id, "traceId": "trace-1", "startTime": NOW.isoformat(),
            "endTime": (NOW + timedelta(seconds=1)).isoformat(), "type": kind,
            "metadata": {"agent_role": role}, "totalCost": cost,
            "usageDetails": {"input": 17, "output": 9}}

class ClickHouse:
    def __init__(self):
        self.rows = {}
        self.minutes = []
    def command(self, sql):
        self.ddl = sql
    def query(self, sql, parameters):
        self.parameters = parameters
        if "ids" in parameters:
            data = [(k, v[1:-1]) for k, v in self.rows.items() if k in parameters["ids"]]
        else:
            data = self.minutes
        return SimpleNamespace(result_rows=data)
    def insert(self, table, changed, column_names):
        self.rows.update({row[0]: row for row in changed})

class Observations:
    def __init__(self):
        self.calls = []
    def get_many(self, **kw):
        self.calls.append(kw)
        wrapper = observation("wrapper", "worker", 1.0)
        wrapper["metadata"]["billable"] = False
        data = [observation("a", "worker"), observation("b", "supervisor")] if "cursor" not in kw else [wrapper,
            observation("a", "worker"), observation("c", cost=None),
            observation("d", "worker", kind="SPAN"),
        ]
        return SimpleNamespace(data=data,
            meta=SimpleNamespace(cursor=None if "cursor" in kw else "second"))

class Tests(unittest.TestCase):
    def test_pagination_dedup_roles_no_aggregate_wrappers(self):
        db = ClickHouse()
        observations = Observations()
        source = SimpleNamespace(api=SimpleNamespace(observations=observations))
        kw = dict(from_utc=NOW, to_utc=NOW + timedelta(minutes=1))
        self.assertEqual(sync_observations(source, db, **kw)["inserted"], 5)
        self.assertEqual(sync_observations(source, db, **kw)["unchanged"], 5)
        self.assertEqual(db.rows["a"][3], "worker")
        self.assertEqual(db.rows["b"][3], "supervisor")
        self.assertIsNone(db.rows["c"][8])
        self.assertEqual(db.rows["c"][3], "unknown")
        self.assertEqual(db.rows["d"][12], 0)
        self.assertEqual(db.rows["wrapper"][12], 0)
        self.assertEqual(observations.calls[1]["cursor"], "second")
        self.assertNotIn("io", observations.calls[0]["fields"].split(","))

    def test_grid_null_vs_certified_zero(self):
        db = ClickHouse()
        db.minutes = [(NOW, 1, 0, 0.1), (NOW + timedelta(minutes=1), 1, 1, 0.2)]
        cutoff = NOW + timedelta(minutes=3, seconds=17)
        series = get_minute_series(db, cutoff_utc=cutoff, lookback_minutes=3)
        self.assertEqual([x[1] for x in series], [0.1, None, None])
        series = get_minute_series(db, cutoff_utc=cutoff, lookback_minutes=3,
                                   complete_through_utc=cutoff)
        self.assertEqual([x[1] for x in series], [0.1, None, 0.0])
        self.assertEqual(db.parameters["knowledge_64"], cutoff)
        self.assertEqual(db.parameters["cutoff_64"], cutoff.replace(second=0))

if __name__ == "__main__":
    unittest.main()
