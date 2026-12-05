"""tests/test_total_loss_threshold_minus10_20261202.py — GÖREV 2026-12-02
§5 (P1): TOPLAM TAM -10,00 USDT NET ZARAR SINIRI (MAX_CANARY_NET_LOSS).

Sınırın üretim kodundaki yeri:
  - MAX_CANARY_NET_LOSS = 10.0             (canary_risk.py:39)
  - total_net_loss()                       (canary_risk.py:231 — kapalı
    realized + açık uPnL + TÜM komisyon + TÜM funding; pozitif = zarar)
  - check_order() kural 5: total >= 10 → HALT + OrderRejected (:328)
  - enforce(): total >= 10 → HALT (:417)

ZORUNLU SENARYOLAR (görev §5): -9,99 / tam -10,00 / -10,01; çoklu pozisyon
toplamı; realized + unrealized + komisyon + funding dahil; kayan nokta
sınırı. Görev kuralı: "Mevcut zarar hesabının semantiğini değiştirme.
Yalnızca teknik karşılaştırma hatası kanıtlanırsa en küçük güvenli
düzeltmeyi öner ve yerel testle kanıtla."

TEKNİK KARŞILAŞTIRMA HATASI (KANIT): total_net_loss IEEE-754 ile toplar.
Matematiksel olarak TAM -10,00 olan portföy bazı boyutlarda
9.999999999999998 olarak temsil edilir ve düz `>= 10.0` karşılaştırması
HALT'ı kaçırırdı. Kanıt kombinasyonu (bu dosyanın test_02'si):
  - AÇIK pozisyon: 0.49 birim SOL (49 USDT) + 0.0245 giriş komisyonu,
    hedef zarar 4.91 → kayan nokta 4.909999999999998;
  - KAPALI pozisyon: realized -5.09, komisyon 0 → kayıp 5.09;
  - toplam: matematiksel 10.00, kayan nokta 9.999999999999998 < 10.0.
-5 eşiğindeki aynı kusur (test_position_loss_threshold_exact_20261202.py)
_LOSS_EPS=1e-9 ile düzeltilmişti; -10 karşılaştırmalarına AYNI en küçük
güvenli düzeltme uygulanır (eşik DEĞERİ ve kayıp formülü DEĞİŞMEZ;
tetikleme en fazla 1e-9 USDT erken — temkinli yön).

İzolasyon notu: iki AÇIK pozisyonda tam -10,00 toplamı, pozisyon başına
-5 kuralı (epsilon'lu) önce SAFE_EXIT başlatır; çıkış maliyetleri toplamı
kısıtsız değiştirir. Bu yüzden eşik karşılaştırması KAPALI (realized,
statik) + AÇIK (uPnL) karışımıyla yalıtılır — total_net_loss'un üretim
semantiği (tüm pozisyon satırları toplanır) birebir korunur.

Ortam: FakeExchange + geçici DB (tamamen sentetik — gerçek Binance/canlı
DB erişimi YOK; görev §1).
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_risk import (MAX_CANARY_NET_LOSS, MAX_POSITION_NET_LOSS,
                         OrderRejected, _LOSS_EPS)
from tests.blok28_1_fake import (FakeClock, FakeExchange, T0, loss_mark,
                                 make_canary, prime)

H = 3600_000                    # saat (ms)


class ExactTotalLossThresholdTests(unittest.TestCase):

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

    def _set_open_loss(self, pos_id, symbol, target_loss):
        """Korumayı dışarıdan iptal (eşik izolasyonu) + hedef net zarar
        markı (pozisyon başına -5 eşiğinin ALTINDA kalır)."""
        self.ex.algos[f"C281P{pos_id}"]["algoStatus"] = "CANCELED"
        self.ex.algos[f"C281P{pos_id}"]["status"] = "CANCELED"
        m = loss_mark(self.lc, pos_id, target_loss)
        self.ex.set_mark(symbol, m)
        self.lc.rm.update_mark(symbol, m, self.clock())
        return m

    def _add_closed(self, realized, entry_comm=0.0, exit_comm=0.0):
        """Statik KAPALI pozisyon (realized/comisyon sabit — çıkış akışı
        YOK; total_net_loss üretim semantiği: tüm satırlar toplanır)."""
        self.lc.rm.db.execute(
            "INSERT INTO positions (symbol, direction, units, entry_px,"
            " entry_ts, entry_comm, status, exit_px, exit_ts, exit_comm,"
            " realized) VALUES ('ADAUSDT', 1, 0.5, 100.0, ?, ?, 'CLOSED',"
            " 89.0, ?, ?, ?)",
            (self.clock(), entry_comm, self.clock(), exit_comm, realized))
        self.lc.rm.db.commit()

    def _add_funding(self, pos_id, amount):
        """Funding kaydı (negatif amount = ödenmiş → zarara eklenir)."""
        self.lc.rm.db.execute(
            "INSERT INTO funding (pos_id, ts, amount) VALUES (?,?,?)",
            (pos_id, self.clock(), amount))
        self.lc.rm.db.commit()

    def _total(self):
        return self.lc.rm.total_net_loss(self.clock())

    def _exit_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_order" and c["reduce_only"]]

    # ---- (1) -9,99: sınır aşılMAmış ----------------------------------------

    def test_01_minus_9_99_no_halt(self):
        rec = self._open("SOLUSDT", 49)
        self._set_open_loss(rec["pos_id"], "SOLUSDT", 4.90)
        self._add_closed(realized=-5.09)        # toplam matematiksel 9.99
        self.assertLess(self._total(), 10.0 - 1e-6)
        cyc = self.lc.risk_tick()
        self.assertNotIn({"action": "CANARY_RISK_HALTED"}, cyc["risk_actions"])
        self.assertNotEqual(self.lc.rm.status, "CANARY_RISK_HALTED")
        self.assertEqual(self._exit_posts(), [])    # çıkış da YOK
        self.assertEqual(self.lc.rm._pos(rec["pos_id"])["status"], "OPEN")

    # ---- (2) tam -10,00: kayan nokta temsiliyle kaçırılıyordu ---------------

    def test_02_exact_minus_10_00_float_sensitive(self):
        rec = self._open("SOLUSDT", 49)         # 0.49 birim, comm 0.0245
        self._set_open_loss(rec["pos_id"], "SOLUSDT", 4.91)
        self._add_closed(realized=-5.09)        # 4.91 + 5.09 = TAM 10.00
        # KANIT: ham kayan nokta toplamı 9.999999999999998 — matematiksel
        # tam -10,00, IEEE-754 temsiliyle eşik ALTINDA. Düzeltme
        # (>= 10.0 - 1e-9) olmadan HALT'ı KAÇIRIRDI.
        raw = self._total()
        self.assertLess(raw, 10.0)              # temsil hatası GERÇEK
        self.assertGreaterEqual(raw, 10.0 - 1e-9)   # matematiksel tam eşik
        cyc = self.lc.risk_tick()
        self.assertIn({"action": "CANARY_RISK_HALTED"}, cyc["risk_actions"])
        self.assertEqual(self.lc.rm.status, "CANARY_RISK_HALTED")

    # ---- (3) -10,01: sınır tetiklenir ---------------------------------------

    def test_03_minus_10_01_halts(self):
        rec = self._open("SOLUSDT", 49)
        self._set_open_loss(rec["pos_id"], "SOLUSDT", 4.91)
        self._add_closed(realized=-5.10)        # toplam 10.01
        cyc = self.lc.risk_tick()
        self.assertIn({"action": "CANARY_RISK_HALTED"}, cyc["risk_actions"])
        self.assertEqual(self.lc.rm.status, "CANARY_RISK_HALTED")

    # ---- (4) realized + unrealized + komisyon + funding TAM dahil -----------

    def test_04_realized_unrealized_commission_funding_sum(self):
        rec = self._open("SOLUSDT", 49)         # gerçek giriş komisyonu
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertAlmostEqual(pos["entry_comm"], 0.0245, places=9)
        self._add_funding(rec["pos_id"], -0.01)  # ödenmiş funding → +0.01
        # açık pozisyon net zararı hedefi: 4.91 - 0.01 (funding) = 4.90
        self._set_open_loss(rec["pos_id"], "SOLUSDT", 4.90)
        # kapalı: realized -5.05 + 0.02 + 0.02 komisyon = 5.09
        self._add_closed(realized=-5.05, entry_comm=0.02, exit_comm=0.02)
        raw = self._total()
        # matematiksel toplam TAM 10.00 (4.90+0.01+5.09); float yönü
        # boyuta bağlı — epsilon'lu karşılaştırma her durumda tetikler
        self.assertGreaterEqual(raw, 10.0 - 1e-9)
        self.assertLess(raw, 10.0 + 1e-6)
        cyc = self.lc.risk_tick()
        self.assertIn({"action": "CANARY_RISK_HALTED"}, cyc["risk_actions"])
        self.assertEqual(self.lc.rm.status, "CANARY_RISK_HALTED")

    # ---- (5) check_order kural 5: tam -10,00'de yeni risk YOK ---------------

    def test_05_check_order_rejects_new_risk_at_exact_minus_10_00(self):
        rec = self._open("SOLUSDT", 49)
        self._set_open_loss(rec["pos_id"], "SOLUSDT", 4.91)
        self._add_closed(realized=-5.09)        # TAM -10.00 (float altı)
        raw = self._total()
        self.assertLess(raw, 10.0)              # kusur koşulu kanıtlandı
        with self.assertRaises(OrderRejected) as cm:
            self.lc.rm.check_order("ETHUSDT", 1, 10.0, self.clock())
        self.assertIn("CANARY_RISK_HALTED", str(cm.exception))
        self.assertEqual(self.lc.rm.status, "CANARY_RISK_HALTED")

    # ---- (6) -10'dan belirgin uzakta (10 - 1e-6): tetiklenMEZ ---------------

    def test_06_just_below_threshold_no_halt(self):
        rec = self._open("SOLUSDT", 49)
        self._set_open_loss(rec["pos_id"], "SOLUSDT", 4.90)
        self._add_closed(realized=-5.098999)    # toplam 9.999999
        self.assertLess(self._total(), 10.0 - 1e-7)
        cyc = self.lc.risk_tick()
        self.assertNotIn({"action": "CANARY_RISK_HALTED"}, cyc["risk_actions"])
        self.assertNotEqual(self.lc.rm.status, "CANARY_RISK_HALTED")

    # ---- (7) sabitler ve politika değişmedi ----------------------------------

    def test_07_constants_unchanged(self):
        self.assertEqual(MAX_CANARY_NET_LOSS, 10.0)
        self.assertEqual(MAX_POSITION_NET_LOSS, 5.0)
        self.assertEqual(_LOSS_EPS, 1e-9)


if __name__ == "__main__":
    unittest.main()
