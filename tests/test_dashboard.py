"""Part C: contracts, data-block adapters, B integration and dashboard smoke test (offline)."""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common.contracts import (  # noqa: E402
    Backtest, Forecast, PromptEval, budget_check, to_b_evaluations,
)
from src.dashboard import backend, sample_data  # noqa: E402

FIXTURE = json.loads((ROOT / "examples/agentwatch-forecast.fixture.json").read_text())


class FakeResult:
    def __init__(self, rows):
        self.result_rows = rows


class FakeCH:
    """Answers queries by matching a substring of the SQL (first match wins)."""
    def __init__(self, answers):
        self.answers, self.queries = answers, []

    def query(self, sql, parameters=None):
        self.queries.append((sql, parameters))
        for needle, rows in self.answers.items():
            if needle in sql:
                return FakeResult(rows)
        raise AssertionError(f"unexpected query: {sql[:80]}")


def _offline():
    return mock.patch.object(backend, "clickhouse", return_value=None)


class ContractTests(unittest.TestCase):
    def test_part_a_fixture_round_trips_unchanged(self):
        fc = Forecast.model_validate(FIXTURE)
        dumped = fc.model_dump(mode="json")
        self.assertEqual(dumped["quantiles"], FIXTURE["quantiles"])
        self.assertEqual(dumped["input_window"], FIXTURE["input_window"])
        self.assertAlmostEqual(fc.total_p50, sum(FIXTURE["quantiles"]["p50"]))

    def test_part_a_adapter_accepts_our_contract(self):
        from src.forecasting.forecast_adapter import adapt_forecast
        self.assertEqual(adapt_forecast(FIXTURE, contract=Forecast), adapt_forecast(FIXTURE))

    def test_forecast_rejects_wrong_horizon(self):
        bad = json.loads(json.dumps(FIXTURE))
        bad["quantiles"]["p50"] = bad["quantiles"]["p50"][:9]
        with self.assertRaises(Exception):
            Forecast.model_validate(bad)

    def test_budget_check_unavailable_without_spend(self):
        fc = Forecast.model_validate(FIXTURE)
        self.assertIsNone(budget_check(1.0, None).at_risk, "no forecast -> unavailable")
        self.assertFalse(budget_check(1.0, fc, None).at_risk, "spend is context only")
        self.assertTrue(budget_check(0.01, fc).at_risk)
        self.assertEqual(budget_check(0.01, fc).forecast_p50_usd, fc.total_p50)

    def test_b_evaluations_omit_missing_numbers(self):
        out = to_b_evaluations([
            PromptEval(prompt_version="v1", tickets=10, correct=9, avg_cost_usd=None),
            PromptEval(prompt_version="v2", tickets=10, correct=8, avg_cost_usd=0.01)])
        self.assertEqual(out, {"accuracy_v1": 0.9, "accuracy_v2": 0.8, "avg_cost_v2": 0.01})


class DataBlockTests(unittest.TestCase):
    def test_worker_metrics_exclude_unknown_and_keep_partial_cost_unavailable(self):
        #             req unattr ck  cost  ik itok  ok otok p50    p95
        ch = FakeCH({"quantileIf": [(2, 5, 1, 0.003, 2, 1500, 2, 300, 1200.0, 1900.0)]})
        with mock.patch.object(backend, "clickhouse", return_value=ch):
            r = backend.get_worker_metrics()
        wm = r.value
        self.assertEqual(r.source, backend.LIVE)
        self.assertEqual((wm.request_count, wm.unattributed_count), (2, 5))
        self.assertIsNone(wm.cost_usd, "one of two worker calls unpriced -> unavailable")
        self.assertEqual((wm.input_tokens, wm.output_tokens), (1500, 300))

    def test_worker_metrics_only_unknown_role(self):
        ch = FakeCH({"quantileIf": [(0, 7, 0, 0.0, 0, 0, 0, 0, float("nan"), float("nan"))]})
        with mock.patch.object(backend, "clickhouse", return_value=ch):
            wm = backend.get_worker_metrics().value
        self.assertEqual(wm.request_count, 0)
        self.assertEqual(wm.unattributed_count, 7)
        for v in (wm.cost_usd, wm.input_tokens, wm.output_tokens, wm.latency_p50_ms):
            self.assertIsNone(v)

    def test_history_gap_fills_and_marks_unavailable(self):
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        t = [now - timedelta(minutes=k) for k in (4, 3, 2)]
        ch = FakeCH({"topKIf": [
            # minute req unattr unpriced cost  ik itok ok otok lat   versions
            (t[0], 2, 0, 0, 0.004, 2, 1500, 2, 300, 1300.0, ["v1"]),   # all priced
            (t[1], 0, 3, 0, 0.0, 0, 0, 0, 0, float("nan"), []),         # only unknown role
            (t[2], 2, 0, 1, 0.002, 2, 1500, 2, 300, 1300.0, ["v2"]),   # one unpriced
        ]})
        with mock.patch.object(backend, "clickhouse", return_value=ch):
            h = {p.minute_utc: p for p in backend.get_cost_history(minutes=5).value}
        self.assertEqual(len(h), 5)
        self.assertAlmostEqual(h[t[0]].cost_usd, 0.004)
        self.assertIsNone(h[t[1]].cost_usd)
        self.assertEqual(h[t[1]].unattributed, 3)
        self.assertIsNone(h[t[2]].cost_usd)
        self.assertIsNone(h[now - timedelta(minutes=1)].cost_usd, "no data is unavailable, not 0")

    def test_live_forecast_excludes_fixtures_and_reports_absence(self):
        ch = FakeCH({"agentwatch_forecasts": []})
        with mock.patch.object(backend, "clickhouse", return_value=ch):
            r = backend.get_latest_forecast()
        self.assertIsNone(r.value)
        self.assertIn("source = 'langfuse'", ch.queries[0][0])

    def test_backtest_adapter_with_part_a_code(self):
        cutoff = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
        rows = [(cutoff - timedelta(minutes=60) + timedelta(minutes=i), 1, 0, 0.004)
                for i in range(70)]
        ch = FakeCH({"agentwatch_forecasts": [(json.dumps(FIXTURE),)], "worker_cost": rows})
        with mock.patch.object(backend, "clickhouse", return_value=ch):
            r = backend.get_backtest()
        bt: Backtest = r.value
        self.assertEqual(r.source, backend.LIVE)
        self.assertEqual((bt.n_observed, len(bt.actual), len(bt.history)), (10, 10, 60))
        self.assertEqual(bt.predicted, FIXTURE["quantiles"]["p50"])


