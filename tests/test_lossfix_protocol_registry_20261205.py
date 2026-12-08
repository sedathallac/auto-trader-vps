"""K1+K2+K3 protokol amendment'ı + deneme registry tutarlılığı
(zarar kök-nedenleri düzeltmesi, 2026-12-05; plan §3/§4/§6).

Kapsam:
  - registry T001–T014: 14 satır, sıralı/benzersiz kimlikler; T009–T014
    (V0/V4/V5 × LONG/SHORT) VALIDATION_PARTIAL, pencere 12000..14868
  - amendment A1 n_trials_eff=14 ↔ registry satır sayısı EŞİTLİĞİ
  - amendment zorunlu alanları (etiket/pencere/takvim/çakışma beyanı/
    yasak pencere/K1/K2 eşikleri/σ_bar OPERATOR-PENDING/kapılar değişmez/
    H6-H8 hipotezleri/donmuş parametreler)
  - KOD ↔ PROTOKOL sabit eşitliği (kaynağın kaynağı tek: dosyada donuk)
  - pipeline._n_trials_eff kaynak önceliği + fallback davranışı
  - freeze log: son satır sha256'sı güncel protokol dosyasıyla EŞ
  - VariantOverride V4/V5 kaydet-geri-yükle + bilinmeyen varyant reddi

Ağ YOK; canlı DB YOK. Yalnız depo içi dosyalar.
"""
import csv
import hashlib
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_intelligence.pipeline import VariantOverride, _n_trials_eff  # noqa: E402
import brain_replay  # noqa: E402
import canary_brain  # noqa: E402
import canary_brain_sizing  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOL_PATH = os.path.join(REPO, "research_intelligence",
                             "research_protocol_20261203.json")
REGISTRY_PATH = os.path.join(REPO, "research_intelligence",
                             "trial_registry.csv")
FREEZE_LOG_PATH = os.path.join(REPO, "research_intelligence",
                               "protocol_freeze_log.txt")


