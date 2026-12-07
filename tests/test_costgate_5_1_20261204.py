"""AŞAMA 5.1 (2026-12-04) CostGate ve işlem maliyeti motoru — REGRESYON.

Görev §5'in 13 durumu (ağ YOK, gerçek emir YOK, tamamı fixture/mock):

  R1  getiri < maliyet                          → test_r1_return_below_costs_red
  R2  maliyet sonrası negatif net               → test_r1/test_r2 (net<0 nedeni)
  R3  pozitif ama istatistiksel eşik yetersiz   → test_r3_statistically_weak_*
      (mevcut politika: CANDIDATE — kanıtsız eşik İCAT EDİLMEDİ; dürüst
      etiketler + COST_BASIS_NOTE şeffaflık notu korunur)
  R4  geçerli edge → PASS                       → test_r4_valid_edge_passes
  R5  eksik maliyet girdisi (komisyon sabittir; → test_r5_missing_cost_inputs_*
      eksik spread/rate/funding eşlemesi)         fail_closed
  R6  eksik slippage (spread yok)               → test_r5b_missing_slippage
  R7  eksik funding (rate yok)                  → test_r5c_missing_funding
  R8  NaN/±inf → FAIL-CLOSED                    → NonfiniteTests (5 katman:
      maliyet fn / slippage fn / kapı / evaluate / sizing)
  R9  yüzde/baz puan dönüşümleri                → test_r9_unit_conversions +
      HUMA üretim örneği yeniden üretimi
  R10 long/short simetrisi                      → test_r10_direction_symmetry
  R11 çifte düşürme SÖZLEŞMESİ (bilinçli, S4)   → test_r11_double_cost_contract
      + adapter geçişkenliği (3. düşürme YOK)
  R12 ENTRY_PAUSE CostGate PASS olsa bile emir  → tests/test_brain_primary.py
      YOK                                         test_entry_pause_blocks_
                                                  brain_candidate (mevcut)
  R13 duplicate karar tekrar emir ÜRETMEZ       → tests/test_brain_primary.py
                                                  test_duplicate_decision_id_
                                                  no_second_order (mevcut)

AŞAMA 5.1 DÜZELTMESİ (canary_brain.py):
  - roundtrip_cost_pct/slippage_estimate_pct: NaN/±inf girişi → None
    (ESKİ DAVRANIŞ [fail-open, DÜZELTİLDİ]: CPython'da max(taban, nan)
    nan dönerdi mi? HAYIR — max(floor, nan) FLOOR döner (nan > floor
    False) → NaN spread/rate SESSİZCE tabana dönüşüyordu).
  - gate_market_data: ±inf fiyat / NaN qv / NaN rate görünür RED.
  - evaluate: `net <= 0` → `not (net > 0)` (NaN net eskiden GEÇERDİ).
  - COST_BASIS_NOTE: aday kayıtlarında getiri tabanı şeffaflığı
    (expected_gross_return_pct = kalibrasyon NET beklentisi; net = İKİNCİ
    kez maliyet düşülmesi — S4 bilinçli tampon).
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain import (
    BR_COSTS_EXCEED_EXPECTED_EDGE,
    BR_STALE_MARKET_DATA,
    CALIBRATION_8SYM,
    CALIBRATION_RETURN_BASIS,
    COST_BASIS_NOTE,
    DECISION_CANDIDATE,
    DECISION_REJECTED,
    MODEL_VERSION,
    SLIPPAGE_FLOOR_PCT,
    TAKER_FEE_PCT,
    BrainScanner,
    calibration_confidence,
    calibration_embedded_cost_pct,
    gate_market_data,
    roundtrip_cost_pct,
    slippage_estimate_pct,
)
from canary_brain_adapter import BrainDecisionSource, brain_fixture_db
from canary_brain_sizing import SR_INVALID_INPUT, SizingBrain

NOW = 1_792_000_000_000
NAN = float("nan")
INF = float("inf")

TICKER_OK = {"symbol": "AAAUSDT", "lastPrice": "100.0",
             "quoteVolume": "50000000"}
BOOK_OK = {"symbol": "AAAUSDT", "bidPrice": "99.99", "askPrice": "100.01"}
PREMIUM_OK = {"symbol": "AAAUSDT", "markPrice": "100.0",
              "lastFundingRate": "0.0001", "time": NOW - 5_000}


def _gate(**kw):
    d = {"symbol": "AAAUSDT", "ticker": TICKER_OK, "book": BOOK_OK,
         "premium": PREMIUM_OK, "now_ms": NOW, "max_age_ms": 120_000,
         "min_quote_volume_24h": 5_000_000, "max_spread_pct": 0.10}
    d.update(kw)
    return gate_market_data(**d)


def _quality(direction=1, score=80.0, theta=66.5, qpass=True, mom_t=1.8):
    return {"symbol": "AAAUSDT", "direction": direction,
            "quality_score": score, "quality_threshold": theta,
            "quality_pass": qpass, "momentum_strength": mom_t,
            "trend_confirmation": 1.0 if direction > 0 else -1.0,
            "volatility_context": 0.8, "volume_confirmation": 1.5,
            "signal_reason": "test"}


def _scan(direction=1, quality=None, gate=None, momentum=None):
    s = BrainScanner()
    return s.evaluate("AAAUSDT", direction, cycle_id=1, now_ms=NOW,
                      gate=gate or _gate(), quality=quality,
                      warm=True, sigma_bar=0.02,
                      momentum=(0.05 * direction
                                if momentum is None else momentum))


# ---- R8: NaN/±inf her katmanda fail-closed ------------------------------------
class NonfiniteCostModelTests(unittest.TestCase):
    """Maliyet fonksiyonları: NaN/±inf girdi → None (ESKİ: sessiz taban)."""

    def test_nan_spread_returns_none(self):
        # REGRESYON: eski kodda max(0.03, nan/2)=0.03 → taban maliyeti
        # hesaplanıp aday GEÇEBİLİYORDU (fail-open). Artık None → RED.
        self.assertIsNone(roundtrip_cost_pct(NAN, 0.0001, 100.0))

    def test_nan_rate_returns_none(self):
        # REGRESYON: max(0.005, nan)=0.005 → funding tabana düşüyordu.
        self.assertIsNone(roundtrip_cost_pct(0.02, NAN, 100.0))

    def test_inf_inputs_return_none(self):
        # REGRESYON: ±inf `spread_pct < 0` filtresini geçiyordu.
        self.assertIsNone(roundtrip_cost_pct(INF, 0.0001, 100.0))
        self.assertIsNone(roundtrip_cost_pct(-INF, 0.0001, 100.0))
        self.assertIsNone(roundtrip_cost_pct(0.02, INF, 100.0))
        self.assertIsNone(roundtrip_cost_pct(0.02, -INF, 100.0))

    def test_nan_hold_bars_returns_none(self):
        self.assertIsNone(roundtrip_cost_pct(0.02, 0.0001, NAN))
        self.assertIsNone(roundtrip_cost_pct(0.02, 0.0001, INF))

    def test_slippage_nan_inf_returns_none(self):
        self.assertIsNone(slippage_estimate_pct(NAN))
        self.assertIsNone(slippage_estimate_pct(INF))
        self.assertIsNone(slippage_estimate_pct(-INF))

    def test_finite_inputs_still_compute(self):
        # DÜZELTME davranışı değiştirmemeli: geçerli girdiler hesaplanır.
        self.assertAlmostEqual(roundtrip_cost_pct(0.02, 0.0001, 100.0),
                               2 * (0.05 + 0.03) + 0.5, places=9)
        self.assertAlmostEqual(slippage_estimate_pct(0.02),
                               SLIPPAGE_FLOOR_PCT, places=9)


class NonfiniteGateTests(unittest.TestCase):
    """Kapı: ±inf fiyat / NaN hacim / NaN funding oranı görünür RED."""

    def test_inf_price_blocks(self):
        # REGRESYON: inf fiyat `> 0` filtresini geçiyordu.
        g = _gate(ticker=dict(TICKER_OK, lastPrice="inf"))
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:"
                                         "nonfinite_prices")
                            for r in g.reasons))

    def test_nan_quote_volume_blocks(self):
        # REGRESYON: NaN qv `qv < min` karşılaştırmasında False → likidite
        # kapısını SESSİZCE geçiyordu.
        g = _gate(ticker=dict(TICKER_OK, quoteVolume="NaN"))
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:"
                                         "nonfinite_quote_volume")
                            for r in g.reasons))

    def test_nan_funding_rate_blocks(self):
        # REGRESYON: NaN rate kapıdan geçip maliyet modelinde tabana
        # dönüşüyordu; şimdi kapıda görünür RED.
        g = _gate(premium=dict(PREMIUM_OK, lastFundingRate="NaN"))
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:"
                                         "nonfinite_funding_rate")
                            for r in g.reasons))

    def test_valid_gate_still_passes(self):
        g = _gate()
        self.assertTrue(g.eligible)
        self.assertEqual(g.reasons, ())


class NonfiniteSizingTests(unittest.TestCase):
    """Boyutlama: NaN maliyet → ok=False (zaten güvenliydi — korunur)."""

    def test_nan_costs_block_sizing(self):
        out = SizingBrain().size(price=100.0, sigma_bar=0.02,
                                 roundtrip_cost_pct=NAN,
                                 position_budget_remaining=5.0,
                                 total_budget_remaining=10.0)
        self.assertFalse(out["ok"])
        self.assertTrue(any(r.startswith(SR_INVALID_INPUT)
                            for r in out["reasons"]))


# ---- R1-R4: karar seviyesi -----------------------------------------------------
class CostGateDecisionTests(unittest.TestCase):

    def test_r1_r2_return_below_costs_red(self):
        # R1+R2 (Görev 9 tek-düşürme sözleşmesine güncellendi — C1 teşhis
        # #5): kalibrasyon beklentisi NET tabanlıdır (embedded = 0.971
        # zaten düşülmüş); yalnız sembol maliyetinin AŞAN kısmı düşer.
        # SHORT beklenti 0.989; funding %0.03/8h → costs = 0.16 +
        # 162.2×0.015 = 2.593 → excess = 2.593 − 0.971 = 1.622 →
        # net = 0.989 − 1.622 = −0.633 → RED, neden görünür (maliyet
        # hesaba katılmadan pozitif sinyal İLAN EDİLMEZ).
        # NOT: eski fixture rate=0.0002 bu sözleşmede bilinçli CANDIDATE
        # üretir (excess=0.811 → net=+0.178) — o yol r3/r4 kapsamında.
        g = _gate(premium=dict(PREMIUM_OK, lastFundingRate="0.0003"))
        r = BrainScanner().evaluate(
            "AAAUSDT", -1, cycle_id=1, now_ms=NOW, gate=g,
            quality=_quality(-1), warm=True, sigma_bar=0.02, momentum=-0.05)
        self.assertEqual(r.decision, DECISION_REJECTED)
        self.assertTrue(any(x.startswith(BR_COSTS_EXCEED_EXPECTED_EDGE)
                            for x in r.rejection_reasons))
        self.assertLessEqual(r.expected_net_return_pct, 0)
        self.assertAlmostEqual(r.expected_net_return_pct, -0.633, places=3)

    def test_r3_statistically_weak_positive_is_candidate_current_policy(self):
        # R3: net pozitif AMA istatistiksel kanıt yetersiz (CI sıfırı
        # içeriyor). MEVCUT POLİTİKA: CANDIDATE ilan edilir — kanıtsız
        # eşik İCAT EDİLMEDİ (§4: operatör kararı olarak raporlanır).
        # Dürüst etiketler zorunlu: kalibre değil + belirsizlik görünür.
        r = _scan(direction=-1, quality=_quality(-1), momentum=-0.05)
        self.assertEqual(r.decision, DECISION_CANDIDATE)
        self.assertFalse(r.probability_is_calibrated)
        self.assertGreater(r.prediction_uncertainty_pct, 0)
        self.assertLess(calibration_confidence(-1), 1.0)
        # şeffaflık notu kayıtta görünür (Aşama 4'te '1bp edge' olarak
        # YANLIŞ okunmayı engeller)
        self.assertIn(COST_BASIS_NOTE, r.notes)
        self.assertIn(COST_BASIS_NOTE, r.to_dict()["notes"])

    def test_r4_valid_edge_passes(self):
        # R4: bütün kapılar + net beklenti > 0 → CANDIDATE.
        r = _scan(direction=1, quality=_quality(1))
        self.assertEqual(r.decision, DECISION_CANDIDATE)
        self.assertEqual(r.rejection_reasons, ())
        self.assertGreater(r.expected_net_return_pct, 0)
        self.assertIn(COST_BASIS_NOTE, r.notes)

    def test_notes_absent_on_rejected(self):
        # C1 teşhis #6: fixture r1/r2 ile aynı TEK-düşürme sözleşmesine
        # güncellendi (rate=0.0003 → RED) — REJECTED kararda notes == ().
        g = _gate(premium=dict(PREMIUM_OK, lastFundingRate="0.0003"))
        r = BrainScanner().evaluate(
            "AAAUSDT", -1, cycle_id=1, now_ms=NOW, gate=g,
            quality=_quality(-1), warm=True, sigma_bar=0.02, momentum=-0.05)
        self.assertEqual(r.decision, DECISION_REJECTED)
        self.assertEqual(r.notes, ())


# ---- R5-R7: eksik maliyet girdileri fail-closed ---------------------------------
class MissingCostInputTests(unittest.TestCase):
    """R5/R6/R7: komisyon sabittir (TAKER_FEE_PCT) — 'eksik komisyon'un
    eşlemesi eksik spread/funding girdisidir: maliyet HESAPLANAMAZ →
    costs=None → BR_COSTS_EXCEED_EXPECTED_EDGE:costs_uncomputable → RED."""

    def _rejected_uncomputable(self, r):
        self.assertEqual(r.decision, DECISION_REJECTED)
        self.assertTrue(any(
            x.startswith(f"{BR_COSTS_EXCEED_EXPECTED_EDGE}:costs_uncomputable")
            for x in r.rejection_reasons))
        self.assertIsNone(r.expected_transaction_costs_pct)
        self.assertIsNone(r.expected_net_return_pct)

    def test_r5_missing_spread_blocks(self):
        g = _gate(book=None)     # spread kaynağı yok → spread_pct=None
        # bozuk book (parse) → kapı RED; ayrıca fn seviyesinde None:
        self.assertIsNone(roundtrip_cost_pct(None, 0.0001, 100.0))
        r = BrainScanner().evaluate(
            "AAAUSDT", 1, cycle_id=1, now_ms=NOW, gate=g,
            quality=_quality(1), warm=True, sigma_bar=0.02, momentum=0.05)
        self._rejected_uncomputable(r)

    def test_r6_missing_slippage_blocks(self):
        # spread yok → slippage de yok (aynı kaynak) → maliyet yok → RED.
        self.assertIsNone(slippage_estimate_pct(None))

    def test_r7_missing_funding_blocks(self):
        self.assertIsNone(roundtrip_cost_pct(0.02, None, 100.0))


# ---- R9: birim dönüşümleri + üretim örneği --------------------------------------
class UnitConversionTests(unittest.TestCase):

    def test_r9_unit_conversions(self):
        # BÜTÜN *_pct değerleri YÜZDE-NOKTA (0.05 = %0.05).
        # funding: kesir → %-nokta: rate 0.0001 = %0.01/8h → 4h bar başına
        # yarısı = %0.005/bar → tabanla eşit.
        c = roundtrip_cost_pct(0.02, 0.0001, 100.0)
        self.assertAlmostEqual(c, 2 * (0.05 + 0.03) + 0.5, places=9)
        # rate 0.0002 → %0.02/8h → %0.01/bar (tabanın ÜSTÜNDE → görünür)
        c2 = roundtrip_cost_pct(0.02, 0.0002, 10.0)
        self.assertAlmostEqual(c2, 2 * 0.08 + 0.01 * 10, places=9)
        # slippage: yarı-spread tabana karşı; geniş spread kazanır.
        self.assertAlmostEqual(slippage_estimate_pct(0.001),
                               SLIPPAGE_FLOOR_PCT, places=9)
        self.assertAlmostEqual(slippage_estimate_pct(0.20), 0.10, places=9)
        # komisyon: gidiş-dönüş 2 × %0.05 = %0.10 (her yön taker).
        self.assertAlmostEqual(2 * TAKER_FEE_PCT, 0.10, places=12)

    def test_r9_huma_production_example_reproduced(self):
        # ÜRETİM KANITI (Aşama 4, cycle 45 HUMA SHORT, 2026-12-04) —
        # Görev 9 TEK-düşürme sözleşmesine güncellendi (C1 teşhis #7):
        # spread %0.0152, rate −7.431e-05, hold 162.2 bar →
        # costs = 2×(0.05+0.03) + 162.2×0.005 = 0.971
        # embedded (kalibrasyona gömülü) = aynı formül = 0.971 →
        # excess = 0 → net = gross = 0.989 → CANDIDATE.
        # (Eski beklenti +0.018 = 0.989 − 0.971 çifte-düşürmeydi; Görev 8
        # §5 bunu S4 çifte-maliyet hatası olarak kanıtladı.)
        # 'expected_net_return_pct' = kalibrasyon-NET beklenti − aşan
        # maliyet (COST_BASIS_NOTE) — 'brüt − tüm maliyetler' DEĞİLDİR.
        book = {"symbol": "HUMAUSDT", "bidPrice": "99.9924",
                "askPrice": "100.0076"}
        g = _gate(book=book,
                  premium=dict(PREMIUM_OK, lastFundingRate="-7.431e-05"))
        self.assertTrue(g.eligible)
        self.assertAlmostEqual(g.spread_pct, 0.0152, places=6)
        costs = roundtrip_cost_pct(g.spread_pct, g.last_funding_rate, 162.2)
        self.assertAlmostEqual(costs, 0.971, places=3)
        embedded = calibration_embedded_cost_pct(162.2)
        self.assertAlmostEqual(embedded, 0.971, places=3)
        r = BrainScanner().evaluate(
            "HUMAUSDT", -1, cycle_id=1, now_ms=NOW, gate=g,
            quality=_quality(-1), warm=True, sigma_bar=0.02, momentum=-0.05)
        self.assertEqual(r.decision, DECISION_CANDIDATE)
        self.assertAlmostEqual(r.expected_transaction_costs_pct, 0.971,
                               places=3)
        self.assertAlmostEqual(r.expected_net_return_pct, 0.989, places=3)

    def test_r10_direction_symmetry(self):
        # R10: aynı piyasa verisiyle iki yönün MALİYET matematiği aynı;
        # yalnız kalibrasyon beklentisi/bar sayısı yön bazlıdır.
        for d in (1, -1):
            hold = CALIBRATION_8SYM[d]["oos_hold_bars"]
            costs = roundtrip_cost_pct(0.0152, -7.431e-05, hold)
            self.assertIsNotNone(costs)
            net = CALIBRATION_8SYM[d]["oos_expectancy_pct"] - costs
            self.assertGreater(net, 0)     # her iki yön de pozitif net
        # fonksiyon yön bilmez — girdiler aynıysa sonuç aynı:
        self.assertAlmostEqual(roundtrip_cost_pct(0.02, 0.0001, 100.0),
                               roundtrip_cost_pct(0.02, 0.0001, 100.0))

    def test_r11_double_cost_contract(self):
        # R11 (Görev 9 sonrası TEK-düşürme sözleşmesine güncellendi — C1
        # teşhis #8; test ADI tarihseldir): kalibrasyon beklentisi NET
        # tabanlıdır (maliyetlerin gömülü varsayımı ZATEN düşülmüş) ve
        # evaluate yalnız sembol maliyetinin gömülüyü AŞAN kısmını TAM
        # OLARAK BİR KEZ düşer: net = gross − round(max(0, costs −
        # embedded), …). excess < 0 geri EKLENMEZ (icat edge yok).
        # ÜÇÜNCÜ bir düşürme YOKTUR (adapter/execution katmanı yeniden
        # hesaplamaz — aşağıda).
        self.assertEqual(CALIBRATION_RETURN_BASIS, "NET_OF_COSTS")
        g = _gate(book={"symbol": "AAAUSDT", "bidPrice": "99.9924",
                        "askPrice": "100.0076"},
                  premium=dict(PREMIUM_OK, lastFundingRate="-7.431e-05"))
        r = BrainScanner().evaluate(
            "AAAUSDT", -1, cycle_id=1, now_ms=NOW, gate=g,
            quality=_quality(-1), warm=True, sigma_bar=0.02, momentum=-0.05)
        costs = roundtrip_cost_pct(g.spread_pct, g.last_funding_rate, 162.2)
        embedded = calibration_embedded_cost_pct(162.2)
        self.assertAlmostEqual(
            r.expected_gross_return_pct,
            CALIBRATION_8SYM[-1]["oos_expectancy_pct"], places=4)
        self.assertAlmostEqual(r.expected_net_return_pct,
                               round(CALIBRATION_8SYM[-1]
                                     ["oos_expectancy_pct"]
                                     - max(0.0, costs - embedded), 4),
                               places=4)
        # kayıtta taban açıkça etiketli (yanlış okumayı engeller):
        self.assertIn(COST_BASIS_NOTE, r.notes)


# ---- R11b: adapter geçişkenliği (3. düşürme yok) ---------------------------------
class AdapterPassThroughTests(unittest.TestCase):
    """Beyin→execution sözleşmesi: ekonomi alanları OLDUĞU GİBİ geçer —
    adapter maliyet/net YENİDEN HESAPLAMAZ veya değiştirMEZ."""

    REC = {"symbol": "HUMAUSDT", "direction": -1, "ts": NOW,  # noqa: RUF012 — fixture sabiti, değiştirilmez
           "cycle_id": 45, "decision": "CANDIDATE", "regime": "HIGH_VOL_DOWN",
           "signal_score": 80.0, "quality_threshold": 66.0,
           "quality_pass": True, "calibrated_probability": 0.48,
           "probability_is_calibrated": False,
           "expected_gross_return_pct": 0.989,
           "expected_net_return_pct": 0.018,
           "expected_transaction_costs_pct": 0.971,
           "funding_estimate_pct": 0.811, "slippage_estimate_pct": 0.03,
           "prediction_uncertainty_pct": 3.95, "stop_distance_pct": 2.0,
           "expected_holding_bars": 162.2, "expected_holding_hours": 648.8,
           "rejection_reasons": [], "model_version": MODEL_VERSION,
           "calibration_domain": "8_SYMBOLS", "price": 100.0,
           "spread_pct": 0.0152, "quote_volume_24h": 9e7,
           "last_funding_rate": -7.431e-05, "momentum": -0.05,
           "mom_t": -2.0, "sigma_bar": 0.01,
           "sizing": {"ok": True, "reasons": [], "warnings": [],
                      "capped_by": [], "stop_distance_pct": 2.0,
                      "notional": 50.0, "qty": 0.5, "risk_usdt": 1.0},
           "notes": [COST_BASIS_NOTE]}

    def test_adapter_does_not_recompute_costs(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = brain_fixture_db(os.path.join(tmp, "brain.db"), [{
                "cycle_id": 45, "ts": NOW, "decision": "CANDIDATE",
                "model_version": MODEL_VERSION, "universe_eligible": 519,
                "records": [self.REC]}])
            src = BrainDecisionSource(p, now_ms=lambda: NOW + 60_000)
            cands = src.candidates(45)
            self.assertEqual(len(cands), 1)
            c = cands[0]
            # ekonomi alanları kayıtla BİREBİR (ikinci/üçüncü hesap YOK):
            self.assertEqual(c.expected_net_return_pct, 0.018)
            self.assertEqual(c.expected_transaction_costs_pct, 0.971)
            self.assertEqual(c.calibrated_probability, 0.48)
            self.assertFalse(c.probability_is_calibrated)
            self.assertEqual(c.prediction_uncertainty_pct, 3.95)
            # şeffaflık notu kayıttan execution'a taşınır:
            self.assertIn(COST_BASIS_NOTE, c.record["notes"])


if __name__ == "__main__":
    unittest.main()
