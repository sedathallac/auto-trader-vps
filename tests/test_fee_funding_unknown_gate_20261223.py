"""BÖLÜM B3 — §12.6 satır 6 fee/funding-unknown fail-closed testleri
(2026-12-23).

G5 bloklayıcı #5: "fee/funding-unknown fail-closed politikası (§12.6 satır
6) testi/süreci yok". `canary_fee_funding_gate.py` saf karar modülünün
deterministik, offline testleri. Ağ YOK, borsa YOK, saat YOK.

Kapsam: §12.6 satır 906 iki kol (new entry Disabled affected symbol /
existing Continue protected management; conservative reserve), §12.1 s.833
fee tier + feeBurn + funding input biliniyor mu, §8.2 s.595 feeBurn=False
beklentisi, §8.6 s.635 üst sınır yoksa sabit sayı uydurma (fail-closed),
§11.7 s.810 konservatif rezerv hesabı.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_fee_funding_gate import (        # noqa: E402
    evaluate_fee_funding, NEW_ENTRY_DISABLED, NEW_ENTRY_ALLOWED,
    EXISTING_CONTINUE_PROTECTED,
    FF_FEE_TIER_UNKNOWN, FF_FEE_BURN_NOT_FALSE, FF_FUNDING_INPUT_UNKNOWN,
    FF_EVIDENCE_INCOMPLETE,
)


def _known_evidence():
    """Tüm fee/funding input'ları bilinen, rezerv hesaplanabilir set."""
    return {
        "fee_tier_bps": {"maker": 0.0002, "taker": 0.0005},
        "fee_burn": False,
        "funding": {
            "current_rate": 0.0001,
            "next_funding_time_ms": 1_735_000_000_000,
            "interval_ms": 28_800_000,
            "cap": 0.0075,
            "floor": -0.0075,
        },
        "notional_usdt": 100.0,
        "conservative_fee_rate": 0.0005,
        "conservative_funding_rate": 0.0075,
    }


class TestFeeFundingGate(unittest.TestCase):
    def test_known_fee_and_funding_allows_new_entry_with_reserve(self):
        d = evaluate_fee_funding(_known_evidence())
        self.assertEqual(d.new_entry, NEW_ENTRY_ALLOWED)
        self.assertFalse(d.new_entry_disabled)
        self.assertFalse(d.affected_symbol)
        self.assertEqual(d.existing_position, EXISTING_CONTINUE_PROTECTED)
        self.assertEqual(d.reasons, ())
        # 100*0.0005 + 100*0.0075 = 0.05 + 0.75 = 0.8
        self.assertAlmostEqual(d.conservative_reserve_usdt, 0.8, places=8)

    def test_fee_burn_true_or_missing_disables_new_entry(self):
        for bad in (True, None, "false"):
            ev = _known_evidence()
            ev["fee_burn"] = bad
            d = evaluate_fee_funding(ev)
            self.assertEqual(d.new_entry, NEW_ENTRY_DISABLED,
                             f"fee_burn={bad!r} → Disabled")
            self.assertTrue(d.affected_symbol)
            self.assertIn(FF_FEE_BURN_NOT_FALSE, d.reasons)
            # mevcut pozisyon kolu DEĞİŞMEZ (§12.6 s.906)
            self.assertEqual(d.existing_position,
                             EXISTING_CONTINUE_PROTECTED)

    def test_fee_tier_missing_or_invalid_disables_new_entry(self):
        for bad in (None, {}, {"maker": 0.0002},
                    {"maker": None, "taker": 0.0005},
                    {"maker": 0.0002, "taker": 0.0},
                    {"maker": 0.0002, "taker": "x"},
                    {"maker": 0.0002, "taker": float("nan")}):
            ev = _known_evidence()
            ev["fee_tier_bps"] = bad
            d = evaluate_fee_funding(ev)
            self.assertEqual(d.new_entry, NEW_ENTRY_DISABLED,
                             f"fee_tier={bad!r} → Disabled")
            self.assertIn(FF_FEE_TIER_UNKNOWN, d.reasons)

    def test_funding_missing_or_incomplete_disables_new_entry(self):
        for bad in (None, {}, {"current_rate": 0.0001},
                    {"current_rate": float("nan"),
                     "next_funding_time_ms": 1, "interval_ms": 1,
                     "cap": 0.01, "floor": -0.01},
                    {"current_rate": 0.0001, "next_funding_time_ms": 0,
                     "interval_ms": 1, "cap": 0.01, "floor": -0.01},
                    {"current_rate": 0.0001, "next_funding_time_ms": 1,
                     "interval_ms": 0, "cap": 0.01, "floor": -0.01},
                    {"current_rate": 0.0001, "next_funding_time_ms": 1,
                     "interval_ms": 1, "cap": None, "floor": -0.01}):
            ev = _known_evidence()
            ev["funding"] = bad
            d = evaluate_fee_funding(ev)
            self.assertEqual(d.new_entry, NEW_ENTRY_DISABLED,
                             f"funding={bad!r} → Disabled")
            self.assertIn(FF_FUNDING_INPUT_UNKNOWN, d.reasons)

    def test_unknown_always_keeps_existing_protected_management(self):
        """§12.6 satır 906: her bilinmeyen durumda existing position kolu
        'Continue protected management; conservative reserve' kalır."""
        for ev in ({}, {"fee_burn": True}, {"funding": None}, None, []):
            d = evaluate_fee_funding(ev)
            self.assertEqual(d.existing_position,
                             EXISTING_CONTINUE_PROTECTED)

    def test_no_hardcoded_number_when_bound_unknown(self):
        """§8.6 s.635: üst sınır yoksa sabit sayı uydurulmaz → rezerv None."""
        ev = _known_evidence()
        del ev["conservative_fee_rate"]
        d = evaluate_fee_funding(ev)
        self.assertIsNone(d.conservative_reserve_usdt)
        self.assertFalse(d.audit["conservative_reserve_available"])
        ev2 = _known_evidence()
        ev2["conservative_funding_rate"] = None
        d2 = evaluate_fee_funding(ev2)
        self.assertIsNone(d2.conservative_reserve_usdt)
        ev3 = _known_evidence()
        ev3["notional_usdt"] = 0.0
        d3 = evaluate_fee_funding(ev3)
        self.assertIsNone(d3.conservative_reserve_usdt)

    def test_fail_closed_on_non_dict_evidence(self):
        for bad in (None, [], "x"):
            d = evaluate_fee_funding(bad)
            self.assertEqual(d.new_entry, NEW_ENTRY_DISABLED)
            self.assertEqual(d.reasons, (FF_EVIDENCE_INCOMPLETE,))
            self.assertTrue(d.affected_symbol)


if __name__ == "__main__":
    unittest.main()
