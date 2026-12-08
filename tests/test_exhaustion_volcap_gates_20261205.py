"""K1+K2 sert kapıları — momentum tükenmesi + volatilite rejim tavanı
(zarar kök-nedenleri düzeltmesi, 2026-12-05).

Kapsam (plan §2/§5 test listesi):
  - K1: |mom_t| > 2.0642 → RED; SINIR DEĞERİ 2.0642 geçer (katı >);
    altı → CANDIDATE; LONG/SHORT simetrik; reddedilen kayıt metriği taşır
  - K2: vol_reg > 1.8014 → RED; sınır değeri geçer
  - fail-closed: metrik None → kapı değerlendirilemez (uydurulmaz)
  - eşik None (V4 varyantı) → kapı kapalı
  - _BR_CATEGORY eşlemesi (gölge kategorizasyon)
  - σ_bar mutlak tavanı ONAYSIZ — HİÇBİR kod yolunda etkin DEĞİL
  - MODEL_VERSION v1.1 etiketi

Ağ YOK; canlı DB YOK; emir YOK. Bütün veri fixture.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain import (BrainScanner, gate_market_data,  # noqa: E402
                          DECISION_CANDIDATE, DECISION_REJECTED,
                          BR_MOMENTUM_EXHAUSTED, BR_VOL_TOO_HIGH,
                          MOMENTUM_EXHAUSTION_MAX_MOM_T,
                          VOLATILITY_CEILING_MAX_VOL_REG, MODEL_VERSION)
import canary_brain  # noqa: E402
from brain_shadow import classify_rejection  # noqa: E402

NOW = 1_792_000_000_000
TICKER_OK = {"symbol": "AAAUSDT", "lastPrice": "100.0",
             "quoteVolume": "50000000"}
BOOK_OK = {"symbol": "AAAUSDT", "bidPrice": "99.99", "askPrice": "100.01"}
PREMIUM_OK = {"symbol": "AAAUSDT", "markPrice": "100.0",
              "lastFundingRate": "0.0001", "time": NOW - 5_000}


def _gate(**kw):
    d = dict(symbol="AAAUSDT", ticker=TICKER_OK, book=BOOK_OK,
             premium=PREMIUM_OK, now_ms=NOW, max_age_ms=120_000,
             min_quote_volume_24h=5_000_000, max_spread_pct=0.10)
    d.update(kw)
    return gate_market_data(**d)


def _quality(score=90.0, theta=66.5, qpass=True, direction=1, mom_t=1.8,
             vol_reg=0.8):
    return {"symbol": "AAAUSDT", "direction": direction,
            "quality_score": score, "quality_threshold": theta,
            "quality_pass": qpass, "momentum_strength": mom_t,
            "trend_confirmation": 1.0, "volatility_context": vol_reg,
            "volume_confirmation": 1.5, "signal_reason": "test"}


def _scan(quality, direction=1, sigma_bar=0.012, momentum=0.2):
    sc = BrainScanner()
    return sc.evaluate("AAAUSDT", direction, cycle_id=1, now_ms=NOW,
                       gate=_gate(), quality=quality,
                       sigma_bar=sigma_bar, momentum=momentum,
                       warm=True, sizing=None)


class K1MomentumExhaustionTests(unittest.TestCase):

    def test_mom_t_above_threshold_rejected(self):
        rec = _scan(_quality(mom_t=2.5))
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertTrue(any(r.startswith(BR_MOMENTUM_EXHAUSTED)
                            for r in rec.rejection_reasons))

    def test_mom_t_at_boundary_passes_strict_gt(self):
        # katı >: eşik değeri KENDİSİ geçer (2.0642 > 2.0642 → False)
        rec = _scan(_quality(mom_t=MOMENTUM_EXHAUSTION_MAX_MOM_T))
        self.assertEqual(rec.decision, DECISION_CANDIDATE)
        self.assertFalse(any(r.startswith(BR_MOMENTUM_EXHAUSTED)
                             for r in rec.rejection_reasons))

    def test_mom_t_below_threshold_candidate(self):
        rec = _scan(_quality(mom_t=1.8))
        self.assertEqual(rec.decision, DECISION_CANDIDATE)

    def test_symmetric_short_side(self):
        # abs(mom_t): SHORT tarafı aynı mantıkla elenir
        rec = _scan(_quality(mom_t=-2.5, direction=-1, theta=66.0),
                    direction=-1)
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertTrue(any(r.startswith(BR_MOMENTUM_EXHAUSTED)
                            for r in rec.rejection_reasons))

    def test_rejected_record_carries_metric(self):
        # reddedilen kayıt |mom_t| değerini TAŞIR (yön-bazlı ayrıştırma
        # için — plan §5)
        rec = _scan(_quality(mom_t=2.5))
        self.assertEqual(rec.mom_t, 2.5)
        d = rec.to_dict()
        self.assertEqual(d["mom_t"], 2.5)

    def test_threshold_provenance_constant(self):
        # köken: canary_quality_refs.json mom_t[950] (TRAIN ≤2023 P95),
        # 4 onaya yuvarlanmış — sabit dosyada DONDURULDU
        self.assertEqual(MOMENTUM_EXHAUSTION_MAX_MOM_T, 2.0642)


class K2VolatilityCeilingTests(unittest.TestCase):

    def test_vol_reg_above_ceiling_rejected(self):
        rec = _scan(_quality(vol_reg=2.0))
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertTrue(any(r.startswith(BR_VOL_TOO_HIGH)
                            for r in rec.rejection_reasons))

    def test_vol_reg_at_boundary_passes(self):
        rec = _scan(_quality(vol_reg=VOLATILITY_CEILING_MAX_VOL_REG))
        self.assertEqual(rec.decision, DECISION_CANDIDATE)

    def test_vol_reg_below_candidate(self):
        rec = _scan(_quality(vol_reg=1.2))
        self.assertEqual(rec.decision, DECISION_CANDIDATE)

    def test_ceiling_constant_provenance(self):
        self.assertEqual(VOLATILITY_CEILING_MAX_VOL_REG, 1.8014)


class FailClosedAndOverrideTests(unittest.TestCase):

    def test_metric_none_no_rejection(self):
        # fail-closed: metrik hesaplanamadıysa kapı DEĞERLENDİRİLEMEZ —
        # değer uydurulmaz (kalite-None yolu zaten eler; burada kalite
        # VAR ama mom_t alanı yok)
        q = _quality()
        del q["momentum_strength"]
        rec = _scan(q)
        self.assertEqual(rec.decision, DECISION_CANDIDATE)
        q2 = _quality()
        del q2["volatility_context"]
        rec2 = _scan(q2)
        self.assertEqual(rec2.decision, DECISION_CANDIDATE)

    def test_threshold_none_disables_gate(self):
        # V4_INTRABAR_ONLY varyantı: eşik None → kapı kapalı (yalnız
        # araştırma süreci belleği; try/finally geri yüklenir)
        old = canary_brain.MOMENTUM_EXHAUSTION_MAX_MOM_T
        old2 = canary_brain.VOLATILITY_CEILING_MAX_VOL_REG
        try:
            canary_brain.MOMENTUM_EXHAUSTION_MAX_MOM_T = None
            canary_brain.VOLATILITY_CEILING_MAX_VOL_REG = None
            rec = _scan(_quality(mom_t=2.5, vol_reg=2.0))
            self.assertEqual(rec.decision, DECISION_CANDIDATE)
        finally:
            canary_brain.MOMENTUM_EXHAUSTION_MAX_MOM_T = old
            canary_brain.VOLATILITY_CEILING_MAX_VOL_REG = old2
        # geri yükleme doğrulandı
        self.assertEqual(canary_brain.MOMENTUM_EXHAUSTION_MAX_MOM_T, old)
        self.assertEqual(canary_brain.VOLATILITY_CEILING_MAX_VOL_REG, old2)

    def test_sigma_bar_ceiling_not_active_anywhere(self):
        # σ_bar mutlak tavanı OPERATÖR ONAYI BEKLİYOR — davranışsal kanıt:
        # (1) modülde σ-bar tavanı SABİTİ YOK; (2) aşırı büyük sigma_bar
        # (0.5 = bar başına %50) bile yeni bir RED ÜRETMEZ (sigma_bar
        # yalnız kayıt alanıdır; mevcut kapılar dışında işlem yapmaz)
        self.assertFalse([n for n in dir(canary_brain)
                          if "SIGMA_BAR" in n.upper()
                          and "CEILING" in n.upper()])
        rec = _scan(_quality(), sigma_bar=0.5)
        self.assertEqual(rec.sigma_bar, 0.5)
        self.assertFalse(any("SIGMA" in r or "sigma" in r
                             for r in rec.rejection_reasons))


class ShadowCategoryTests(unittest.TestCase):

    def test_br_category_mapping(self):
        self.assertEqual(classify_rejection("BR_MOMENTUM_EXHAUSTED"),
                         "SIGNAL_QUALITY_REJECTED")
        self.assertEqual(classify_rejection("BR_VOL_TOO_HIGH"),
                         "RISK_FILTER_REJECTED")

    def test_model_version_bumped(self):
        self.assertIn("v1.1", MODEL_VERSION)
        self.assertIn("EXH_VOLCAP", MODEL_VERSION)


if __name__ == "__main__":
    unittest.main()
