"""tests/test_mme_daily_units_20261208.py — Talimat E §3 MME günlük-birim
dönüşümünün saf fonksiyon kanıtları.

Kapsam: yıllık→günlük ölçek, işlem-uzayı MME bileşimi (H+C2+SM),
günlük-uzay dönüşümü (τ·f çarpımı), UNRESOLVED girdide None üretimi
(sayı ÜRETME sözleşmesi), duyarlılık ızgarası monotikliği. Tümü
sentetik — donmuş JSON OKUNMAZ (ana script kapılarıyla doğrulanır).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_research.random_entry.mme_daily_units_20261208 import (  # noqa: E402
    DAYS_PER_YEAR, hurdle_day_from_annual, mme_day, mme_per_trade,
    sensitivity_grid)


class ConversionTests(unittest.TestCase):

    def test_hurdle_day_from_annual(self):
        self.assertAlmostEqual(hurdle_day_from_annual(0.158761),
                               0.158761 / 365.25, places=12)
        self.assertAlmostEqual(hurdle_day_from_annual(0.0), 0.0)

    def test_mme_per_trade_composition(self):
        # MME_pt = H + C2 + 0,5·C2 = H + 1,5·C2
        self.assertAlmostEqual(mme_per_trade(0.7029, 0.4887),
                               0.7029 + 1.5 * 0.4887, places=12)

    def test_mme_day_formula(self):
        # H_gun + 1,5·C2·τ·f
        self.assertAlmostEqual(
            mme_day(0.0004, 0.5, 2.0, 0.01),
            0.0004 + 1.5 * 0.5 * 2.0 * 0.01, places=12)

    def test_unresolved_inputs_produce_none(self):
        """τ veya f UNRESOLVED (None) → sayı ÜRETİLMEZ (None döner)."""
        self.assertIsNone(mme_day(0.0004, 0.5, None, 0.01))
        self.assertIsNone(mme_day(0.0004, 0.5, 2.0, None))
        self.assertIsNone(mme_day(0.0004, 0.5, None, None))

    def test_mme_day_monotone_in_tau_and_f(self):
        base = mme_day(0.0004, 0.5, 1.0, 0.01)
        self.assertGreater(mme_day(0.0004, 0.5, 2.0, 0.01), base)
        self.assertGreater(mme_day(0.0004, 0.5, 1.0, 0.02), base)
        # H_gun=0 iken bile maliyet terimi pozitif τ ile eşik > 0
        self.assertGreater(mme_day(0.0, 0.5, 1.0, 0.01), 0.0)


class GridTests(unittest.TestCase):

    def test_grid_shape_and_consistency(self):
        rows = sensitivity_grid(0.0004, 0.5, [0.5, 1.0], [0.01, 0.02])
        self.assertEqual(len(rows), 4)
        for r in rows:
            self.assertAlmostEqual(
                r["mme_year_pct_IF"],
                round(r["mme_day_pct_IF"] * DAYS_PER_YEAR, 4), places=6)

    def test_grid_rows_match_formula(self):
        rows = sensitivity_grid(0.0004, 0.5, [1.0], [0.01])
        self.assertAlmostEqual(rows[0]["mme_day_pct_IF"],
                               0.0004 + 1.5 * 0.5 * 1.0 * 0.01, places=9)


if __name__ == "__main__":
    unittest.main()
