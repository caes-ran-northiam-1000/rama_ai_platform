"""Tests for rbsm.costing — rate lookup and cost math."""

import json
import tempfile
import unittest
from pathlib import Path

from rbsm.costing import (
    default_rates_path, load_rates, rate_for, request_cost,
)

RATES = {
    "default_per_1m": 0.30,
    "by_model": {
        "lfm2.5": {"per_1m": 0.10, "prompt_per_1m": 0.08,
                   "completion_per_1m": 0.20},
        "nomic-embed": 0.02,
    },
}


class TestLoadRates(unittest.TestCase):
    def test_loads_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(RATES, f)
            path = f.name
        try:
            self.assertEqual(load_rates(path)["default_per_1m"], 0.30)
        finally:
            Path(path).unlink()

    def test_missing_file_returns_default(self):
        self.assertEqual(load_rates("/nonexistent/rates.json"),
                         {"default_per_1m": 0.30, "by_model": {}})

    def test_default_rates_path_exists(self):
        self.assertTrue(default_rates_path().exists())


class TestRateFor(unittest.TestCase):
    def test_flat_number_entry(self):
        per, pr, cr = rate_for("nomic-embed", RATES)
        self.assertEqual((per, pr, cr), (0.02, 0.02, 0.02))

    def test_split_pricing_entry(self):
        per, pr, cr = rate_for("lfm2.5", RATES)
        self.assertEqual((per, pr, cr), (0.10, 0.08, 0.20))

    def test_case_insensitive(self):
        self.assertEqual(rate_for("LFM2.5", RATES)[0], 0.10)

    def test_unknown_model_uses_default(self):
        self.assertEqual(rate_for("mystery", RATES), (0.30, 0.30, 0.30))

    def test_none_model_uses_default(self):
        self.assertEqual(rate_for(None, RATES)[0], 0.30)


class TestRequestCost(unittest.TestCase):
    def test_split_pricing_math(self):
        # 500k prompt @0.08 + 500k completion @0.20 per 1M = 0.04 + 0.10
        cost = request_cost(500_000, 500_000, "lfm2.5", RATES)
        self.assertAlmostEqual(cost, 0.14, places=6)

    def test_flat_rate_math(self):
        # 1M tokens @0.02 = $0.02
        self.assertAlmostEqual(request_cost(600_000, 400_000,
                                             "nomic-embed", RATES), 0.02)

    def test_default_rate_math(self):
        # 100k tokens @0.30/1M = $0.03
        self.assertAlmostEqual(request_cost(50_000, 50_000,
                                             "unknown", RATES), 0.03)


if __name__ == "__main__":
    unittest.main()
