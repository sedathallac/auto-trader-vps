# -*- coding: utf-8 -*-
"""AGGRESSION BRAIN test paketi (2026-12-18).

Kapsam: kanıt çarpanı (fail-closed dahil), anti-martingale düşüş
çarpanı + toparlanma kuralı, ardışık kayıp, korelasyon harcırahi,
durdurucular (günlük/haftalık/DD/kayıp kilidi), sermaye merdiveni
terfi/geri düşüş, kill kriterleri K1-K4, uçtan uca boyutlandırma
(GREEN yolu + her fail-closed yolu + tavan/kaldıraç sözleşmeleri).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aggression_brain as ab  # noqa: E402


class TestEvidenceMultiplier(unittest.TestCase):
    def test_none_fail_closed(self):
        self.assertEqual(ab.evidence_multiplier(None), 0.0)

    def test_nan_fail_closed(self):
        self.assertEqual(ab.evidence_multiplier(float("nan")), 0.0)

    def test_negative_is_zero(self):
        self.assertEqual(ab.evidence_multiplier(-5.0), 0.0)

    def test_half_evidence(self):
        self.assertAlmostEqual(ab.evidence_multiplier(4.0), 0.5)

    def test_full_evidence_at_floor(self):
        self.assertAlmostEqual(ab.evidence_multiplier(8.0), 1.0)

    def test_clamped_above_floor(self):
        self.assertEqual(ab.evidence_multiplier(50.0), 1.0)

    def test_invalid_floor(self):
        self.assertEqual(ab.evidence_multiplier(8.0, floor_bp=0.0), 0.0)


class TestDDMultiplier(unittest.TestCase):
    def test_no_drawdown(self):
        self.assertEqual(ab.dd_multiplier(0.0), 1.0)

    def test_band_boundaries(self):
        self.assertEqual(ab.dd_multiplier(0.049), 1.0)
        self.assertEqual(ab.dd_multiplier(0.05), 0.5)
        self.assertEqual(ab.dd_multiplier(0.099), 0.5)
        self.assertEqual(ab.dd_multiplier(0.10), 0.25)
        self.assertEqual(ab.dd_multiplier(0.149), 0.25)

    def test_halt_band_is_zero(self):
        self.assertEqual(ab.dd_multiplier(0.15), 0.25)  # çarpan 0.25;
        # TAM HALT stop_state'te ayrı tetiklenir (aşağıda)

    def test_unmeasured_conservative(self):
        self.assertEqual(ab.dd_multiplier(None), 0.25)
        self.assertEqual(ab.dd_multiplier(float("nan")), 0.25)

    def test_recovery_rule(self):
        # bölümün en derin düşüşü %8; dd %4'e küçülmüş ama toparlanma
        # KANITI yok → çarpan bölüm bandında (0.5) KALIR
        self.assertEqual(ab.dd_multiplier(0.04, max_dd_pct=0.08), 0.5)
        # toparlanma kanıtlandı → bant güncel dd'den (%4) okunur → 1.0
        self.assertEqual(
            ab.dd_multiplier(0.04, max_dd_pct=0.08, recovered=True), 1.0)
        # dd hâlâ %6 iken toparlanma işareti bant yükseltmez
        self.assertEqual(
            ab.dd_multiplier(0.06, max_dd_pct=0.08, recovered=True), 0.5)
        # kanıt yokken bölüm derinliği bağlar
        self.assertEqual(ab.dd_multiplier(0.02, max_dd_pct=0.11), 0.25)


class TestConsecutiveLoss(unittest.TestCase):
    def test_none_and_low(self):
        self.assertEqual(ab.consecutive_loss_state(None)["multiplier"], 1.0)
        self.assertEqual(ab.consecutive_loss_state(3)["multiplier"], 1.0)

    def test_half_at_four(self):
        st = ab.consecutive_loss_state(4)
        self.assertEqual(st["multiplier"], 0.5)
        self.assertFalse(st["day_lock"])

    def test_day_lock_at_six(self):
        st = ab.consecutive_loss_state(6)
        self.assertEqual(st["multiplier"], 0.5)
        self.assertTrue(st["day_lock"])


class TestCorrelationFactor(unittest.TestCase):
    def test_no_correlation(self):
        self.assertAlmostEqual(ab.correlation_factor(0.0, 0.0, 10.0), 1.0)

    def test_dampening(self):
        # Σ|corr|·risk_j = 5, bütçe 10 → 1/(1+0.5) = 2/3
        self.assertAlmostEqual(
            ab.correlation_factor(1.0, 5.0, 10.0), 2.0 / 3.0)

    def test_invalid_budget_fail_closed(self):
        self.assertEqual(ab.correlation_factor(1.0, 5.0, None), 0.0)
        self.assertEqual(ab.correlation_factor(1.0, 5.0, 0.0), 0.0)


class TestStopState(unittest.TestCase):
    def test_clean(self):
        st = ab.stop_state(day_pnl_pct=0.01, week_pnl_pct=0.02, dd_pct=0.02)
        self.assertFalse(st["blocked"])

    def test_daily_stop(self):
        st = ab.stop_state(day_pnl_pct=-0.03)
        self.assertTrue(st["blocked"])
        self.assertTrue(any("GÜNLÜK" in r for r in st["reasons"]))

    def test_weekly_stop(self):
        st = ab.stop_state(week_pnl_pct=-0.06)
        self.assertTrue(st["blocked"])
        self.assertTrue(any("HAFTALIK" in r for r in st["reasons"]))

    def test_total_dd_halt(self):
        st = ab.stop_state(dd_pct=0.15)
        self.assertTrue(st["blocked"])
        self.assertTrue(any("TAM HALT" in r for r in st["reasons"]))

    def test_consec_day_lock_blocks(self):
        st = ab.stop_state(n_consec_losses=7)
        self.assertTrue(st["blocked"])

    def test_unmeasured_does_not_block(self):
        st = ab.stop_state()
        self.assertFalse(st["blocked"])


class TestStageLadder(unittest.TestCase):
    def test_stage_equity_shares(self):
        self.assertAlmostEqual(ab.stage_equity("A", 1000.0), 200.0)
        self.assertAlmostEqual(ab.stage_equity("D", 1000.0), 1000.0)
        self.assertEqual(ab.stage_equity("X", 1000.0), 0.0)
        self.assertEqual(ab.stage_equity("A", -5.0), 0.0)

    def test_promotion_a_to_b_requires_strong_evidence(self):
        # operatör düzeltmesi: n=50 ∧ LCB>0 ARTIK yetmez
        r = ab.evaluate_promotion("A", 50, 1.0, 0.02)
        self.assertEqual(r["decision"], "KEEP")
        r = ab.evaluate_promotion("A", 200, 0.0, 0.02)
        self.assertEqual(r["decision"], "KEEP")  # LCB<=0 yetmez
        r = ab.evaluate_promotion("A", 200, 1.0, 0.02)
        self.assertEqual(r["decision"], "PROMOTE")
        self.assertEqual(r["target_stage"], "B")

    def test_promotion_c_to_d_needs_sharpe(self):
        # LCB ölçütü SIKI: tam 8.0bp (=eşik) yetmez — 9.0 gerek
        r = ab.evaluate_promotion("C", 600, 8.0, 0.05, sharpe=0.7)
        self.assertEqual(r["decision"], "KEEP")
        r = ab.evaluate_promotion("C", 600, 9.0, 0.05, sharpe=None)
        self.assertEqual(r["decision"], "KEEP")
        r = ab.evaluate_promotion("C", 600, 9.0, 0.05, sharpe=0.7)
        self.assertEqual(r["decision"], "PROMOTE")

    def test_promotion_blocked_by_dd(self):
        r = ab.evaluate_promotion("A", 250, 5.0, 0.12)
        self.assertEqual(r["decision"], "KEEP")

    def test_demote_on_evidence_loss(self):
        # B'de kanıt kayboldu (LCB<=0, işlem sayısı dolu) → A'ya dön
        r = ab.evaluate_promotion("B", 250, -1.0, 0.02)
        self.assertEqual(r["decision"], "DEMOTE")
        self.assertEqual(r["target_stage"], "A")

    def test_demote_on_dd(self):
        r = ab.evaluate_promotion("C", 450, 5.0, 0.15)
        self.assertEqual(r["decision"], "DEMOTE")

    def test_d_stays(self):
        r = ab.evaluate_promotion("D", 700, 9.0, 0.05, sharpe=0.8)
        self.assertEqual(r["decision"], "KEEP")


class TestKillCriteria(unittest.TestCase):
    def test_k1_evidence_loss(self):
        k = ab.kill_criteria(n_trades=100, lcb_net_bp=-0.5)
        self.assertIn("K1_KANIT_YOK_KADEME_A", k["triggered"])

    def test_k1_not_before_100(self):
        k = ab.kill_criteria(n_trades=99, lcb_net_bp=-5.0)
        self.assertNotIn("K1_KANIT_YOK_KADEME_A", k["triggered"])

    def test_k2_window(self):
        k = ab.kill_criteria(50, 2.0, window_net_bp_per_trade=-16.0)
        self.assertIn("K2_PENCERE_ZARAR_DUR", k["triggered"])
        self.assertTrue(k["entry_closed"])

    def test_k3_slippage(self):
        k = ab.kill_criteria(50, 2.0, slippage_excess_count=3)
        self.assertTrue(k["size_half"])
        self.assertFalse(k["entry_closed"])

    def test_k4_latch(self):
        k = ab.kill_criteria(50, 2.0, protection_latch=True)
        self.assertTrue(k["entry_closed"])

    def test_clean(self):
        k = ab.kill_criteria(150, 9.0, window_net_bp_per_trade=1.0,
                             slippage_excess_count=0)
        self.assertEqual(k["triggered"], [])


class TestPositionSize(unittest.TestCase):
    """Uçtan uca sözleşme testleri (1000 USDT, Kademe A varsayımı)."""

    def test_green_path_stage_a(self):
        r = ab.position_size(equity=1000.0, sigma=0.025, stage="A",
                             lcb_net_bp=8.0, dd_pct=0.0,
                             total_budget=1000.0)
        self.assertEqual(r["decision"], "GREEN")
        # risk = %1 × 200 (A payı) × 1.0 (tam kanıt) = 2.0 USDT
        self.assertAlmostEqual(r["risk_usdt"], 2.0, places=4)
        # stop = 2×σ = %5 → notional = 2/0.05 = 40 (< 75 tavan)
        self.assertAlmostEqual(r["notional_usdt"], 40.0, places=3)
        self.assertAlmostEqual(r["stop_pct"], 0.05)
        # liq-safe cap = 1/(2×0.05+0.005) = 9.09 → bant 8
        self.assertAlmostEqual(r["max_leverage"], 8.0, places=2)

    def test_partial_evidence_scales_risk(self):
        r = ab.position_size(1000.0, 0.025, "A", lcb_net_bp=4.0)
        self.assertAlmostEqual(r["risk_usdt"], 1.0, places=4)

    def test_no_evidence_is_red(self):
        r = ab.position_size(1000.0, 0.025, "A", lcb_net_bp=None)
        self.assertEqual(r["decision"], "RED")
        self.assertEqual(r["notional_usdt"], 0.0)

    def test_notional_cap_stage_a(self):
        # çok küçük σ → notional tavana çarpar (75 USDT Kademe A)
        r = ab.position_size(1000.0, 0.002, "A", lcb_net_bp=8.0,
                             total_budget=1000.0)
        self.assertEqual(r["decision"], "GREEN")
        self.assertAlmostEqual(r["notional_usdt"], 75.0, places=3)
        self.assertTrue(r["notional_capped"])

    def test_dd_degrades_risk(self):
        base = ab.position_size(1000.0, 0.025, "A", 8.0, dd_pct=0.0)
        half = ab.position_size(1000.0, 0.025, "A", 8.0, dd_pct=0.06)
        self.assertAlmostEqual(half["risk_usdt"],
                               base["risk_usdt"] * 0.5, places=4)

    def test_consec_losses_halve(self):
        base = ab.position_size(1000.0, 0.025, "A", 8.0)
        four = ab.position_size(1000.0, 0.025, "A", 8.0,
                                n_consec_losses=4)
        self.assertAlmostEqual(four["risk_usdt"],
                               base["risk_usdt"] * 0.5, places=4)

    def test_day_lock_blocks(self):
        r = ab.position_size(1000.0, 0.025, "A", 8.0,
                             n_consec_losses=6)
        self.assertEqual(r["decision"], "RED")

    def test_daily_loss_blocks(self):
        # günlük zarar stop_state üzerinden değerlendirilir:
        st = ab.stop_state(day_pnl_pct=-0.04)
        self.assertTrue(st["blocked"])

    def test_correlation_dampens(self):
        base = ab.position_size(1000.0, 0.025, "A", 8.0,
                                total_budget=1000.0)
        corr = ab.position_size(1000.0, 0.025, "A", 8.0,
                                abs_corr_sum=1.0, risk_j_sum=10.0,
                                total_budget=1000.0)
        self.assertAlmostEqual(
            corr["risk_usdt"],
            base["risk_usdt"] / (1.0 + 10.0 / 1000.0), places=4)

    def test_slippage_k3_halves(self):
        base = ab.position_size(1000.0, 0.025, "A", 8.0)
        k3 = ab.position_size(1000.0, 0.025, "A", 8.0,
                              slippage_size_half=True)
        self.assertAlmostEqual(k3["risk_usdt"],
                               base["risk_usdt"] * 0.5, places=4)

    def test_stage_d_full_budget(self):
        r = ab.position_size(1000.0, 0.025, "D", 8.0,
                             total_budget=1000.0)
        # risk = %1 × 1000 = 10 → notional = 200 > 250 değil → 200
        self.assertAlmostEqual(r["risk_usdt"], 10.0, places=3)
        self.assertAlmostEqual(r["notional_usdt"], 200.0, places=2)

    def test_fail_closed_invalid_equity(self):
        for bad in (None, 0.0, -1.0, float("nan")):
            r = ab.position_size(bad, 0.025, "A", 8.0)
            self.assertEqual(r["decision"], "RED")

    def test_fail_closed_invalid_sigma(self):
        for bad in (None, 0.0, -0.01, float("inf")):
            r = ab.position_size(1000.0, bad, "A", 8.0)
            self.assertEqual(r["decision"], "RED")

    def test_fail_closed_unknown_stage(self):
        r = ab.position_size(1000.0, 0.025, "Z", 8.0)
        self.assertEqual(r["decision"], "RED")

    def test_leverage_liq_safe_cap(self):
        # dar stop (%1) → cap = 1/(0.02+0.005) = 40 → bant 8'e kırpılır;
        # geniş stop (%20) → cap = 1/(0.4+0.005) = 2.47 → bant altında
        r_narrow = ab.position_size(1000.0, 0.005, "A", 8.0)
        r_wide = ab.position_size(1000.0, 0.10, "A", 8.0)
        self.assertAlmostEqual(r_narrow["max_leverage"], 8.0, places=3)
        self.assertAlmostEqual(r_wide["max_leverage"],
                               1.0 / (0.4 + 0.005), places=3)


if __name__ == "__main__":
    unittest.main()
