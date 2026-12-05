import json
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import forecast

CUTOFF = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)


class FakeCH:
    def __init__(self):
        self.commands = []
        self.rows = []

    def command(self, sql):
        self.commands.append(sql)

    def insert(self, table, rows, *, column_names):
        self.rows.extend(rows)


def minutes(values, end):
    return [(end - (len(values)-i)*MIN, v) for i, v in enumerate(values)]


def fake_predict(values, n):
    return dict(p10=[0.0]*n, p50=[1.0]*n, p90=[2.0]*n)


class Tests(unittest.TestCase):
    def setUp(self):
        self.ch = FakeCH()

    def patch_ingest(self, fn):
        return patch.dict(sys.modules, {"ingest": types.SimpleNamespace(get_minute_series=fn)})

    def test_grid_mask_persist_baseline_and_score(self):
        seen = []

        def ingest(ch, *, cutoff_utc, lookback_minutes, **other):
            if cutoff_utc == CUTOFF:
                self.assertEqual(other["as_of_utc"], CUTOFF)
                return minutes([None, 0, 1, None, 3], CUTOFF)
            return minutes([1, None] + [1]*8, cutoff_utc)

        def predict(values, horizon):
            seen.extend(values)
            return fake_predict(values, horizon)

        with self.patch_ingest(ingest):
            r = forecast.forecast_next_minutes(
                self.ch, cutoff_utc=CUTOFF, lookback_minutes=5, min_observed_minutes=3,
                predictor=predict, source="fixture",
            )
            score = forecast.backtest(
                self.ch, r, as_of_utc=max(datetime.now(timezone.utc), CUTOFF+10*MIN),
            )
        self.assertEqual(seen, [None, 0., 1., None, 3.])
        self.assertEqual(r["future_timestamps_utc"][0], "2026-12-05T12:00:00Z")
        self.assertEqual(r["future_timestamps_utc"][-1], "2026-12-05T12:09:00Z")
        self.assertEqual(r["input_window"]["baseline"]["value"], 4/3)
        self.assertEqual(json.loads(self.ch.rows[0][-1]), r)
        self.assertEqual(score["n_observed"], 9)
        self.assertEqual(score["mae_usd_per_min"], 0)
        self.assertEqual(score["p10_p90_coverage"], 1)
        self.assertEqual(score["protocol"], "fixture")

    def test_insufficient_prevents_inference_and_persistence(self):
        with self.patch_ingest(lambda *a, **k: minutes([None]*5, CUTOFF)):
            with self.assertRaises(forecast.ForecastNotReady) as err:
                forecast.forecast_next_minutes(self.ch, cutoff_utc=CUTOFF, lookback_minutes=5, min_observed_minutes=1)
        self.assertEqual(err.exception.as_dict()["code"], "insufficient_observations")
        self.assertFalse(self.ch.rows)

    def test_crossings_rejected(self):
        with self.patch_ingest(lambda *a, **k: minutes([0]*5, CUTOFF)):
            with self.assertRaises(forecast.ForecastNotReady) as err:
                forecast.forecast_next_minutes(
                    self.ch, cutoff_utc=CUTOFF, lookback_minutes=5, min_observed_minutes=1,
                    predictor=lambda v,n: {"p10":[1.]*n,"p50":[0.]*n,"p90":[2.]*n},
                    source="fixture",
                )
        self.assertEqual(err.exception.code, "crossing_quantiles")
        self.assertFalse(self.ch.rows)

    def test_mock_requires_distinct_model_provenance(self):
        with self.patch_ingest(lambda *a, **k: minutes([0]*5, CUTOFF)):
            with self.assertRaisesRegex(ValueError, "explicit model identity"):
                forecast.forecast_next_minutes(
                    self.ch, cutoff_utc=CUTOFF, lookback_minutes=5, min_observed_minutes=1,
                    predictor=fake_predict,
                )
