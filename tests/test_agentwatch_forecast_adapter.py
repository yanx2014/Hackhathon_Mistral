import copy
import unittest
from datetime import datetime, timedelta, timezone

from src.forecasting.forecast_adapter import adapt_forecast


def sample():
    cutoff = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
    return {
        "forecast_id": "part-a",
        "cutoff_utc": cutoff.isoformat(),
        "metric": "worker_cost_usd_per_minute",
        "unit": "USD/min",
        "future_timestamps_utc": [(cutoff + timedelta(minutes=i)).isoformat() for i in range(10)],
        "quantiles": {"p10": [0] * 10, "p50": [0.02] * 10, "p90": [0.03] * 10},
        "model_name": "mistralai/Timestral-5M",
        "model_revision": "a-revision",
        "created_at_utc": cutoff.isoformat(),
        "input_window": {"missing_minutes": 2},
        "source": "fixture",
    }


class AdapterTest(unittest.TestCase):
    def test_wire_and_fixture_provenance(self):
        raw = sample()
        payload = adapt_forecast({**raw, "extra_metadata": "not a wire field"})
        self.assertEqual(payload, raw)
        self.assertEqual(payload["source"], "fixture")
        self.assertIsNot(payload["quantiles"], raw["quantiles"])

    def test_quantile_and_grid_corruption(self):
        for target in ("wrong_grid", "short_quantile", "nan", "crossing", "meta_inf"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                raw = sample()
                if target == "wrong_grid":
                    raw["future_timestamps_utc"].reverse()
                elif target == "short_quantile":
                    raw["quantiles"]["p10"].pop()
                elif target == "nan":
                    raw["quantiles"]["p50"][1] = float("nan")
                elif target == "crossing":
                    raw["quantiles"]["p10"][0] = 100
                else:
                    raw["input_window"]["bad"] = float("inf")
                adapt_forecast(raw)

    def test_opt_in_contract_normalizes_utc_but_cannot_relabel_source(self):
        class Valid:
            def __init__(self, value):
                self.value = copy.deepcopy(value)
                self.value["cutoff_utc"] = self.value["cutoff_utc"].replace("+00:00", "Z")

            @classmethod
            def model_validate(cls, value):
                return cls(value)

            def model_dump(self, *, mode):
                assert mode == "json"
                return self.value

        class Relabel(Valid):
            def model_dump(self, *, mode):
                return {**super().model_dump(mode=mode), "source": "langfuse"}

        self.assertEqual(adapt_forecast(sample(), contract=Valid), sample())
        with self.assertRaisesRegex(ValueError, "changed the wire content"):
            adapt_forecast(sample(), contract=Relabel)
