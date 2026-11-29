"""CANARY MASTER EK AŞAMA E (S4) 2026-11-29 — KALİBRASYON BRÜT/NET
GETİRİ SÖZLEŞMESİ testleri.

Dış inceleme S4: canary_brain.py 'oos_expectancy_pct' alanını gross sayıp
maliyeti ikinci kez düşürüyor olabilir. KANIT (~/blok32-calibration/
calibrate.py üretim formülü):
    net_usdt = (gross - (2*COST_SIDE + COST_FUND_BAR*hold)) * 99
    metrics()['exp'] = mean(net_usdt)   →  exp alanı NET'tir
Sayısal kanıt: exp*n = net (OOS LONG 44*1.604=70.58).

Bu aşama davranışı DEĞİŞTİRMEZ: ikinci maliyet çıkarması bilinçli ek
konservatif tampon olarak belgelendi (CALIBRATION_RETURN_BASIS/
CALIBRATION_SOURCE metadata); tekilleştirme operatör kararıdır. Testler
sözleşmeyi KİLER ve çift düşüşü matematiksel olarak GÖSTERİR.

Yalnızca BU aşamanın YENİ senaryoları. Ağ YOK; dış dosya testleri dosya
yoksa skip edilir (repo-dışı bağımlılık zorunlu KİLMEZ).
"""
import hashlib
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain import (  # noqa: E402
    BrainScanner, UniverseGateResult, CALIBRATION_8SYM,
    CALIBRATION_RETURN_BASIS, CALIBRATION_SOURCE,
    roundtrip_cost_pct, TAKER_FEE_PCT, SLIPPAGE_FLOOR_PCT,
    FUNDING_FLOOR_PER_BAR, BR_COSTS_EXCEED_EXPECTED_EDGE,
    DECISION_CANDIDATE, DECISION_REJECTED)

CAL_PATH = os.path.expanduser("~/blok32-calibration/result.json")
# calibrate.py maliyet parametreleri (üretim formülünden, KANITLI):
CAL_COST_SIDE = 0.0005 + 0.0003      # %/yön: komisyon 0.05 + slippage 0.03
CAL_COST_FUND_BAR = 0.00005          # %/4h-bar funding
CAL_NOTIONAL = 99.0

NOW = 1_795_000_000_000


def _gate(spread_pct=0.02, rate=0.0001):
    """Geçerli (eligible + yaş kanıtlı) piyasa kapısı — spread/funding
    maliyet modelini besleyen alanlar parametrik."""
    return UniverseGateResult(
        "AAAUSDT", True, (), price=100.0, spread_pct=spread_pct,
        quote_volume_24h=50_000_000.0, last_funding_rate=rate,
        market_data_age_ms=1_000)


def _evaluate(gate, direction=1):
    sc = BrainScanner()
    return sc.evaluate(
        "AAAUSDT", direction, cycle_id=1, now_ms=NOW, gate=gate,
        quality={"quality_score": 90.0, "quality_threshold": 50.0,
                 "quality_pass": True, "momentum_strength": 2.5,
                 "trend_confirmation": 1.0, "volatility_context": 0.8,
                 "volume_confirmation": 1.5},
        sigma_bar=1.2, momentum=0.5, warm=True, sizing=None)


class ContractMetadataTests(unittest.TestCase):
    """Madde 7: brüt/net sözleşmesi schema/metadata ile AÇIK tanımlı."""

    def test_return_basis_contract_declares_net_of_costs(self):
        self.assertEqual(CALIBRATION_RETURN_BASIS, "NET_OF_COSTS")
        self.assertEqual(CALIBRATION_SOURCE["return_basis"],
                         CALIBRATION_RETURN_BASIS)
        self.assertIn("path", CALIBRATION_SOURCE)
        self.assertIn("sha256", CALIBRATION_SOURCE)
        self.assertIn("generated_utc", CALIBRATION_SOURCE)
        # üretim formülü metadata'da taahhüt edilmiş
        self.assertIn("gross - (2*COST_SIDE + COST_FUND_BAR*hold)",
                      CALIBRATION_SOURCE["formula"])
        self.assertIn("komisyon 0.05", CALIBRATION_SOURCE["cost_scope"])
        self.assertIn("funding 0.005", CALIBRATION_SOURCE["cost_scope"])


