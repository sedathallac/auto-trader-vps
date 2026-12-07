"""tests/test_power_assumptions_20261207.py — Talimat E §2.3 güç varsayım
denetiminin deterministik kanıtları.

Kapsam: donmuş Test B formülünün A2/A2.1 değerleriyle birebir yeniden
üretimi; AR(1) Σρ̂ kalibrasyonu; Monte Carlo senaryolarının (a) formülle
eşleşmesi (S1), (b) H0'da nominal boyuta yaklaşması, (c) deterministismi;
karar ağacının FAIL/INSUFFICIENT çakışmazlığı. Simülasyon testleri
SENTEİK — gerçek forward-return OKUNMAZ.
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_research.random_entry.power_assumptions_20261207 import (  # noqa: E402
    DELTA_C1, DELTA_C2, K_DAYS, N_TRADES, aggregate_verdict, calibrate_phi,
    classify_gate, cond_sd, first_step_power, keff_power_table,
    normalize_sizes, phi, simulate_scenario)

DATA_PRESENT = os.path.exists(os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "live_chain_gap_flips_devcore_20261207.json"))


class FrozenFormulaTests(unittest.TestCase):
    """Donmuş formül — A2 / A2.1 rapor değerleriyle birebir (değişmezlik)."""

    def test_cond_sd_legacy_a21(self):
        # A2.1 yerleşik tasarım: sd(102, 34) = 1.890
        self.assertAlmostEqual(cond_sd(102, 34), 1.8902, places=4)

    def test_power_count_only_upper_bound(self):
        # testb_power_realistic: n=31857, k=1580 → C1 0.1655 / C2 0.4249
        self.assertEqual(first_step_power(DELTA_C1, N_TRADES, K_DAYS), 0.1655)
        self.assertEqual(first_step_power(DELTA_C2, N_TRADES, K_DAYS), 0.4249)

    def test_power_at_keff_205(self):
        # Görev 1 ESS noktası: C1 0.0383 / C2 0.0693 (§2.2 ile aynı)
        self.assertEqual(first_step_power(DELTA_C1, N_TRADES, 205), 0.0383)
        self.assertEqual(first_step_power(DELTA_C2, N_TRADES, 205), 0.0693)

    def test_formula_is_frozen_direction(self):
        # güç k'de artan; δ'de artan — YASAK yönlerinin tersine dönmediği
        self.assertLess(first_step_power(DELTA_C1, N_TRADES, 205),
                        first_step_power(DELTA_C1, N_TRADES, 1580))
        self.assertLess(first_step_power(DELTA_C1, N_TRADES, 205),
                        first_step_power(DELTA_C2, N_TRADES, 205))


class CalibrationTests(unittest.TestCase):
    """AR(1) φ* kalibrasyonu — Σρ̂ hedefine (k_eff=205 tutarlılığı)."""

    def test_phi_calibration_hits_target(self):
        phi_star, achieved = calibrate_phi(n=100_000)
        self.assertAlmostEqual(achieved, 3.3547, delta=0.05)
        self.assertGreater(phi_star, 0.5)
        self.assertLess(phi_star, 0.95)

    def test_calibration_deterministic(self):
        p1 = calibrate_phi(n=50_000)
        p2 = calibrate_phi(n=50_000)
        self.assertEqual(p1, p2)


class NormalizeSizesTests(unittest.TestCase):
    """normalize_sizes invariantları — toplam TAM n, tüm boyutlar ≥ 1."""

    def test_invariants_on_synthetic(self):
        rng = np.random.default_rng(9)
        # ağır aşırı-yuvarlama senaryoları dahil (küçük toplam → büyük
        # ölçek; büyük toplam → küçük ölçek)
        for total, k in ((100, 50), (50, 100), (10_000, 40), (7, 30)):
            raw = rng.integers(1, max(2, total // k + 2), k).astype(float)
            raw = raw * (total / raw.sum())
            out = normalize_sizes(raw)
            self.assertEqual(int(out.sum()), N_TRADES)
            self.assertGreaterEqual(float(out.min()), 1.0)
            self.assertEqual(len(out), k)

    def test_negative_rounding_never_propagates(self):
        """Toplamı zaten n olan dizi: yuvarlama artı/eksi sapması en
        büyük elemanlarda emilir — hiçbir eleman 1'in altına inmez."""
        rng = np.random.default_rng(21)
        raw = rng.integers(1, 300, 1580).astype(float)
        out = normalize_sizes(raw)
        self.assertEqual(int(out.sum()), N_TRADES)
        self.assertGreaterEqual(float(out.min()), 1.0)


