"""BÖLÜM B3 — §14.7 CAPITAL_RELEASED close-proof guard testleri (2026-12-23).

G5 bloklayıcı #4: "CAPITAL_RELEASED close-proof zinciri (§14.7) kodda hiç
yok". `canary_capital_release.py` saf guard'ının deterministik, offline
testleri. Ağ YOK, borsa YOK, saat YOK (girdi özlüğü doğrudan verilir).

Kapsam: §14.7 altı guard (satır 1230-1235) + idempotency (s.1235) +
fail-closed (eksik/None kanıt RED) + ortogonallik (PROVISIONAL PnL
sermaye bırakmayı engellemez; PROVISIONAL pozitif PnL risk bütçesini
büyütmez, §14.7 s.1237 / §8.5 s.629).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_capital_release import (          # noqa: E402
    evaluate_capital_release, pnl_provisional_allows_capital_release,
    provisional_positive_pnl_creditable,
    RELEASE_REQUESTED, RELEASE_BLOCKED, PNL_PROVISIONAL, PNL_FINAL,
    CR_POSITION_NOT_FLAT, CR_NORMAL_ORDERS_UNRESOLVED,
    CR_ALGO_ORDERS_UNRESOLVED, CR_LATE_FILL_UNRESOLVED,
    CR_ORPHAN_CAN_REOPEN, CR_CLOSE_PROOF_MISSING,
    CR_RISK_RELEASE_NOT_ACCEPTED, CR_IDEMPOTENCY_KEY_MISSING,
    CR_EVIDENCE_INCOMPLETE,
)


def _full_evidence():
    """§14.7 altı guard'ı da geçen TAM kanıt seti."""
    return {
        "position_amt_zero_fresh": True,
        "normal_orders_terminal_proof": True,
        "algo_orders_terminal_proof": True,
        "fills_reconciled_no_late": True,
        "no_orphan_can_reopen": True,
        "close_proof_id": "close-proof-pos-7-20261223T00:00:00Z",
        "risk_release_accepted": True,
        "idempotency_key": "reservation-pos-7-release",
    }


class TestCapitalReleaseGuards(unittest.TestCase):
    def test_all_guards_pass_requests_release(self):
        d = evaluate_capital_release(_full_evidence())
        self.assertTrue(d.ok)
        self.assertEqual(d.state, RELEASE_REQUESTED)
        self.assertEqual(d.reasons, ())
        self.assertTrue(all(d.guard_results.values()))

    def test_each_guard_failure_blocks_with_specific_reason(self):
        """Tek tek her §14.7 guard'ı için: o guard düşerse RED + o kod."""
        cases = [
            ("position_amt_zero_fresh", CR_POSITION_NOT_FLAT),
            ("normal_orders_terminal_proof", CR_NORMAL_ORDERS_UNRESOLVED),
            ("algo_orders_terminal_proof", CR_ALGO_ORDERS_UNRESOLVED),
            ("fills_reconciled_no_late", CR_LATE_FILL_UNRESOLVED),
            ("no_orphan_can_reopen", CR_ORPHAN_CAN_REOPEN),
            ("risk_release_accepted", CR_RISK_RELEASE_NOT_ACCEPTED),
        ]
        for key, expected in cases:
            ev = _full_evidence()
            ev[key] = False
            d = evaluate_capital_release(ev)
            self.assertFalse(d.ok, f"{key}=False RED üretmeliydi")
            self.assertEqual(d.state, RELEASE_BLOCKED)
            self.assertIn(expected, d.reasons)
            self.assertEqual(len(d.reasons), 1,
                             f"yalnız {key} neden olmalı: {d.reasons}")

    def test_close_proof_and_idempotency_keys_required(self):
        for key, expected in (
                ("close_proof_id", CR_CLOSE_PROOF_MISSING),
                ("idempotency_key", CR_IDEMPOTENCY_KEY_MISSING)):
            for bad in (None, "", "   "):
                ev = _full_evidence()
                ev[key] = bad
                d = evaluate_capital_release(ev)
                self.assertFalse(d.ok, f"{key}={bad!r} RED üretmeliydi")
                self.assertIn(expected, d.reasons)

    def test_fail_closed_on_missing_or_none_evidence(self):
        """Kanıt alanı eksik/None → 'geçti' varsayılmaz (RED)."""
        for key in ("position_amt_zero_fresh", "normal_orders_terminal_proof",
                    "algo_orders_terminal_proof", "fills_reconciled_no_late",
                    "no_orphan_can_reopen", "risk_release_accepted"):
            for bad in (None, 1, "true"):
                ev = _full_evidence()
                ev[key] = bad
                d = evaluate_capital_release(ev)
                self.assertFalse(d.ok, f"{key}={bad!r} fail-closed olmalı")

    def test_empty_and_non_dict_evidence_blocked(self):
        d = evaluate_capital_release({})
        self.assertFalse(d.ok)
        self.assertIn(CR_POSITION_NOT_FLAT, d.reasons)
        self.assertIn(CR_CLOSE_PROOF_MISSING, d.reasons)
        for bad in (None, [], "x"):
            d = evaluate_capital_release(bad)
            self.assertFalse(d.ok)
            self.assertEqual(d.reasons, (CR_EVIDENCE_INCOMPLETE,))

    def test_provisional_pnl_orthogonal_to_capital_release(self):
        """§14.7 s.1237 + region A/B: fee/funding PROVISIONAL → sermaye
        bırakma engellenmez; PROVISIONAL pozitif PnL risk bütçesini
        büyütemez."""
        self.assertTrue(pnl_provisional_allows_capital_release(
            PNL_PROVISIONAL))
        self.assertTrue(pnl_provisional_allows_capital_release(PNL_FINAL))
        self.assertFalse(pnl_provisional_allows_capital_release("UNKNOWN"))
        self.assertFalse(pnl_provisional_allows_capital_release(None))
        self.assertFalse(provisional_positive_pnl_creditable(PNL_PROVISIONAL))
        self.assertTrue(provisional_positive_pnl_creditable(PNL_FINAL))
        self.assertFalse(provisional_positive_pnl_creditable("UNKNOWN"))


if __name__ == "__main__":
    unittest.main()
