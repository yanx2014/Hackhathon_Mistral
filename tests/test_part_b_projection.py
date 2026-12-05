import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from io import StringIO

from src.forecasting.forecast_adapter import load_part_b_forecast, main, to_part_b_forecast


class PartBProjectionTests(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).resolve().parents[1] / "examples/agentwatch-forecast.fixture.json"
        self.payload = json.loads(fixture.read_text())
        self.db = Mock()

    def set_rows(self, source, payload=None):
        p = self.payload if payload is None else payload
        self.db.query.return_value.result_rows = [
            (source, p["model_name"], p["model_revision"], json.dumps(p))
        ]

    def test_exact_wire_and_no_changes_to_original(self):
        original = json.loads(json.dumps(self.payload))
        values = original["quantiles"]["p50"]
        result = to_part_b_forecast(self.payload)
        self.assertEqual(result, {
            "forecast_id": original["forecast_id"],
            "agent_id": "support-agent",
            "metric": "cost",
            "unit": "USD/min",
            "cutoff_timestamp": original["cutoff_utc"],
            "interval_seconds": 60,
            "horizon": 10,
            "predicted_values": values,
            "predicted_total": sum(values),
        })
        result["predicted_values"][0] = 123
        self.assertEqual(self.payload, original)

    def test_guard_rejects_persisted_fixture_and_missing_or_ambiguous_row(self):
        self.set_rows("fixture")
        rows = self.db.query.return_value.result_rows
        for rejected in (rows, [], rows * 2):
            self.db.query.return_value.result_rows = rejected
            with self.assertRaises(ValueError):
                load_part_b_forecast(self.db, self.payload["forecast_id"])

    def test_guard_checks_row_metadata_and_uses_bound_id(self):
        test_payload = {**self.payload, "source": "langfuse"}
        self.set_rows("langfuse", test_payload)
        result = load_part_b_forecast(self.db, test_payload["forecast_id"])
        self.assertEqual(result, to_part_b_forecast(test_payload))
        self.assertEqual(self.db.query.call_args.kwargs["parameters"],
                         {"id": test_payload["forecast_id"]})
        self.db.insert.assert_not_called()
        self.db.command.assert_not_called()
        for changed in (
            {**test_payload, "forecast_id": "other-id"},
            {**test_payload, "model_revision": "not-pinned"},
        ):
            self.set_rows("langfuse", changed)
            with self.assertRaises(ValueError):
                load_part_b_forecast(self.db, test_payload["forecast_id"])

    def test_cli_exports_read_back_row(self):
        test_payload = {**self.payload, "source": "langfuse"}
        self.set_rows("langfuse", test_payload)
        with patch("src.forecasting.agentwatch_connections.open_clickhouse", return_value=self.db) as connect, \
             patch("sys.argv", ["forecast_adapter", "--for-b", test_payload["forecast_id"]]), \
             patch("sys.stdout", new_callable=StringIO) as stdout, \
             patch("src.forecasting.forecast_adapter.logging.disable"):
            main()
        connect.assert_called_once_with()
        self.assertEqual(json.loads(stdout.getvalue()), to_part_b_forecast(test_payload))