@unittest.skipUnless(DATA_PRESENT, "gerçek flip listesi yok (~D/canary-realdata)")
class SimulationTests(unittest.TestCase):
    """Monte Carlo senaryoları — sentetik getiri, ampirik gün boyutları."""

    @classmethod
    def setUpClass(cls):
        # tüm hücreleri içeren tek koşum (pahalı kısmı bir kez yap)
        cls.phi_star = calibrate_phi(n=100_000)[0]
        cls.s1 = simulate_scenario("S1_test", "equal", 0.0,
                                   n_rep=4000, seed=101)
        cls.s1b = simulate_scenario("S1b_test", "equal", cls.phi_star,
                                    n_rep=4000, seed=103)
        cls.s2 = simulate_scenario("S2_test", "empirical", 0.0,
                                   n_rep=4000, seed=102)

    @staticmethod
    def _cell(cells, k_se, delta):
        for c in cells:
            if c["k_se"] == k_se and c["delta"] == delta:
                return c
        raise KeyError((k_se, delta))

    def test_s1_matches_formula_exactly(self):
        """Eşit boyut + bağımsızlık + normallik (φ=0): gerçek sd =
        cond_sd(n, 1580) — YALNIZ k_se=1580 hücresi formülle birebir
        eşleşir; k_se=205 hücresi aşırı-düzeltmedir (muhafazakâr)."""
        for d in ("H0_size", "C1", "C2"):
            c = self._cell(self.s1, K_DAYS, d)
            tol = 5.0 * c["mc_se"] + 1e-4
            self.assertAlmostEqual(
                c["empirical_reject_rate"], c["formula_power"],
                delta=tol, msg=f"S1 k=1580 {d}")

    def test_s1_overcorrection_is_conservative(self):
        """φ=0 altında k_se=205 kullanımı se'yi şişirir → red oranı
        formülün (kalibre olmayan) değerinden DÜŞÜK kalır."""
        for d in ("H0_size", "C1", "C2"):
            c = self._cell(self.s1, 205, d)
            self.assertLessEqual(
                c["empirical_reject_rate"],
                c["formula_power"] + 5.0 * c["mc_se"] + 1e-4,
                msg=f"S1 k=205 {d}")

    def test_s1b_ar1_calibrated_matches_formula_at_keff(self):
        """AR(1) φ* (Σρ̂=3.3547) + eşit boyut: gerçek sd = cond_sd(n, 205)
        — k_eff=205 düzeltmesi hedef bağımlılık altında testi KALİBRE
        eder; k_se=205 hücreleri formülle birebir."""
        for d in ("H0_size", "C1", "C2"):
            c = self._cell(self.s1b, 205, d)
            tol = 5.0 * c["mc_se"] + 1e-4
            self.assertAlmostEqual(
                c["empirical_reject_rate"], c["formula_power"],
                delta=tol, msg=f"S1b k=205 {d}")

    def test_s1b_uncorrected_is_anti_conservative(self):
        """AR(1) bağımlılık + k_se=1580 (düzeltsiz): se küçük kalır → H0
        red oranı nominalin ÜSTÜNE çıkar — k_eff düzeltmesinin gereği."""
        c = self._cell(self.s1b, K_DAYS, "H0_size")
        nominal = 1.0 - phi(2.2414)
        self.assertGreater(c["empirical_reject_rate"],
                           nominal + 2.0 * c["mc_se"])

    def test_s1_null_size_nominal(self):
        c = self._cell(self.s1, K_DAYS, "H0_size")
        nominal = 1.0 - phi(2.2414)
        self.assertAlmostEqual(c["empirical_reject_rate"], nominal,
                               delta=5.0 * c["mc_se"] + 1e-4)

    def test_s2_heterogeneous_sizes_shift_size_upward(self):
        """Ampirik (eşit olmayan) gün boyutları + trade_mean: donmuş se
        küçüktür gerçek sd'den → H0 red oranı nominalin ÜSTÜNE çıkar
        (anti-muhafazakâr yön denetimi — formülün iyimserlik YÖNÜ)."""
        c = self._cell(self.s2, K_DAYS, "H0_size")
        nominal = 1.0 - phi(2.2414)
        # yön: en az nominalin 2 katı (cv² şişmesi); üst sınır sağduyu
        self.assertGreater(c["empirical_reject_rate"],
                           nominal + 2.0 * c["mc_se"])
        self.assertLess(c["empirical_reject_rate"], 0.10)

    def test_determinism_same_seed(self):
        a = simulate_scenario("DET_test", "equal", 0.0, n_rep=500, seed=77)
        b = simulate_scenario("DET_test", "equal", 0.0, n_rep=500, seed=77)
        self.assertEqual(a, b)

    def test_power_stays_below_half_everywhere(self):
        """Tüm senaryo × k_se × δ hücrelerinde ampirik 'güç' < 0.50 —
        simülasyon da formül gibi yetersiz güç sonuçlandırır (S2'nin
        anti-muhafazakâr boyut şişmesi DAHİL; ≥0.50 olsaydı bile bu
        boyut şişmesinden gelir, gerçek güç kanıtı olamazdı)."""
        for cells in (self.s1, self.s1b, self.s2):
            for c in cells:
                if c["delta"] != "H0_size":
                    self.assertLess(c["empirical_reject_rate"], 0.50,
                                    msg=str(c))


