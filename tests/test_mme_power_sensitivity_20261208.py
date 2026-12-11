"""tests/test_mme_power_sensitivity_20261208.py — TALİMAT F §4: MME ve
Test B gücü duyarlılık birim testleri.

Neden bu test var: (a) donmuş formülün A2.1/testb_power JSON ile BİREBİR
replikasyonunu, (b) C2 / 0,5×C2 / δ=μ_alt−MME ayrımlarının, (c) kesin
σ/δ/güç iddiası ÜRETİLMEDİĞİNİ ve operatör-alıntısı değerlerin eşik olarak
KULLANILMADIĞINI kanıtlar (talimat §4).

Sentetik veri — ağ/gerçek borsa YOK; deterministik.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_research.random_entry.mme_power_sensitivity_20261208 import (  # noqa: E402
    C2_ALT_50PCT,
    C2_PT,
    DEFAULT_BENCH,
    DEFAULT_MU_ALT,
    DEFAULT_POWER,
    DEFAULT_VARIANCE,
    H_PT_BTC,
    H_PT_ETH,
    N_PILOT,
    SIGMA_OLD_FROZEN,
    build_models,
    delta_scenarios,
    main,
    normal_cdf,
    power_first_step,
    power_grid,
    required_n_cluster,
    required_n_grid,
    sd_cluster,
    sd_eff,
    sigma_scenarios,
    verify_against_frozen_power,
)

# ---- CI-hermetiklik (CI run 48746234421 RED, 2026-12-11) --------------------
# Aşağıdaki donmuş-girdi testleri OPERATÖR LOKALİNDEKİ araştırma
# artefaktlarını okur (repo dışı: ~/canary-realdata-20261205/...).
# Artefakt yoksa (örn. GitHub runner) bu testler SKIPPED raporlanır —
# sahte veriyle PASS ÜRETİLMEZ. Bu skip'ler araştırma/OOS kanıtının
# YERİNE GEÇMEZ: kanıt yalnızca artefaktın mevcut olduğu makinede,
# gerçek dosyalarla koşulan testtir.
_FROZEN_INPUTS_OK = all(os.path.exists(p) for p in
                        (DEFAULT_BENCH, DEFAULT_MU_ALT, DEFAULT_VARIANCE))
_FROZEN_POWER_OK = os.path.exists(DEFAULT_POWER)
_SKIP_FROZEN_INPUTS = (
    "araştırma artefaktı bu makinede yok (~/.canary-realdata-20261205/..."
    "pipeline_full donmuş girdiler) — SKIPPED; OOS/araştırma kanıtının "
    "yerine GEÇMEZ")
_SKIP_FROZEN_POWER = (
    "araştırma artefaktı bu makinede yok (testb_power_realistic_20261207"
    ".json) — SKIPPED; OOS/araştırma kanıtının yerine GEÇMEZ")


class TestFrozenFormula(unittest.TestCase):
    """A2.1 donmuş formül replikasyonu."""

    def test_sd_102_34_matches_a21(self):
        self.assertAlmostEqual(sd_cluster(102, 34, 16.737), 1.8902,
                               delta=5e-4)

    def test_power_matches_testb_frozen_values(self):
        sd = sd_cluster(102, 34, SIGMA_OLD_FROZEN)
        # testb_power_realistic_20261207.json yerleşik satırları
        self.assertAlmostEqual(power_first_step(0.3023, sd), 0.0187,
                               delta=1e-3)
        self.assertAlmostEqual(power_first_step(0.4887, sd), 0.0237,
                               delta=1e-3)
        self.assertAlmostEqual(power_first_step(5.0, sd), 0.6568,
                               delta=1e-3)

    def test_power_zero_delta_below_half(self):
        sd = sd_cluster(102, 34, SIGMA_OLD_FROZEN)
        self.assertLess(power_first_step(0.0, sd), 0.5)

    def test_normal_cdf_known(self):
        self.assertAlmostEqual(normal_cdf(0.0), 0.5, places=9)
        self.assertAlmostEqual(normal_cdf(1.959964), 0.975, places=4)

    def test_sd_eff_less_than_cluster_at_same_sigma(self):
        # n_eff < n → model B sd'si donmuş formülün n=268 hâlinden büyük
        self.assertGreater(sd_eff(145.0, 16.737),
                           sd_cluster(268, 226, 16.737))

    def test_sd_eff_decreases_with_n_eff(self):
        self.assertGreater(sd_eff(145.0, 68.05), sd_eff(155.3, 68.05))

    def test_required_n_scales_inverse_delta_squared(self):
        a = required_n_cluster(145.0, 268, 16.737, 0.4887)
        b = required_n_cluster(145.0, 268, 16.737, 0.4887 * 2)
        self.assertAlmostEqual(a / b, 4.0, places=6)

    def test_required_n_scales_with_sigma_squared(self):
        a = required_n_cluster(145.0, 268, 4.27, 0.4887)
        b = required_n_cluster(145.0, 268, 4.27 * 3, 0.4887)
        self.assertAlmostEqual(b / a, 9.0, places=6)

    def test_required_n_none_for_nonpositive_delta(self):
        self.assertIsNone(required_n_cluster(145.0, 268, 16.737, 0.0))


class TestComponentSeparation(unittest.TestCase):
    """C2 / 0,5×C2 / δ ayrımları (talimat §4)."""

    def test_sm_is_half_c2(self):
        self.assertAlmostEqual(0.5 * C2_PT, 0.2444, places=4)

    def test_c2_and_alternative_are_distinct(self):
        self.assertNotEqual(C2_PT, C2_ALT_50PCT)
        self.assertAlmostEqual(C2_ALT_50PCT / C2_PT, 0.3095, places=3)

    def test_btc_eth_hurdles_distinct(self):
        self.assertNotEqual(H_PT_BTC, H_PT_ETH)
        self.assertGreater(H_PT_ETH, H_PT_BTC)

    def test_delta_scenarios_are_components_not_delta(self):
        for d in delta_scenarios():
            self.assertNotIn("delta_equals", d["scenario"])
            self.assertIn("δ DEĞİLDİR", d["label"])


@unittest.skipUnless(_FROZEN_INPUTS_OK, _SKIP_FROZEN_INPUTS)
class TestNoAdoptionGuards(unittest.TestCase):
    """Çıktıda benimseme / kesin iddia ÜRETİLMEDİĞİ (donmuş girdilerle
    tam koşum — artefakt yerel değilse SKIPPED, sahte veri YOK)."""

    def _doc(self):
        # gerçek donmuş girdilerle tam koşum (salt-oku)
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "sens.json")
            rc = main(["--out", out])
            self.assertEqual(rc, 0)
            with open(out, encoding="utf-8") as fh:
                return json.load(fh)

    def test_labels_declare_no_adoption(self):
        doc = self._doc()
        self.assertEqual(doc["labels"]["adoption"], "NONE")
        self.assertIn("UNRESOLVED", doc["labels"]["mme_value"])
        self.assertIn("UNRESOLVED", doc["labels"]["delta_value"])

    def test_operator_quoted_values_not_in_grids(self):
        doc = self._doc()
        quoted = doc["operator_quoted_values_NOT_ADOPTED"]
        rows = doc["power_sensitivity_CONDITIONAL"]["rows"]
        # alıntı değeri (1,89335) hiçbir δ / σ / sd hücresinde YOK
        delta_vals = {d["delta_pct"] for d in delta_scenarios()}
        self.assertNotIn(quoted["quoted_1_89335_pct_per_trade"]["value"],
                         delta_vals)
        self.assertNotIn(1.89335, {r["sigma_pct"] for r in rows})
        self.assertNotIn(1.89335, {r["sd_pct"] for r in rows})
        for q in quoted.values():
            self.assertIn("KULLANILMAZ", q["use"])

    def test_power_rows_all_conditional_keys(self):
        doc = self._doc()
        rows = doc["power_sensitivity_CONDITIONAL"]["rows"]
        self.assertTrue(rows)
        for r in rows:
            self.assertIn("power_first_step_CONDITIONAL", r)
            self.assertIsNotNone(r["power_first_step_CONDITIONAL"])
        # ızgara boyutu: 5 model × 3 σ × 3 δ
        self.assertEqual(len(rows), 45)

    def test_required_n_rows_note_conditional(self):
        doc = self._doc()
        for r in doc["required_n_for_power_080_CONDITIONAL"]["rows"]:
            self.assertIn("KOŞULLU", r["note"])

    def test_verification_birebir_present(self):
        doc = self._doc()
        v = doc["verification_birebir"]
        self.assertEqual(v["sd_102_34"], 1.8902)
        self.assertEqual(len(v["checks"]), 3)
        self.assertIn("BIREBIR", v["status"])

    def test_sample_size_context_sealed_holdout(self):
        doc = self._doc()
        ctx = doc["required_n_for_power_080_CONDITIONAL"][
            "sample_size_context"]
        self.assertEqual(ctx["n_closed_trade_outcomes"], N_PILOT)
        self.assertIn("MÜHÜRLÜ", ctx["holdout"])


class TestGrids(unittest.TestCase):
    """Izgara hesapları tutarlılık."""

    def test_power_grid_shape_and_monotonicity(self):
        models = [
            {"model": "B_NW_EFF_K10", "kind": "eff", "n_eff": 145.0,
             "note": ""},
        ]
        sigmas = sigma_scenarios(68.05, 4.27)
        deltas = delta_scenarios()
        rows = power_grid(models, sigmas, deltas)
        self.assertEqual(len(rows), 9)
        by = {(r["sigma_scenario"], r["delta_scenario"]): r for r in rows}
        # aynı δ'de güç σ arttıkça AZALIR
        p_mad = by[("SIGMA_YENI_MAD", "ETH_HURDLE_PT")][
            "power_first_step_CONDITIONAL"]
        p_s = by[("SIGMA_YENI_S", "ETH_HURDLE_PT")][
            "power_first_step_CONDITIONAL"]
        self.assertLess(p_s, p_mad)

    def test_required_n_grid_shape(self):
        sigmas = sigma_scenarios(68.05, 4.27)
        rows = required_n_grid(sigmas, delta_scenarios(),
                               {"K10": 145.0})
        self.assertEqual(len(rows), 9)
        for r in rows:
            self.assertGreater(r["n_required CONDITIONAL"], 0)

    def test_build_models_contains_frozen_and_eff(self):
        models = build_models({"K5": 155.3, "K10": 145.0, "K20": 151.8})
        names = [m["model"] for m in models]
        self.assertIn("A_YERLESIK_KUME", names)
        self.assertIn("B_NW_EFF_K10", names)
        self.assertEqual(len(models), 5)


class TestFrozenInputGates(unittest.TestCase):
    """Kapı (gate) davranışı — bozuk girdi fail-closed."""

    @unittest.skipUnless(_FROZEN_INPUTS_OK, _SKIP_FROZEN_INPUTS)
    def test_gate_fails_on_wrong_c1(self):
        # birebir kapı: C1 değişmişse ABORT (SystemExit)
        import canary_research.random_entry. \
            mme_power_sensitivity_20261208 as mod
        old = mod.C1_BENCHMARK
        try:
            mod.C1_BENCHMARK = 0.9999
            with self.assertRaises(SystemExit):
                mod.load_frozen_inputs(mod.DEFAULT_BENCH, mod.DEFAULT_MU_ALT,
                                       mod.DEFAULT_VARIANCE)
        finally:
            mod.C1_BENCHMARK = old

    @unittest.skipUnless(_FROZEN_POWER_OK, _SKIP_FROZEN_POWER)
    def test_verify_against_frozen_power_runs(self):
        v = verify_against_frozen_power(
            os.path.expanduser(
                "~/canary-realdata-20261205/pipeline_full/"
                "testb_power_realistic_20261207.json"))
        self.assertEqual(v["sd_102_34"], 1.8902)


if __name__ == "__main__":
    unittest.main()
