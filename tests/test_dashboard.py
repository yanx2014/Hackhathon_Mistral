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
            PromptEval(prompt_version="V1", tickets=10, correct=9, avg_cost_usd=None),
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
        wm = backend.get_worker_metrics().value
        fc = backend.get_latest_forecast().value
        self.assertEqual(backend.recommendation_blockers(wm.cost_usd, fc, budget), [])
        return backend.request_recommendation(wm.cost_usd, fc, budget,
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

    def test_context_is_exact_and_missing_recent_cost_is_not_zero(self):
        rec = self._ask()
        self.assertEqual(rec.context["decision_context"], {
            "agent_id": "support-agent",
            "active_prompt_version": "V2",
            "budget_usd_next_10_min": 0.10,
            "recent_actual_cost_usd_per_min": None,
            "quality_accuracy": 1.0,
            "quality_sample_size": 10,
            "quality_minimum": 0.9,
        })
        self.assertEqual(rec.context["min_quality_samples"], 10)

    def test_budget_boundary_uses_p50_only_not_past_spend(self):
        fc = backend.get_latest_forecast().value
        rec = self._ask(budget=fc.total_p50)
        self.assertFalse(rec.context["budget_at_risk"])
        self.assertEqual(rec.action.value, "KEEP")

    def test_missing_spend_blocks_direct_request(self):
        fc = backend.get_latest_forecast().value
        with self.assertRaisesRegex(ValueError, "worker spend is unavailable"):
            backend.request_recommendation(None, fc, 0.10, [])
        self.assertIsNone(backend.get_supervision().value.pending)

    def test_current_scenario_blocks_supervisor(self):
        sample_data.set_scenario("current")
        wm = backend.get_worker_metrics().value
        self.assertIsNone(wm.cost_usd)
        self.assertGreater(wm.unattributed_count, 0)
        blockers = backend.recommendation_blockers(wm.cost_usd, backend.get_latest_forecast().value, 1)
        self.assertTrue(any("unavailable" in b for b in blockers))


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

    @staticmethod
    def _btn(at, prefix):
        return next(b for b in at.button if (b.key or "").startswith(prefix))

    @staticmethod
    def _tiles(at):
        return next(m.value for m in at.markdown if 'class="aw-tiles"' in m.value)

    def test_status_bar_never_shows_zero_for_unknown_budget(self):
        tiles = self._run("current")
        tiles = self._tiles(tiles)
        self.assertIn("unavailable", tiles)
        self.assertNotIn("$0.000", tiles)
        self.assertIn("No decision yet", tiles)

    def test_status_bar_shows_waiting_decision_after_ask(self):
        at = self._run("demo")
        at.button(key="big-ask").click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        self.assertIn("Decision waiting", self._tiles(at))
        self.assertIn("OVER budget", self._tiles(at))

    def test_current_scenario_shows_unavailable(self):
        at = self._run("current")
        metrics = {m.label: m.value for m in at.metric}
        self.assertEqual(metrics["Worker cost"], "unavailable")
        self.assertEqual(metrics["Worker requests"], "0")
        ask = at.button(key="big-ask")
        self.assertTrue(ask.disabled)
        self.assertTrue(any("agent_role=unknown" in c.value for c in at.caption))

    def test_demo_scenario_ask_and_approve(self):
        at = self._run("demo")
        at.sidebar.number_input[0].set_value(0.10).run()
        at.button(key="big-ask").click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        self._btn(at, "big-approve-").click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        self.assertEqual({m.label: m.value for m in at.metric}["Active prompt"], "V1")
        self.assertFalse([b for b in at.button if (b.key or "").startswith("big-approve-")], "no approve after decision")


    def test_demo_scenario_ask_and_reject(self):
        at = self._run("demo")
        at.sidebar.number_input[0].set_value(0.10).run()
        at.button(key="big-ask").click().run()
        self._btn(at, "big-reject-").click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        self.assertEqual({m.label: m.value for m in at.metric}["Active prompt"], "V2")
        self.assertFalse([b for b in at.button if (b.key or "").startswith("big-approve-")])


class MissingForecastTableTest(unittest.TestCase):
    """Live ClickHouse before Part A's first forecast: unavailable, not an error."""
    ERR = ("Received ClickHouse exception, code: 60, server response: Code: 60. DB::Exception: "
           "Unknown table expression identifier 'agentwatch_forecasts' in scope SELECT payload_json")

    def _ch(self):
        return mock.Mock(query=mock.Mock(side_effect=RuntimeError(self.ERR)))

    def test_forecast_and_backtest_are_unavailable(self):
        with mock.patch.object(backend, "clickhouse", return_value=self._ch()), \
             mock.patch.object(backend, "_resolve", side_effect=lambda mod, fn: (
                 None if mod == "dashboard_data" else (lambda *a, **k: None))):
            for getter in (backend.get_latest_forecast, backend.get_backtest):
                r = getter()
                self.assertEqual(r.source, backend.LIVE)
                self.assertIsNone(r.value)
                self.assertIn("no forecasts saved yet", r.note)

    def test_other_errors_still_raise(self):
        ch = mock.Mock(query=mock.Mock(side_effect=RuntimeError("Code: 516. Authentication failed")))
        with mock.patch.object(backend, "clickhouse", return_value=ch), \
             mock.patch.object(backend, "_resolve", return_value=None):
            with self.assertRaises(RuntimeError):
                backend.get_latest_forecast()


class DecisionInputTests(unittest.TestCase):
    def test_explicit_sample_mode_does_not_open_live_connection_or_read_d(self):
        with mock.patch.dict("os.environ", {"AGENTWATCH_FORCE_SAMPLE": "1"}), \
             mock.patch.object(backend, "_resolve") as resolve:
            self.assertFalse(backend.is_live())
            self.assertEqual(backend.get_prompt_evals().source, backend.SAMPLE)
            resolve.assert_not_called()

    def test_recent_cost_excludes_missing_values(self):
        from src.common.contracts import HistoryPoint
        now = datetime.now(timezone.utc)
        h = [HistoryPoint(minute_utc=now + timedelta(minutes=i), cost_usd=v)
             for i, v in enumerate([99, None, 0.002, None, 0.004, None])]
        self.assertAlmostEqual(backend.recent_worker_cost(h), 0.003)
        self.assertIsNone(backend.recent_worker_cost([h[1], h[3]]))

    def test_live_forecast_must_be_fresh_before_supervisor_call(self):
        now = datetime.now(timezone.utc)
        fc = Forecast.model_validate(FIXTURE).model_copy(update={"source": "langfuse"})
        with mock.patch.object(backend, "is_live", return_value=True), \
             mock.patch.object(backend, "_utcnow", return_value=now), \
             mock.patch.object(backend, "ttl_seconds", return_value=120), \
             mock.patch.dict("os.environ", {"AGENTWATCH_QUALITY_MINIMUM": "0.9",
                                           "MISTRAL_API_KEY": "unused-test-placeholder"}):
            self.assertEqual(backend.recommendation_blockers(
                0.01, fc.model_copy(update={"cutoff_utc": now - timedelta(seconds=119)}), 0.10), [])
            for offset in (-121, 1):
                bad = fc.model_copy(update={"cutoff_utc": now + timedelta(seconds=offset)})
                with self.assertRaisesRegex(ValueError, "forecast cutoff"):
                    backend.request_recommendation(0.01, bad, 0.10, [])
            self.assertLess(backend.approval_seconds_left(
                now, now - timedelta(seconds=121), ttl=120), 0)


if __name__ == "__main__":
    unittest.main()