class SupervisionTests(unittest.TestCase):
    """Runs Part B's real recommend()/Controls on the SAMPLE state DB."""

    def setUp(self):
        self.p = _offline()
        self.p.start()
        sample_data.set_scenario("demo")
        backend.reset_sample_state()

    def tearDown(self):
        backend.reset_sample_state()
        sample_data.set_scenario("current")
        self.p.stop()

    def _ask(self, budget=0.10):
        fc = backend.get_latest_forecast().value
        self.assertGreater(fc.total_p50, budget, "sample forecast should be over this budget")
        self.assertEqual(backend.recommendation_blockers(fc, budget), [])
        return backend.request_recommendation(fc, budget, backend.get_cost_history().value,
                                              backend.get_prompt_evals().value)

    def test_ask_approve_once(self):
        rec = self._ask()
        self.assertEqual((rec.action.value, rec.status), ("ROLLBACK_PROMPT", "PENDING"))
        self.assertEqual(backend.get_supervision().value.pending.recommendation_id,
                         rec.recommendation_id)
        self.assertEqual(backend.decide(rec.recommendation_id, True, "tester"), "EXECUTED")
        self.assertEqual(backend.decide(rec.recommendation_id, True, "tester"), "EXECUTED")
        sup = backend.get_supervision().value
        self.assertEqual(sup.active_prompt, "V1")
        self.assertIsNone(sup.pending)
        self.assertEqual([d.execution_result for d in sup.decisions], ["EXECUTED"])
        self.assertEqual(backend.controls().get_worker("support-agent")["revision"], 1)

    def test_reject_changes_nothing(self):
        rec = self._ask()
        self.assertEqual(backend.decide(rec.recommendation_id, False, "tester"), "REJECTED")
        self.assertEqual(backend.get_supervision().value.active_prompt, "V2")

    def test_current_scenario_blocks_supervisor(self):
        sample_data.set_scenario("current")
        wm = backend.get_worker_metrics().value
        self.assertIsNone(wm.cost_usd)
        self.assertGreater(wm.unattributed_count, 0)
        blockers = backend.recommendation_blockers(backend.get_latest_forecast().value, 1)
        self.assertIn("no forecast available", blockers)


class AppSmokeTest(unittest.TestCase):
    def setUp(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("streamlit not installed")
        self.AppTest = AppTest
        self.p = _offline()
        self.p.start()

    def tearDown(self):
        backend.reset_sample_state()
        sample_data.set_scenario("current")
        self.p.stop()

    def _run(self, scenario):
        sample_data.set_scenario(scenario)
        backend.reset_sample_state()
        at = self.AppTest.from_file(str(ROOT / "src/dashboard/app.py"), default_timeout=60).run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        return at

    def test_current_scenario_shows_unavailable(self):
        at = self._run("current")
        metrics = {m.label: m.value for m in at.metric}
        self.assertEqual(metrics["Worker cost"], "unavailable")
        self.assertEqual(metrics["Worker requests"], "0")
        ask = next(b for b in at.button if b.label.startswith("🧠"))
        self.assertTrue(ask.disabled)
        self.assertTrue(any("agent_role=unknown" in i.value for i in at.info))

    def test_demo_scenario_ask_and_approve(self):
        at = self._run("demo")
        at.sidebar.number_input[0].set_value(0.10).run()
        next(b for b in at.button if b.label.startswith("🧠")).click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        next(b for b in at.button if b.label.startswith("✅")).click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        self.assertEqual({m.label: m.value for m in at.metric}["Active prompt"], "V1")
        self.assertFalse([b for b in at.button if b.label.startswith("✅")], "no approve after decision")


if __name__ == "__main__":
    unittest.main()
