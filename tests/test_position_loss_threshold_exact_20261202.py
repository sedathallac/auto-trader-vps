"""tests/test_position_loss_threshold_exact_20261202.py — SON DOĞRULAMA
2026-12-02 §2 (P0): POZİSYON BAŞINA TAM -5,00 USDT ZARAR SINIRI.

Sınırın üretim kodundaki yeri:
  - MAX_POSITION_NET_LOSS = 5.0            (canary_risk.py:38)
  - position_net_loss()                    (canary_risk.py:196 —
    uPnL(Mark) + açılış/kapanış komisyonu + funding; pozitif = zarar)
  - enforce()  : l >= MAX_POSITION_NET_LOSS → SAFE_EXIT (canary_risk.py:392)
  - check_order(): l >= MAX_POSITION_NET_LOSS → aynı sembolde yeni risk
    YOK reddi (canary_risk.py:345)

Zorunlu senaryolar (görev §2):
  1) -4,99 → sınır AŞILMAMIŞ (aksiyon yok)
  2) tam -5,00 → sınır TETİKLENMELİ
  3) -5,01 → sınır TETİKLENMELİ
  4) kayan nokta temsili 4.999999999… ürettiğinde tam eşik KAÇIRILMAMALI

Senaryo 4'ün kanıtı: loss_mark() pozisyonun GERÇEK units/entry_px/
entry_comm değerinden tam -5,00 zarar üreten markı hesaplar; 0.49 birim
(SOL 49 USDT) gibi boyutlarda IEEE-754 çarpım/toplamı 4.999999999999999
üretir ve düz `>= 5.0` karşılaştırması eşiği kaçırırdı (düzeltme öncesi
canlı kusur — rapor §3). Karşılaştırmaya 1e-9 toleransı
(_LOSS_EPS, canary_risk.py) eklendi: matematiksel tam -5,00 her boyutta
tetiklenir; tetikleme en fazla 1e-9 USDT erken olur (temkinli yön),
-4,99 gibi belirgin altı değerler etkilenmez.

Boyutlar MAX_TOTAL_NOTIONAL=100 içinde: SOL 49 (0.49 birim — kusuru
üreten boyut), ETH 99 (0.99 birim — eski testlerde çalışan boyut).

Ortam: FakeExchange + geçici DB (tamamen sentetik — gerçek Binance/canlı
DB erişimi YOK; görev §1).
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_risk import MAX_POSITION_NET_LOSS, OrderRejected
from tests.blok28_1_fake import (FakeClock, FakeExchange, T0, loss_mark,
                                 make_canary, prime)

H = 3600_000                    # saat (ms) — bar_ts ofsetleri için


class ExactLossThresholdTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()

    # ---- yardımcılar -------------------------------------------------------

    def _open(self, symbol, notional):
        """Pozisyon aç + koruma doğrula (tam doğrulanmış durum)."""
        rec = self.lc.try_entry(symbol, 1, 100.0, T0 + 4 * H,
                                self.clock(), notional=notional)[0]
        self.assertEqual(rec["result"], "FILLED")
        self.clock.advance(60_000)              # 30s koruma kadansını aş
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
            self.lc.rm.update_mark(s, 100.0, self.clock())
        self.lc.risk_tick()
        return rec

    def _set_loss(self, pos_id, symbol, target_loss):
        """Korumayı dışarıdan iptal et (yarımadde eşik izolasyonu — stop
        fire değil reduce-only çıkış yolu) + hedef net zarar markı."""
        self.ex.algos[f"C281P{pos_id}"]["algoStatus"] = "CANCELED"
        self.ex.algos[f"C281P{pos_id}"]["status"] = "CANCELED"
        m = loss_mark(self.lc, pos_id, target_loss)
        self.ex.set_mark(symbol, m)
        self.lc.rm.update_mark(symbol, m, self.clock())
        return m

    def _exit_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_order" and c["reduce_only"]]

    def _raw_loss(self, pos_id):
        pos = self.lc.rm._pos(pos_id)
        return self.lc.rm.position_net_loss(pos, self.clock())

    # ---- (1) -4,99: sınır aşılMAmış ----------------------------------------

    def test_01_minus_4_99_no_trigger(self):
        rec = self._open("SOLUSDT", 49)         # 0.49 birim (kusur boyutu)
        self._set_loss(rec["pos_id"], "SOLUSDT", 4.99)
        cyc = self.lc.risk_tick()
        self.assertEqual(cyc["risk_actions"], [])
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertEqual(pos["status"], "OPEN")
        self.assertEqual(self._exit_posts(), [])
        # ham hesap da eşik altında (tolerans etkisi yok: 4.99 >> 5-1e-9)
        self.assertLess(self._raw_loss(rec["pos_id"]), 5.0 - 1e-6)

    # ---- (2) tam -5,00: sınır TETİKLENMELİ (0.49 birim — kayan nokta) -----

    def test_02_exact_minus_5_00_triggers_on_float_sensitive_size(self):
        rec = self._open("SOLUSDT", 49)         # 0.49 birim, comm 0.0245
        m = self._set_loss(rec["pos_id"], "SOLUSDT", 5.00)
        # KANIT (senaryo 4): ham kayan nokta sonucu 4.999999999999999 —
        # tam eşik, IEEE-754 temsiliyle eşik ALTINA düşmüş. Düzeltme
        # (>= 5.0 - 1e-9) olmadan bu değer SAFE_EXIT'i KAÇIRIRDI.
        raw = self._raw_loss(rec["pos_id"])
        self.assertLess(raw, 5.0)               # temsil hatası GERÇEK
        self.assertGreaterEqual(raw, 5.0 - 1e-9)   # matematiksel tam eşik
        cyc = self.lc.risk_tick()
        self.assertIn({"pos_id": rec["pos_id"], "action": "SAFE_EXIT"},
                      cyc["risk_actions"])
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertEqual(pos["status"], "CLOSED")
        self.assertEqual(len(self._exit_posts()), 1)

    # ---- (2b) tam -5,00: 0.99 birim (temsili hataya düşmeyen boyut) --------

    def test_02b_exact_minus_5_00_triggers_on_legacy_size(self):
        rec = self._open("ETHUSDT", 99)         # 0.99 birim, comm 0.0495
        self._set_loss(rec["pos_id"], "ETHUSDT", 5.00)
        # bu boyutta temsil hatası eşiğin ÜSTÜNE düşebilir — hangi yönde
        # olursa olsun tam -5,00 TETİKLENMELİ
        raw = self._raw_loss(rec["pos_id"])
        self.assertGreaterEqual(raw, 5.0 - 1e-9)
        cyc = self.lc.risk_tick()
        self.assertIn({"pos_id": rec["pos_id"], "action": "SAFE_EXIT"},
                      cyc["risk_actions"])
        self.assertEqual(self.lc.rm._pos(rec["pos_id"])["status"], "CLOSED")

    # ---- (3) -5,01: sınır tetiklenir ----------------------------------------

    def test_03_minus_5_01_triggers(self):
        rec = self._open("SOLUSDT", 49)
        self._set_loss(rec["pos_id"], "SOLUSDT", 5.01)
        cyc = self.lc.risk_tick()
        self.assertIn({"pos_id": rec["pos_id"], "action": "SAFE_EXIT"},
                      cyc["risk_actions"])
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertEqual(pos["status"], "CLOSED")
        self.assertEqual(len(self._exit_posts()), 1)

    # ---- (4) check_order yolu: tam -5,00'de aynı sembolde yeni risk YOK ----

    def test_04_check_order_rejects_new_risk_at_exact_minus_5_00(self):
        rec = self._open("SOLUSDT", 49)
        self._set_loss(rec["pos_id"], "SOLUSDT", 5.00)
        # sınırı aşan pozisyonun sembolünde yeni risk: kural 4 reddi
        # (check_order, canary_risk.py:345 — enforce ile AYNI eşik)
        with self.assertRaises(OrderRejected) as cm:
            self.lc.rm.check_order("SOLUSDT", 1, 10.0, self.clock())
        self.assertIn("pozisyon net zararı", str(cm.exception))
        self.assertIn("SAFE_EXIT", str(cm.exception))

    # ---- (ek) sabit ve politika değişmedi ------------------------------------

    def test_05_constants_unchanged(self):
        # eşik 5.0 USDT olarak KORUNDU (değiştirilmedi; yalnız karşılaştırma
        # temsil hatasına karşı tolere edildi)
        self.assertEqual(MAX_POSITION_NET_LOSS, 5.0)


if __name__ == "__main__":
    unittest.main()