class ExternalFileProvenanceTests(unittest.TestCase):
    """Madde 1-3: gerçek source path + sürüm/hash güvenli rapor + gömülü
    değerlerin dış dosyayla mutabakatı (dosya yoksa skip — kilit ZORUNLU
    değil,(repo-dışı) ama varken sapma YAKALANIR)."""

    @unittest.skipUnless(os.path.exists(CAL_PATH),
                         "kalibrasyon dosyası repo dışında (opsiyonel kilit)")
    def test_file_sha256_matches_declared_source(self):
        with open(CAL_PATH, "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
        self.assertEqual(digest, CALIBRATION_SOURCE["sha256"])

    @unittest.skipUnless(os.path.exists(CAL_PATH),
                         "kalibrasyon dosyası repo dışında (opsiyonel kilit)")
    def test_embedded_calibration_values_match_external_file(self):
        with open(CAL_PATH) as fh:
            data = json.load(fh)
        for d, key in ((1, "LONG"), (-1, "SHORT")):
            c = CALIBRATION_8SYM[d]
            o = data["oos"]["quality"][key]
            # CI dış dosyada 3 ondalık, gömülü 2 ondalık → yuvarlama payı
            self.assertAlmostEqual(c["oos_expectancy_pct"], o["exp"],
                                   delta=0.006)
            self.assertAlmostEqual(c["oos_win_rate"], o["win"], delta=0.006)
            self.assertAlmostEqual(c["oos_avg_win_pct"], o["avg_w"],
                                   delta=0.006)
            self.assertAlmostEqual(c["oos_avg_loss_pct"], o["avg_l"],
                                   delta=0.006)
            self.assertAlmostEqual(c["oos_hold_bars"], o["hold"], delta=0.06)
            ci = data["oos_ci"][str(d)]
            self.assertAlmostEqual(c["oos_ci_pct"][0], ci[0], delta=0.006)
            self.assertAlmostEqual(c["oos_ci_pct"][1], ci[1], delta=0.006)

    @unittest.skipUnless(os.path.exists(CAL_PATH),
                         "kalibrasyon dosyası repo dışında (opsiyonel kilit)")
    def test_external_exp_times_n_equals_net(self):
        """Üretim formülü kanıtı: her blokta exp*n = net (değer NET'tir —
        brüt olsaydı bu eşitlik maliyet düşülmeden tutmazdı)."""
        with open(CAL_PATH) as fh:
            data = json.load(fh)
        checked = 0
        for section in ("trainval", "oos"):
            for policy in ("quality", "fliponly"):
                for key in ("LONG", "SHORT", "ALL"):
                    o = data[section][policy][key]
                    if not o.get("n"):
                        continue
                    expected = o["n"] * o["exp"]
                    # tolerans = yuvarlama payı: exp 3 ondalık (n*0.0005)
                    # + net 2 ondalık (0.005), alt sınır 0.05
                    self.assertLessEqual(
                        abs(expected - o["net"]),
                        max(0.05, o["n"] * 0.0006 + 0.01),
                        msg=f"{section}/{policy}/{key}: "
                            f"{expected} != {o['net']}")
                    checked += 1
        self.assertGreaterEqual(checked, 8)


class DoubleCostDeductionTests(unittest.TestCase):
    """Madde 5-6: maliyetin KAÇ KEZ düşüldüğü — matematiksel gösterim."""

    def test_canary_cost_model_parameter_parity_with_calibration(self):
        """Canary maliyet sabitleri kalibrasyon üretim formülüyle BİREBİR
        örtüşür → aynı maliyet iki kez düşülür (parametre sapması YOK)."""
        self.assertAlmostEqual(TAKER_FEE_PCT + SLIPPAGE_FLOOR_PCT,
                               CAL_COST_SIDE * 100, places=9)
        self.assertAlmostEqual(FUNDING_FLOOR_PER_BAR,
                               CAL_COST_FUND_BAR * 100, places=9)
        # taban maliyet (dar spread, sıfır funding) — LONG OOS hold=174.3:
        hold = CALIBRATION_8SYM[1]["oos_hold_bars"]
        cal_cost = (2 * CAL_COST_SIDE + CAL_COST_FUND_BAR * hold) * 100
        self.assertAlmostEqual(roundtrip_cost_pct(0.0, 0.0, hold),
                               cal_cost, places=9)
        self.assertAlmostEqual(cal_cost, 1.0315, places=3)

    def test_double_deduction_arithmetic_documented(self):
        """ÇİFT düşüşün matematiksel ispatı: alan değeri zaten NET (1.604,
        maliyet ~1.03 zaten düşülmüş); evaluate() aynı ~1.03'ü İKİNCİ KEZ
        düşer → kayıttaki net 0.5725, gerçek net 1.604."""
        hold = CALIBRATION_8SYM[1]["oos_hold_bars"]
        value_net = CALIBRATION_8SYM[1]["oos_expectancy_pct"]   # NET taban
        costs = roundtrip_cost_pct(0.0, 0.0, hold)              # ikinci kez
        net_field = value_net - costs
        self.assertAlmostEqual(costs, 1.0315, places=3)
        self.assertAlmostEqual(net_field, 0.5725, places=3)
        self.assertLess(net_field, value_net)   # muhafazakâr yönde sapma
        # gerçek (tek düşüşlü) net = alanın kendisi:
        self.assertAlmostEqual(value_net, 1.604, places=3)

    def test_evaluate_record_fields_show_second_deduction(self):
        """Kayıt alanları güncel davranışı KİLER (değişiklik YOK): gross
        alanı NET tabanlı değeri taşır, net alanından maliyet bir kez daha
        düşülür; dar spread + düşük funding ile aday YİNE geçer."""
        rec = _evaluate(_gate(spread_pct=0.02, rate=0.0001))
        self.assertEqual(rec.decision, DECISION_CANDIDATE)
        self.assertAlmostEqual(rec.expected_gross_return_pct, 1.604,
                               places=3)      # aslında NET tabanlı (S4)
        costs = roundtrip_cost_pct(
            0.02, 0.0001, CALIBRATION_8SYM[1]["oos_hold_bars"])
        self.assertAlmostEqual(rec.expected_transaction_costs_pct, costs,
                               places=3)
        self.assertAlmostEqual(rec.expected_net_return_pct,
                               1.604 - costs, places=3)
        self.assertGreater(rec.expected_net_return_pct, 0)

    def test_wide_spread_rejected_only_because_of_double_deduction(self):
        """Kapı etkisi (kilitlenen konservatif davranış): geniş spread'te
        ikinci maliyet düşüşü adayı RED der — oysa alan değeri NET tabanlı
        ve pozitif (1.604>0) olduğundan tek düşüşlü sözleşmede GEÇERDİ.
        Davranış değişikliği operatör kararına kadar KORUNUR."""
        rec = _evaluate(_gate(spread_pct=1.2, rate=0.0001))
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertTrue(any(r.startswith(BR_COSTS_EXCEED_EXPECTED_EDGE)
                            for r in rec.rejection_reasons))
        # çelişkiyi görünür kıl: 'gross' alanı pozitif, net alanı negatif
        self.assertGreater(rec.expected_gross_return_pct, 0)
        self.assertLessEqual(rec.expected_net_return_pct, 0)


if __name__ == "__main__":
    unittest.main()
