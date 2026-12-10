"""GÖREV 2026-12-10 (P1, Aşama 5) — ÜÇLÜ YÖN KAPISI SİNYAL TESTLERİ.

Talimat 9.1 (16 madde) — canary_tf_gate.evaluate_triple_direction saf
karar noktası üzerinde. Kural (talimat §5): 15m+1h+4h üçü de aynı karar
döngüsünde aynı yönü söylemeden İŞLEM YOK; 2/3 çoğunluk KESİNLİKLE yok;
puan yüksekliği yön uyuşmazlığını geçersiz kılamaz.

Tüm senaryolar saf fonksiyon üzerindedir — ağ YOK, DB YOK, emir YOK.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_tf_gate import (  # noqa: E402
    evaluate_triple_direction, make_tf_evidence, verdict_block_summary,
    INTERVAL_MS, TF_15M, TF_1H, TF_4H, TF_STALE_FACTOR,
    DEFAULT_MAX_CYCLE_AGE_MS,
    TFG_MISSING_TF, TFG_CYCLE_MISMATCH, TFG_CUTOFF_MISMATCH,
    TFG_STALE_CYCLE, TFG_FUTURE_CUTOFF, TFG_SIGNAL_ERROR, TFG_NEUTRAL,
    TFG_UNCLOSED_BAR, TFG_STALE_BAR, TFG_MALFORMED_BAR, TFG_GAP,
    TFG_LOOKAHEAD, TFG_DIRECTION_MISMATCH, TFG_QUALITY_BELOW_MIN,
    TF_DIRECTION_LONG, TF_DIRECTION_SHORT)

NOW = 1_800_000_000_000
CUTOFF = NOW - 60_000            # kanıt toplama anı: 60 sn önce
CYCLE = "SC42"
SYM = "ETHUSDT"


def ev(tf, direction, close_offset_ms=1_000, **kw):
    """Geçerli TF kanıdı: son TAMAMLANMIŞ mum cutoff'tan hemen önce
    kapanmış, iyi biçimli, taze, seri süreklilik kanıtlı."""
    close_ts = CUTOFF - close_offset_ms
    defaults = dict(quality=80.0, signal_ts=CUTOFF, error=None,
                    series_continuous=True,
                    decision_cycle_id=CYCLE, decision_cutoff=CUTOFF)
    defaults.update(kw)
    return make_tf_evidence(tf, direction, close_ts - INTERVAL_MS[tf],
                            close_ts, **defaults)


def triple(d15, d1h, d4h, **kw):
    return {TF_15M: ev(TF_15M, d15, **kw),
            TF_1H: ev(TF_1H, d1h, **kw),
            TF_4H: ev(TF_4H, d4h, **kw)}


def run(evidence=None, direction=TF_DIRECTION_LONG, **kw):
    defaults = dict(evidence_by_tf=evidence if evidence is not None
                    else triple(1, 1, 1),
                    symbol=SYM, direction=direction, now_ms=NOW,
                    decision_cycle_id=CYCLE, decision_cutoff=CUTOFF)
    defaults.update(kw)
    return evaluate_triple_direction(**defaults)


class TripleDirectionSignalTests(unittest.TestCase):
    """Talimat 9.1 — 16 zorunlu sinyal senaryosu."""

    def assert_ret(self, v, code=None, tf=None):
        self.assertFalse(v["ok"], f"RET bekleniyordu: {v}")
        self.assertTrue(v["reasons"], "ret nedeni boş olamaz")
        if code:
            joined = " | ".join(v["reasons"])
            self.assertIn(code, joined)
            if tf:
                self.assertIn(tf, joined)

    # 1-2: TAM UYUM
    def test_01_lll_long_aday(self):
        v = run(triple(1, 1, 1), direction=TF_DIRECTION_LONG)
        self.assertTrue(v["ok"])
        self.assertEqual(v["reasons"], [])
        # denetim kaydı: §5.5 kanıt zinciri
        a = v["audit"]
        self.assertEqual(a["symbol"], SYM)
        self.assertEqual(a["decision_cycle_id"], CYCLE)
        self.assertEqual(a["decision_cutoff"], CUTOFF)
        for tf in (TF_15M, TF_1H, TF_4H):
            self.assertIn(tf, a["tf"])
            self.assertEqual(a["tf"][tf]["direction"], 1)
            self.assertIsNotNone(a["tf"][tf]["bar_close_ts"])

    def test_02_sss_short_aday(self):
        v = run(triple(-1, -1, -1), direction=TF_DIRECTION_SHORT)
        self.assertTrue(v["ok"])

    # 3-5: yön karışımı → RET (2/3 çoğunluk YOK)
    def test_03_sll_ret(self):
        self.assert_ret(run(triple(-1, 1, 1)), TFG_DIRECTION_MISMATCH)

    def test_04_lsl_ret(self):
        self.assert_ret(run(triple(1, -1, 1)), TFG_DIRECTION_MISMATCH)

    def test_05_lls_ret(self):
        self.assert_ret(run(triple(1, 1, -1)), TFG_DIRECTION_MISMATCH)

    def test_05b_puan_yuksekligi_yonu_kurtaramaz(self):
        """Kalite 100 + tek TF ters → yine RET (puan yön uyusuzluğunu
        geçersiz kılamaz — talimat §5.3)."""
        evidence = triple(1, 1, -1)
        evidence[TF_4H]["quality"] = 100.0
        self.assert_ret(run(evidence), TFG_DIRECTION_MISMATCH)

    # 6-7: NEUTRAL / NO_SIGNAL → RET
    def test_06_ssn_ret(self):
        self.assert_ret(run(triple(-1, -1, 0), direction=TF_DIRECTION_SHORT),
                        TFG_NEUTRAL, tf=TF_4H)

    def test_07_ll_no_signal_ret(self):
        self.assert_ret(run(triple(1, 0, 1)), TFG_NEUTRAL, tf=TF_1H)

    # 8: herhangi INVALID → RET
    def test_08_invalid_yon_ret(self):
        self.assert_ret(run(triple(1, 2, 1)), TFG_NEUTRAL, tf=TF_1H)

    # 9: eksik 4h → RET
    def test_09_eksik_4h_ret(self):
        evidence = triple(1, 1, 1)
        del evidence[TF_4H]
        self.assert_ret(run(evidence), TFG_MISSING_TF, tf=TF_4H)

    # 10: stale 1h → RET
    def test_10_stale_1h_ret(self):
        evidence = triple(1, 1, 1)
        stale_close = NOW - (TF_STALE_FACTOR * INTERVAL_MS[TF_1H] + 60_000)
        evidence[TF_1H]["bar_close_ts"] = stale_close
        evidence[TF_1H]["bar_open_ts"] = stale_close - INTERVAL_MS[TF_1H]
        self.assert_ret(run(evidence), TFG_STALE_BAR, tf=TF_1H)

    # 11: kapanmamış mum → RET
    def test_11_kapanmamis_mum_ret(self):
        evidence = triple(1, 1, 1)
        future = NOW + 60_000
        evidence[TF_15M]["bar_close_ts"] = future
        evidence[TF_15M]["bar_open_ts"] = future - INTERVAL_MS[TF_15M]
        self.assert_ret(run(evidence), TFG_UNCLOSED_BAR, tf=TF_15M)

    # 12: mum gap'i / seri süreklilik kanıtı yok → RET
    def test_12_mum_gapi_ret(self):
        evidence = triple(1, 1, 1)
        evidence[TF_4H]["series_continuous"] = False
        self.assert_ret(run(evidence), TFG_GAP, tf=TF_4H)

    def test_12b_seri_kanitsiz_ret(self):
        """series_continuous=None → kanıt YOK → fail-closed RED."""
        evidence = triple(1, 1, 1)
        evidence[TF_15M]["series_continuous"] = None
        self.assert_ret(run(evidence), TFG_GAP, tf=TF_15M)

    # 13: farklı decision_cycle_id → RET
    def test_13_farkli_cycle_ret(self):
        evidence = triple(1, 1, 1)
        evidence[TF_1H]["decision_cycle_id"] = "SC41"
        self.assert_ret(run(evidence), TFG_CYCLE_MISMATCH, tf=TF_1H)

    # 14: eski sinyal taşıması (cutoff çok yaşlı) → RET
    def test_14_eski_sinyal_tasimasi_ret(self):
        self.assert_ret(run(decision_cutoff=NOW - DEFAULT_MAX_CYCLE_AGE_MS
                            - 60_000), TFG_STALE_CYCLE)

    def test_14b_farkli_cutoff_ret(self):
        evidence = triple(1, 1, 1)
        evidence[TF_4H]["decision_cutoff"] = CUTOFF - 1
        self.assert_ret(run(evidence), TFG_CUTOFF_MISMATCH, tf=TF_4H)

    # 15: indikatör hatası → RET
    def test_15_indikator_hatasi_ret(self):
        evidence = triple(1, 1, 1)
        evidence[TF_15M]["error"] = "INDICATOR_ERROR"
        self.assert_ret(run(evidence), TFG_SIGNAL_ERROR, tf=TF_15M)

    # 16: strateji hatası → RET
    def test_16_strateji_hatasi_ret(self):
        evidence = triple(1, 1, 1)
        evidence[TF_1H]["error"] = "STRATEGY_ERROR"
        self.assert_ret(run(evidence), TFG_SIGNAL_ERROR, tf=TF_1H)


class TripleDirectionContractTests(unittest.TestCase):
    """Sözleşme kenarları — look-ahead, bozuk mum, gelecek cutoff,
    kalite tabanı, özet yardımcıları."""

    def test_lookahead_mum_ret(self):
        """Cutoff SONRASI kapanan mum → look-ahead RED (§5.4)."""
        evidence = triple(1, 1, 1)
        evidence[TF_4H]["bar_close_ts"] = NOW - 30_000   # cutoff'tan sonra
        evidence[TF_4H]["bar_open_ts"] = NOW - 30_000 - INTERVAL_MS[TF_4H]
        v = run(evidence)
        self.assertFalse(v["ok"])
        self.assertIn(TFG_LOOKAHEAD, " | ".join(v["reasons"]))

    def test_gelecek_cutoff_ret(self):
        v = run(decision_cutoff=NOW + 60_000)
        self.assertFalse(v["ok"])
        self.assertIn(TFG_FUTURE_CUTOFF, " | ".join(v["reasons"]))

    def test_bozuk_mum_ret(self):
        """open + aralık ≠ close → mum süresi bozuk."""
        evidence = triple(1, 1, 1)
        evidence[TF_15M]["bar_open_ts"] = \
            evidence[TF_15M]["bar_close_ts"] - INTERVAL_MS[TF_15M] - 1
        v = run(evidence)
        self.assertFalse(v["ok"])
        self.assertIn(TFG_MALFORMED_BAR, " | ".join(v["reasons"]))

    def test_kalite_tabani_ret(self):
        """Taban bağlandıysa altındaki TF ret (taban Aşama 6'da
        kalibre edilir — mekanizma burada doğrulanır)."""
        v = run(triple(1, 1, 1),
                min_quality_by_tf={TF_15M: 90.0, TF_1H: 90.0, TF_4H: 90.0})
        self.assertFalse(v["ok"])
        self.assertIn(TFG_QUALITY_BELOW_MIN, " | ".join(v["reasons"]))

    def test_kalite_tabani_yoksa_tam_yeter(self):
        """Taban yokken (Aşama 5 varsayılanı) kalite ret ÜRETMEZ —
        taban Aşama 6'nın kalibre edilmiş kararı."""
        evidence = triple(1, 1, 1)
        for tf in evidence:
            evidence[tf]["quality"] = 1.0
        self.assertTrue(run(evidence)["ok"])

    def test_cycle_kimligi_yok_ret(self):
        v = run(decision_cycle_id=None)
        self.assertFalse(v["ok"])

    def test_ozet_yardimcilari(self):
        self.assertIn("üçlü uyum TAM",
                      verdict_block_summary(run(triple(1, 1, 1))))
        ret = run(triple(1, 1, -1))
        self.assertIn("TF kapısı RED", verdict_block_summary(ret))
        self.assertIn("TF kapısı: değerlendirme YOK",
                      verdict_block_summary(None))


if __name__ == "__main__":
    unittest.main()
