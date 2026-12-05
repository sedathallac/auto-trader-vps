"""GÖREV 9 §4 (P0) — S4 maliyet TEKİKLEŞTİRME kabul kanıtları.

Kök neden (Görev 8 §5, kanıtlı): kalibrasyon 'exp' alanı NET_OF_COSTS
(sha256 ae9bc392...) olduğu hâlde eski evaluate() tam roundtrip_cost_pct
İKİNCİ KEZ düşüyordu:
    LONG : 1.604 − 1.0315 = 0.5725  (edge'in %64'ü fazladan düşüldü)
    SHORT: 0.989  − 0.9710 = 0.0180  (edge'in %98'i fazladan düşüldü)
LONG/SHORT avantajı ~32× şişmiş görünüyordu (gerçek ~1.6×).

Yeni sözleşme (canary_brain.net_edge_pct):
  NET_OF_COSTS → yalnızca sembol-bazlı maliyetin GÖMÜLÜ varsayımı aşan
                 kısmı (excess) bir kez düşülür; excess<0 geri eklenmez;
  GROSS        → tam maliyet bir kez düşülür;
  bilinmeyen   → None (fail-closed) + evaluate() ret sebebi.

Zorunlu 8 test (görev metni sırasıyla):
  1 NET_OF_COSTS'ta sıfır ek kesinti      → test_01
  2 GROSS'ta tek kesinti                   → test_02
  3 bilinmeyen tabanda fail-closed         → test_03 (+_engine seviyesi)
  4 LONG                                   → test_04
  5 SHORT                                  → test_05
  6 komisyon+spread+slippage+funding top.  → test_06
  7 negatif/sıfır maliyet sınırları        → test_07
  8 çifte düşme regresyonu                 → test_08

Tüm testler saf fonksiyon + sentetik gate (ağ/gerçek emir YOK).
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import canary_brain as cb
from canary_brain import (
    CALIBRATION_8SYM,
    DECISION_REJECTED,
    FUNDING_FLOOR_PER_BAR,
    SLIPPAGE_FLOOR_PCT,
    TAKER_FEE_PCT,
    BrainScanner,
    UniverseGateResult,
    calibration_embedded_cost_pct,
    net_edge_pct,
    roundtrip_cost_pct,
)

EPS = 1e-9
LONG, SHORT = 1, -1
# taban maliyetli sembol senaryosu: spread/2 == slippage tabanı,
# |rate|×100/2 == funding tabanı → gömülü maliyetle birebir örtüşür
SPREAD_FLOOR_PCT = 2 * SLIPPAGE_FLOOR_PCT          # %0.06
RATE_FLOOR = 2 * FUNDING_FLOOR_PER_BAR / 100.0     # kesir cinsinden


class S4Base(unittest.TestCase):
    def floor_costs(self, direction):
        hold = CALIBRATION_8SYM[direction]["oos_hold_bars"]
        return roundtrip_cost_pct(SPREAD_FLOOR_PCT, RATE_FLOOR, hold)

    def gate(self, spread_pct=SPREAD_FLOOR_PCT, rate=RATE_FLOOR):
        return UniverseGateResult(
            symbol="TESTUSDT", eligible=True, price=100.0,
            spread_pct=spread_pct, quote_volume_24h=1e7,
            last_funding_rate=rate, market_data_age_ms=1000)

    def record(self, direction, gate=None, spread_pct=SPREAD_FLOOR_PCT,
               rate=RATE_FLOOR):
        sc = BrainScanner()
        rec = sc.evaluate(
            "TESTUSDT", direction, cycle_id=1, now_ms=1_700_000_000_000,
            gate=gate or self.gate(spread_pct, rate),
            quality={"quality_score": 80.0, "quality_threshold": 55.0,
                     "quality_pass": True, "momentum_strength": 2.0,
                     "trend_confirmation": 1.0, "volatility_context": 1.0,
                     "volume_confirmation": 1.0},
            sigma_bar=0.01, momentum=0.02 * direction, warm=True)
        return rec


# 1 — NET_OF_COSTS: gömülü maliyetle örtüşen maliyette SIFIR ek kesinti
class Test01NetOfCostsZeroExtra(S4Base):
    def test_01(self):
        for d in (LONG, SHORT):
            gross = CALIBRATION_8SYM[d]["oos_expectancy_pct"]
            costs = self.floor_costs(d)
            hold = CALIBRATION_8SYM[d]["oos_hold_bars"]
            self.assertAlmostEqual(calibration_embedded_cost_pct(hold), costs,
                                   places=9,
                                   msg="gömülü maliyet taban maliyete eşit "
                                       "olmalı")
            net = net_edge_pct(gross, costs, hold)
            self.assertIsNotNone(net)
            self.assertAlmostEqual(net, gross, places=9,
                                   msg="NET_OF_COSTS taban maliyette ek "
                                       "kesinti SIFIR olmalı")

    def test_excess_only_deducted_once(self):
        # sembol-bazlı maliyet gömülüden AŞIYORSA yalnız AŞAN kısım düşülür
        gross, hold = 1.0, 100.0
        embedded = calibration_embedded_cost_pct(hold)
        costs = embedded + 0.25
        self.assertAlmostEqual(net_edge_pct(gross, costs, hold), 0.75)

    def test_negative_excess_not_added_back(self):
        # maliyet gömülün ALTINDA → fark geri EKLENMEZ (icat edge yok)
        gross, hold = 1.0, 100.0
        costs = calibration_embedded_cost_pct(hold) - 0.5
        self.assertAlmostEqual(net_edge_pct(gross, costs, hold), gross)


# 2 — GROSS: tam maliyet bir kez düşülür
class Test02GrossSingleDeduction(S4Base):
    def test_02(self):
        with mock.patch.object(cb, "CALIBRATION_RETURN_BASIS", "GROSS"):
            self.assertAlmostEqual(net_edge_pct(1.0, 0.4, 100.0), 0.6)
            # maliyet hesaplanamıyorsa fail-closed
            self.assertIsNone(net_edge_pct(1.0, None, 100.0))


# 3 — bilinmeyen getiri tabanı: fail-closed (net=None + ret sebebi)
class Test03UnknownBasisFailClosed(S4Base):
    def test_03_unit(self):
        with mock.patch.object(cb, "CALIBRATION_RETURN_BASIS", "MAYBE"):
            self.assertIsNone(net_edge_pct(1.0, 0.4, 100.0))

    def test_03_engine_rejects_with_reason(self):
        with mock.patch.object(cb, "CALIBRATION_RETURN_BASIS", "MAYBE"):
            rec = self.record(LONG)
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertIsNone(rec.expected_net_return_pct)
        self.assertTrue(any("return_basis_unknown" in r
                            for r in rec.rejection_reasons),
                        msg=f"ret sebebi eksik: {rec.rejection_reasons}")


# 4 — LONG ayrı doğrulama (taban maliyet → net == kalibrasyon exp)
class Test04Long(S4Base):
    def test_04_long(self):
        rec = self.record(LONG)
        self.assertAlmostEqual(rec.expected_net_return_pct, 1.604, places=3,
                               msg="LONG net, kalibrasyon exp'ine eşit "
                                   "olmalı (çifte kesinti YOK)")

    def test_04_long_embedded(self):
        hold = CALIBRATION_8SYM[LONG]["oos_hold_bars"]
        self.assertAlmostEqual(calibration_embedded_cost_pct(hold), 1.0315,
                               places=3)


# 5 — SHORT ayrı doğrulama
class Test05Short(S4Base):
    def test_05_short(self):
        rec = self.record(SHORT)
        self.assertAlmostEqual(rec.expected_net_return_pct, 0.989, places=3,
                               msg="SHORT net, kalibrasyon exp'ine eşit "
                                   "olmalı (çifte kesinti YOK)")

    def test_05_short_embedded(self):
        hold = CALIBRATION_8SYM[SHORT]["oos_hold_bars"]
        self.assertAlmostEqual(calibration_embedded_cost_pct(hold), 0.9710,
                               places=3)


# 6 — komisyon + spread + slippage + funding toplamı ayrışımı
class Test06CostComponents(S4Base):
    def test_06(self):
        spread, rate, hold = 0.20, 0.0003, 100.0   # tabanların ÜZERİNDE
        total = roundtrip_cost_pct(spread, rate, hold)
        commission = 2 * TAKER_FEE_PCT
        slip_side = max(SLIPPAGE_FLOOR_PCT, spread / 2.0)
        slippage = 2 * slip_side
        funding = hold * max(FUNDING_FLOOR_PER_BAR, abs(rate) * 100.0 / 2.0)
        self.assertAlmostEqual(total, commission + slippage + funding,
                               places=12,
                               msg="toplam maliyet = komisyon+slippage"
                                   "+funding bileşen toplamı")
        # excess = yalnızca bileşen bazında aşan kısımlar
        embedded = calibration_embedded_cost_pct(hold)
        excess = (2 * (slip_side - SLIPPAGE_FLOOR_PCT)
                  + hold * (max(FUNDING_FLOOR_PER_BAR, abs(rate) * 100 / 2.0)
                            - FUNDING_FLOOR_PER_BAR))
        self.assertAlmostEqual(total - embedded, excess, places=12)
        self.assertAlmostEqual(net_edge_pct(1.0, total, hold), 1.0 - excess)


# 7 — negatif ve sıfır maliyet sınırları
class Test07CostBounds(S4Base):
    def test_spread_zero_uses_floor(self):
        # spread=0 → slippage TABANA çekilir; maliyet sıfır OLMaz, ama
        # gömülüyle eşit → ek kesinti yok
        hold = 100.0
        costs = roundtrip_cost_pct(0.0, RATE_FLOOR, hold)
        self.assertAlmostEqual(costs, calibration_embedded_cost_pct(hold),
                               places=12)
        self.assertAlmostEqual(net_edge_pct(1.0, costs, hold), 1.0)

    def test_negative_spread_rejected(self):
        self.assertIsNone(roundtrip_cost_pct(-0.01, RATE_FLOOR, 100.0))
        self.assertIsNone(net_edge_pct(1.0, None, 100.0))

    def test_zero_hold_fail_closed(self):
        self.assertIsNone(roundtrip_cost_pct(SPREAD_FLOOR_PCT, RATE_FLOOR, 0))
        self.assertIsNone(calibration_embedded_cost_pct(0.0))
        self.assertIsNone(net_edge_pct(1.0, 0.5, 0.0))

    def test_rate_zero_uses_funding_floor(self):
        costs = roundtrip_cost_pct(SPREAD_FLOOR_PCT, 0.0, 100.0)
        self.assertAlmostEqual(costs, calibration_embedded_cost_pct(100.0),
                               places=12)


# 8 — REGRESYON: çifte düşmeyi yakalar (eski hatalı formülle fark)
class Test08DoubleDeductionRegression(S4Base):
    def test_08_old_formula_value_not_produced(self):
        # eski hatalı davranışın kesin değerleri (Görev 8 §5 kanıtı):
        # LONG 0.5725 / SHORT 0.0180 — taban maliyetli sembolde tekrar
        # üretilirse bu test RED olur (çifte düşme geri geldi demektir).
        for d, old_net in ((LONG, 0.5725), (SHORT, 0.0180)):
            gross = CALIBRATION_8SYM[d]["oos_expectancy_pct"]
            hold = CALIBRATION_8SYM[d]["oos_hold_bars"]
            costs = self.floor_costs(d)
            new_net = net_edge_pct(gross, costs, hold)
            self.assertAlmostEqual(new_net, gross, places=6)
            self.assertGreater(abs(new_net - old_net), 0.3,
                               msg=f"yön {d}: net, eski çifte-düşüm değeri "
                                   f"{old_net}'e geri döndü")
            # eski formül birebir üretilmemeli
            self.assertNotAlmostEqual(new_net, gross - costs, places=6)

    def test_08_engine_records(self):
        rec_l = self.record(LONG)
        rec_s = self.record(SHORT)
        # çifte kesinti dönüp dönmediğini kayıt seviyesinde de yakala
        self.assertAlmostEqual(rec_l.expected_net_return_pct, 1.604, places=3)
        self.assertAlmostEqual(rec_s.expected_net_return_pct, 0.989, places=3)
        self.assertAlmostEqual(
            rec_l.expected_net_return_pct / rec_s.expected_net_return_pct,
            1.604 / 0.989, places=3,
            msg="LONG/SHORT oranı ~1.6× olmalı (32× DEĞİL)")

    def test_08_excess_still_gates(self):
        # tekilleştirme maliyet kapısını KALDIRMAZ: aşırı spread hâlâ
        # net<=0 üretip adayı REDder (tek çıkarımla)
        rec = self.record(LONG, spread_pct=3.0)   # spread/2=1.5 → excess>1.604
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertTrue(any("net=" in r for r in rec.rejection_reasons))
        self.assertLess(rec.expected_net_return_pct, 0)


if __name__ == "__main__":
    unittest.main()