def _load_protocol():
    with open(PROTOCOL_PATH, "rb") as f:
        raw = f.read()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def _load_registry():
    with open(REGISTRY_PATH, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


class TrialRegistryTests(unittest.TestCase):

    def test_rows_and_ids(self):
        rows = _load_registry()
        self.assertEqual(len(rows), 14)          # T001–T014
        ids = [r["trial_id"] for r in rows]
        self.assertEqual(ids, [f"T{i:03d}" for i in range(1, 15)])
        self.assertEqual(len(set(ids)), len(ids))    # benzersiz
        for r in rows:
            self.assertEqual(r["status"], "REGISTERED")
            self.assertIn(r["direction"], ("LONG", "SHORT"))

    def test_new_rows_lossfix_fields(self):
        """T009–T014: V0/V4/V5 × LONG/SHORT tam 2×3 ızgarası,
        VALIDATION_PARTIAL, pencere 12000..14868."""
        rows = [r for r in _load_registry()
                if int(r["trial_id"][1:]) >= 9]
        self.assertEqual(len(rows), 6)
        got = {(r["strategy_variant"], r["direction"]) for r in rows}
        want = {(v, d) for v in ("V0_PROD_L180", "V4_INTRABAR_ONLY",
                                 "V5_FILTERS_ONLY")
                for d in ("LONG", "SHORT")}
        self.assertEqual(got, want)
        for r in rows:
            self.assertEqual(r["class"], "VALIDATION_PARTIAL")
            self.assertEqual(r["data_window"], "12000..14868")
        # T009/T010 (V0) tam düzeltme setini taşır; V4 yalnız K3;
        # V5 yalnız K1+K2 — feature_set ayrımı kayıtlı
        fs = {r["strategy_variant"]: r["feature_set"] for r in rows}
        self.assertIn("EXH_VOLCAP+INTRABAR_SL", fs["V0_PROD_L180"])
        self.assertIn("INTRABAR_SL", fs["V4_INTRABAR_ONLY"])
        self.assertNotIn("INTRABAR_SL", fs["V5_FILTERS_ONLY"])
        self.assertIn("EXH_VOLCAP", fs["V5_FILTERS_ONLY"])


class AmendmentTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.protocol, cls.protocol_sha = _load_protocol()
        cls.amd = cls.protocol["amendments"][0]

    def test_amendment_identity(self):
        self.assertEqual(self.amd["amendment_id"],
                         "A1_LOSS_ROOT_CAUSE_FIX_20261205")
        self.assertEqual(len(self.protocol["amendments"]), 1)

    def test_n_trials_eff_matches_registry(self):
        """Aile büyüklüğü TEK kaynaktan: amendment = registry satır sayısı."""
        n_registry = len(_load_registry())
        self.assertEqual(self.amd["n_trials_eff"], 14)
        self.assertEqual(self.amd["n_trials_eff"], n_registry)

    def test_validation_label_window_calendar(self):
        self.assertEqual(self.amd["validation_label"], "VALIDATION_PARTIAL")
        self.assertEqual(self.amd["validation_window_bars"], [12000, 14868])
        self.assertEqual(self.amd["seen_window_forbidden"], [14868, 15868])
        cal = self.amd["validation_calendar_utc"]
        self.assertIn("2025-02-28 16:00 UTC", cal)   # grid 12000
        self.assertIn("2026-06-21 16:00 UTC", cal)   # grid 14868
        # takvim çakışması AÇIKÇA beyanlı (niteliksiz UNSEEN yok)
        disclosure = self.amd["validation_overlap_disclosure"]
        self.assertIsInstance(disclosure, str)
        self.assertIn("BLOK32", disclosure)
        self.assertIn("cakisir", disclosure)

    def test_thresholds_and_sigma_bar(self):
        k1 = self.amd["k1_threshold"]
        self.assertEqual(k1["value"], 2.0642)
        self.assertEqual(k1["code"], "BR_MOMENTUM_EXHAUSTED")
        self.assertIn("2.0642096729535884", k1["provenance"])
        k2 = self.amd["k2_threshold"]
        self.assertEqual(k2["value"], 1.8014)
        self.assertEqual(k2["code"], "BR_VOL_TOO_HIGH")
        self.assertIn("1.8014319843610167", k2["provenance"])
        # σ_bar tavanı ÖNERİ olarak kalır — operatör onayı BEKLİYOR
        sb = self.amd["sigma_bar_ceiling"]
        self.assertIn("OPERATOR", sb.upper())
        self.assertIn("UYGULANMADI", sb.upper())

    def test_gates_unchanged_and_hypotheses(self):
        self.assertTrue(self.amd["gates_unchanged"])
        self.assertEqual(len(self.amd["gates"]), 5)
        ids = [h["id"] for h in self.amd["new_hypotheses"]]
        self.assertEqual(ids, ["H6_K1_EXHAUSTION", "H7_K2_VOLCAP",
                               "H8_K3_INTRABAR"])
        for h in self.amd["new_hypotheses"]:
            self.assertEqual(h["alpha"], 0.05)

    def test_frozen_parameters(self):
        fp = self.amd["frozen_parameters"]
        self.assertEqual(fp["k1_max_abs_mom_t"], 2.0642)
        self.assertEqual(fp["k2_max_vol_reg"], 1.8014)
        self.assertTrue(fp["k3_intrabar_sl_enabled"])
        self.assertEqual(fp["stop_sigma_mult"], 2.0)
        self.assertEqual(fp["window_bars"], [12000, 14868])
        self.assertEqual(fp["variants_fixed_run"],
                         ["V0_PROD_L180", "V4_INTRABAR_ONLY",
                          "V5_FILTERS_ONLY"])


class CodeProtocolConsistencyTests(unittest.TestCase):
    """KOD sabitleri ↔ protokol donmuş parametreleri — tek kaynak dosya."""

    @classmethod
    def setUpClass(cls):
        cls.protocol, _ = _load_protocol()
        cls.fp = cls.protocol["amendments"][0]["frozen_parameters"]

    def test_constants_match_frozen_parameters(self):
        self.assertEqual(canary_brain.MOMENTUM_EXHAUSTION_MAX_MOM_T,
                         self.fp["k1_max_abs_mom_t"])
        self.assertEqual(canary_brain.VOLATILITY_CEILING_MAX_VOL_REG,
                         self.fp["k2_max_vol_reg"])
        self.assertEqual(brain_replay.INTRABAR_SL_ENABLED,
                         self.fp["k3_intrabar_sl_enabled"])
        self.assertEqual(canary_brain_sizing.DEFAULT_STOP_SIGMA_MULT,
                         self.fp["stop_sigma_mult"])


class NTrialsEffTests(unittest.TestCase):
    """pipeline._n_trials_eff — kaynak önceliği (plan §3)."""

    def test_amendment_wins_over_in_run(self):
        protocol, _ = _load_protocol()
        self.assertEqual(_n_trials_eff(protocol, 3), 14)

    def test_fallback_when_missing(self):
        self.assertEqual(_n_trials_eff({}, 5), 5)
        self.assertEqual(_n_trials_eff({"amendments": []}, 7), 7)
        self.assertEqual(_n_trials_eff({"amendments": None}, 4), 4)

    def test_invalid_values_fall_back(self):
        # int DEĞİL / <=0 → alan yok sayılır (uydurma/yuvarlama YOK)
        self.assertEqual(
            _n_trials_eff({"amendments": [{"n_trials_eff": "14"}]}, 4), 4)
        self.assertEqual(
            _n_trials_eff({"amendments": [{"n_trials_eff": 0}]}, 6), 6)
        self.assertEqual(
            _n_trials_eff({"amendments": [{"n_trials_eff": None}]}, 2), 2)

    def test_floor_one(self):
        self.assertEqual(_n_trials_eff({}, 0), 1)


class FreezeLogTests(unittest.TestCase):

    def test_last_line_matches_current_hash(self):
        with open(FREEZE_LOG_PATH, encoding="utf-8") as f:
            lines = [ln.rstrip("\n") for ln in f if ln.strip()]
        self.assertEqual(len(lines), 2)        # FROZEN + AMENDED (append-only)
        _, protocol_sha = _load_protocol()
        last = lines[-1].split("\t")
        self.assertEqual(len(last), 5)
        self.assertIn("A1_LOSS_ROOT_CAUSE_FIX_20261205", last[1])
        self.assertEqual(last[2], protocol_sha)
        self.assertIn("AMENDED", last[4])
        # ilk satır özgün dondurma kaydı (Task 12)
        first = lines[0].split("\t")
        self.assertIn("FROZEN", first[4])
        self.assertNotEqual(first[2], protocol_sha)


class VariantOverrideTests(unittest.TestCase):
    """V4/V5 — çalışma-zamanı geçersiz kılma + try/finally geri yükleme."""

    def _saved(self):
        return (canary_brain.MOMENTUM_EXHAUSTION_MAX_MOM_T,
                canary_brain.VOLATILITY_CEILING_MAX_VOL_REG,
                brain_replay.INTRABAR_SL_ENABLED)

    def test_v4_disables_k1_k2_only(self):
        before = self._saved()
        with VariantOverride(REPO, "V4_INTRABAR_ONLY"):
            self.assertIsNone(canary_brain.MOMENTUM_EXHAUSTION_MAX_MOM_T)
            self.assertIsNone(canary_brain.VOLATILITY_CEILING_MAX_VOL_REG)
            self.assertTrue(brain_replay.INTRABAR_SL_ENABLED)  # K3 AÇIK
        self.assertEqual(self._saved(), before)

    def test_v5_disables_intrabar_only(self):
        before = self._saved()
        with VariantOverride(REPO, "V5_FILTERS_ONLY"):
            self.assertFalse(brain_replay.INTRABAR_SL_ENABLED)
            self.assertEqual(canary_brain.MOMENTUM_EXHAUSTION_MAX_MOM_T,
                             2.0642)                    # K1 AÇIK
            self.assertEqual(canary_brain.VOLATILITY_CEILING_MAX_VOL_REG,
                             1.8014)                    # K2 AÇIK
        self.assertEqual(self._saved(), before)

    def test_v0_prod_no_override(self):
        before = self._saved()
        with VariantOverride(REPO, "V0_PROD_L180"):
            self.assertEqual(self._saved(), before)
        self.assertEqual(self._saved(), before)

    def test_unknown_variant_rejected(self):
        with self.assertRaises(ValueError):
            with VariantOverride(REPO, "V9_NONSENSE"):
                pass

    def test_restore_on_exception(self):
        """try/finally kanıtı: gövde içi hata sabitleri BOZUK BIRAKMAZ."""
        before = self._saved()
        with self.assertRaises(RuntimeError):
            with VariantOverride(REPO, "V4_INTRABAR_ONLY"):
                raise RuntimeError("kasıtlı hata")
        self.assertEqual(self._saved(), before)


if __name__ == "__main__":
    unittest.main()
