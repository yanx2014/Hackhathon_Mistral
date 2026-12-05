"""Part C: contracts, backend adapters and dashboard smoke test (offline)."""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common.contracts import Backtest, Forecast  # noqa: E402
from src.dashboard import backend, sample_data  # noqa: E402

FIXTURE = json.loads((ROOT / "tests/fixtures/partA_forecast.fixture.json").read_text())


class FakeResult:
    def __init__(self, rows):
        self.result_rows = rows


class FakeCH:
    """Answers queries by matching a substring of the SQL."""
    def __init__(self, answers):
        self.answers, self.queries = answers, []

    def query(self, sql, parameters=None):
        self.queries.append((sql, parameters))
        for needle, rows in self.answers.items():
            if needle in sql:
                return FakeResult(rows)
        raise AssertionError(f"unexpected query: {sql[:80]}")


class ContractTests(unittest.TestCase):
    def test_part_a_fixture_round_trips_unchanged(self):
        fc = Forecast.model_validate(FIXTURE)
        self.assertEqual(fc.source, "fixture")
        self.assertEqual(len(fc.p50), 10)
        dumped = fc.model_dump(mode="json")
        self.assertEqual(dumped["quantiles"], FIXTURE["quantiles"])
        self.assertEqual(dumped["input_window"], FIXTURE["input_window"])
        self.assertAlmostEqual(fc.total_p50, sum(FIXTURE["quantiles"]["p50"]))

    def test_forecast_rejects_wrong_horizon(self):
        bad = json.loads(json.dumps(FIXTURE))
        bad["quantiles"]["p50"] = bad["quantiles"]["p50"][:9]
        with self.assertRaises(Exception):
            Forecast.model_validate(bad)


class BackendTests(unittest.TestCase):
    def tearDown(self):
        backend._CH = None
        backend._CH_REASON = ""
        sample_data.reset()

    def test_sample_fallback_when_not_configured(self):
        with mock.patch.object(backend, "clickhouse", return_value=None):
            r = backend.get_minute_summaries()
        self.assertEqual(r.source, backend.SAMPLE)
        self.assertTrue(any(m.cost_usd is None for m in r.value), "sample shows unknown minutes")

    def test_minute_summaries_keep_unknown_cost_as_none(self):
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        t1, t2 = now - timedelta(minutes=3), now - timedelta(minutes=2)
        ch = FakeCH({"argMax": [
            (t1, 2, 0, 0.004, 1800, 1400.0, ["v1"]),
            (t2, 2, 1, 0.002, 1700, 1300.0, ["v2"]),   # one unpriced call -> unknown
        ]})
        with mock.patch.object(backend, "clickhouse", return_value=ch):
            r = backend.get_minute_summaries(lookback_minutes=5)
        self.assertEqual(r.source, backend.LIVE)
        by = {m.minute: m for m in r.value}
        self.assertEqual(len(r.value), 5)
        self.assertAlmostEqual(by[t1].cost_usd, 0.004)
        self.assertIsNone(by[t2].cost_usd)
        self.assertIsNone(by[now - timedelta(minutes=1)].cost_usd, "empty minute is unknown, not 0")

    def test_backtest_adapter_combines_part_a_metrics_and_series(self):
        cutoff = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
        ch = FakeCH({"agentwatch_forecasts": [(json.dumps(FIXTURE),)]})
        metrics = {
            "forecast_id": FIXTURE["forecast_id"], "source": "fixture", "protocol": "fixture",
            "as_of_utc": "2026-12-05T10:30:00Z", "n_observed": 9, "n_targets": 10,
            "mae_usd_per_min": 0.0004, "baseline_mae_usd_per_min": 0.0009,
            "actual_total_usd_observed_minutes": 0.04, "predicted_total_usd_observed_minutes": 0.039,
            "baseline_total_usd_observed_minutes": 0.047, "p10_p90_coverage": 0.8,
        }
        calls = []

        def fake_series(_ch, *, cutoff_utc, lookback_minutes, as_of_utc=None, **_):
            calls.append((cutoff_utc, lookback_minutes))
            start = cutoff_utc - timedelta(minutes=lookback_minutes)
            return [(start + timedelta(minutes=i), None if i == 3 else 0.004)
                    for i in range(lookback_minutes)]

        fns = {("forecast", "backtest"): lambda *a, **k: metrics,
               ("ingest", "get_minute_series"): fake_series}
        with mock.patch.object(backend, "clickhouse", return_value=ch), \
             mock.patch.object(backend, "_resolve", side_effect=lambda m, f: fns.get((m, f))):
            r = backend.get_backtest()
        self.assertEqual(r.source, backend.LIVE)
        bt: Backtest = r.value
        self.assertEqual(bt.cutoff_utc, cutoff)
        self.assertEqual(len(bt.actual), 10)
        self.assertIsNone(bt.actual[3])
        self.assertEqual(bt.predicted, FIXTURE["quantiles"]["p50"])
        self.assertTrue(bt.model_beats_baseline)
        self.assertIn((cutoff + timedelta(minutes=10), 10), calls)   # holdout window
        self.assertIn((cutoff, 60), calls)                            # input window, as of cutoff

    def test_backtest_not_ready_is_info_not_error(self):
        class ForecastNotReady(ValueError):
            pass

        def raise_not_ready(*a, **k):
            raise ForecastNotReady("holdout_not_mature")

        ch = FakeCH({"agentwatch_forecasts": [(json.dumps(FIXTURE),)]})
        fns = {("forecast", "backtest"): raise_not_ready,
               ("ingest", "get_minute_series"): lambda *a, **k: []}
        with mock.patch.object(backend, "clickhouse", return_value=ch), \
             mock.patch.object(backend, "_resolve", side_effect=lambda m, f: fns.get((m, f))):
            r = backend.get_backtest()
        self.assertIsNone(r.value)
        self.assertIn("not ready", r.note)

    def test_decide_is_idempotent(self):
        rec = sample_data.recommendation()
        first = backend.decide(rec, True).value
        second = backend.decide(rec, True).value
        self.assertTrue(first.execution_result.startswith("applied"))
        self.assertIn("no change", second.execution_result)
        self.assertEqual(len(sample_data.action_history()), 1)
        self.assertEqual(sample_data.active_prompt_version(), "v1")

    def test_reject_changes_nothing(self):
        backend.decide(sample_data.recommendation(), False)
        self.assertEqual(sample_data.active_prompt_version(), "v2")


class AppSmokeTest(unittest.TestCase):
    def setUp(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("streamlit not installed")
        sample_data.reset()
        self.at = AppTest.from_file(str(ROOT / "src/dashboard/app.py"), default_timeout=60)

    def tearDown(self):
        sample_data.reset()

    def test_renders_and_approve_applies_once(self):
        with mock.patch.dict("os.environ", {}, clear=False), \
             mock.patch.object(backend, "clickhouse", return_value=None):
            at = self.at.run()
            self.assertFalse(at.exception, [e.value for e in at.exception])
            active = lambda: [m.value for m in at.metric if m.label == "Active prompt"]  # noqa: E731
            self.assertEqual(active(), ["v2"])
            approve = next(b for b in at.button if b.label.startswith("✅"))
            approve.click().run()
            self.assertFalse(at.exception, [e.value for e in at.exception])
            self.assertEqual(active(), ["v1"])
            self.assertTrue(all(b.disabled for b in at.button if b.label.startswith("✅")))
            self.assertEqual(len(sample_data.action_history()), 1)


if __name__ == "__main__":
    unittest.main()