class DecisionTreeTests(unittest.TestCase):
    """FAIL/INSUFFICIENT öncelik ÇAKIŞMAYAN karar ağacı."""

    def test_single_label_per_gate(self):
        # tüm girdi kombinasyonları TAM OLARAK bir etiket üretir
        valid = {"FAIL", "INSUFFICIENT", "PASS", "PASS_INSUFFICIENT_POWER"}
        for ir in (True, False):
            for tm in (True, False, None):
                for po in (True, False, None):
                    self.assertIn(classify_gate(ir, tm, po), valid)

    def test_fail_and_insufficient_never_coexist(self):
        # FAIL ancak değerlendirilebilir kapıda; INSUFFICIENT yalnız
        # değerlendirileMEYende — ayrık ilk dallar
        self.assertEqual(classify_gate(False, False, False), "INSUFFICIENT")
        self.assertEqual(classify_gate(True, False, False), "FAIL")

    def test_pass_insufficient_power_branch(self):
        self.assertEqual(classify_gate(True, True, False),
                         "PASS_INSUFFICIENT_POWER")
        self.assertEqual(classify_gate(True, True, True), "PASS")
        self.assertEqual(classify_gate(True, True, None), "PASS")

    def test_aggregate_precedence(self):
        self.assertEqual(aggregate_verdict(["FAIL", "INSUFFICIENT"]), "FAIL")
        self.assertEqual(aggregate_verdict(["INSUFFICIENT", "PASS"]),
                         "INSUFFICIENT")
        self.assertEqual(
            aggregate_verdict(["PASS_INSUFFICIENT_POWER", "PASS"]),
            "PASS_INSUFFICIENT_POWER")
        self.assertEqual(aggregate_verdict(["PASS"]), "PASS")

    def test_keff_table_robust(self):
        """C1 TÜM noktalarda; C2 tüm yöntem-geçerli (gün-birim)
        noktalarda yetersiz güç. 4h uç noktası karar DIŞI işaretli."""
        t = keff_power_table()
        self.assertTrue(t["robust_C1_all_points"])
        self.assertTrue(t["robust_C2_method_valid_points"])
        for r in t["rows"]:
            self.assertLess(r["power_C1"], 0.50)
            if r["aggregation"] != "4h-invalid-unit":
                self.assertLess(r["power_C2"], 0.50)
        # 4h uç noktası dürüstçe raporlanır (eşik aşımı itirafı)
        invalid = [r for r in t["rows"]
                   if r["aggregation"] == "4h-invalid-unit"]
        self.assertEqual(len(invalid), 1)
        self.assertGreater(invalid[0]["power_C2"], 0.50)


if __name__ == "__main__":
    unittest.main()
