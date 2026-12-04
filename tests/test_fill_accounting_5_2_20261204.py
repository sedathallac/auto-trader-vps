"""tests/test_fill_accounting_5_2_20261204.py — AŞAMA 5.2 §6/§7:
KOMİSYON, FILL MUHASEBESİ VE GERÇEK NET PNL — kalan regresyon senaryoları
+ 4 üretim pozisyonunun eski/yeni muhasebe karşılaştırması.

GÖREV EMRİ AŞAMA 5.2 kapsamı (Task 8 testinin KAPAMADIĞI senaryolar):
  §6  (m)  maker komisyonu — değer KAYITTAN gelir, oran VARSAYIMINDAN değil
           (userTrades maker/taker ayrımı olmadan komisyonu kaydın
           kendisinden toplar; maker oranı taker'dan FARKLI olsa bile
           doğru);
  §6  (p)  borsa/DB fill miktar uyuşmazlığı — userTrades qty toplamı ≠
           saklanan executedQty → kanıt YOK: UNKNOWN kalır, tahmin zararı
           korur, ENTRY_COMM_INCOMPLETE_HISTORY event'i üretilir;
  §6  (h)  ÇOKLU ÇIKIŞ fill'i — kapanış emri birden çok fill'le gerçekleşir
           → exit komisyonu TÜM fill'lerden TOPLANIR (strict matcher yolu,
           gerçek userTrades kayıtları);
  §6  (i)  exit RESULT yanıtı — newOrderRespType=RESULT çıkış yanıtı
           fills[]/commission TAŞIMAZ → exit_comm 0 DEĞİL, muhafazakâr
           taker tahmini + EXIT_COMM_ESTIMATED event (kök nedenin çıkış
           taraflı aynası; üretim 4 pozisyonda exit_cid dalı kullanılmadığı
           için gerçek komisyon matcher'dan gelmişti — teorik delik KAPALI).
  §7       4 üretim pozisyonu (ENA/BONK/SHIB/AAVE — 2026-11 kapanışlar):
           eski (entry_comm=0) ile düzeltilmiş (gerçek userTrades komisyonu)
           net PnL karşılaştırması. YALNIZCA TEST DB — üretim DB'ye
           backfill YASAK (görev emri §5). Sonuç: düzeltilmiş zarar DAHA
           BÜYÜK (alkalama kaldırılır); STRATEGY_NO_GO değişmez.

Tüm testler sentetik FakeExchange + geçici dizinlerde (ağ/gerçek emir YOK).
Üretim değerleri VPS salt-okunur sorgulardan (2026-12-04 kanıt dosyası).
"""
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain import TAKER_FEE_PCT
from tests.blok28_1_fake import T0, FakeClock, FakeExchange, make_canary, prime

H = 3600_000                    # saat (ms)
SYM = "ETHUSDT"
EST_RATE = TAKER_FEE_PCT / 100.0     # tahmin oranı (üretim taker varsayımı)
REAL_RATE = 0.001                     # fake'in GERÇEK oranı (farklı!)


class FillAccountingBase(unittest.TestCase):
    """Üretim modunda FakeExchange (RESULT respType — fills YOK)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.ex.resp_no_fills = True      # üretim: POST yanıtı fills TAŞIMAZ
        self.ex.commission_rate = REAL_RATE
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    # ---- yardımcılar -------------------------------------------------------

    def _open(self, notional=49.0, expect="FILLED"):
        rec = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * H,
                                self.clock(), notional=notional)[0]
        self.assertIn(expect, rec["result"])
        return rec["pos_id"]

    def _pos(self, pos_id):
        return self.lc.rm._pos(pos_id)

    def _entry_resp(self, pos_id):
        import json
        cid, rj = self.lc._entry_order_row(pos_id)
        return cid, json.loads(rj or "{}")

    def _probe(self):
        for pos in self.lc.rm.open_positions():
            self.lc._confirm_entry_commission(pos, self.clock())

    def _events(self, kind):
        return self.lc.rm.db.execute(
            "SELECT detail FROM risk_events WHERE kind=?",
            (kind,)).fetchall()


class TestExitCommFromResponse(FillAccountingBase):
    """_exit_comm_from_response birim sözleşmesi (0 YASAK — çıkış tarafı)."""

    def test_01_response_with_commission_uses_it(self):
        resp = {"commission": "0.031", "fills": []}
        self.assertAlmostEqual(
            self.lc._exit_comm_from_response(resp, 49.0, "C1", SYM),
            0.031, places=12)

    def test_02_response_with_fills_sums_them(self):
        resp = {"fills": [{"commission": "0.010"},
                          {"commission": "0.015"},
                          {"commission": "0.024"}]}
        self.assertAlmostEqual(
            self.lc._exit_comm_from_response(resp, 49.0, "C2", SYM),
            0.049, places=12)

    def test_03_result_response_estimates_never_zero(self):
        """KÖK NEDENİN ÇIKIŞ AYNASI: RESULT yanıtı (üretim) commission da
        fills[] da TAŞIMAZ → eski kod `... or 0` ile 0.0 üretirdi. Yeni
        sözleşme: taker tahmini (0 DEĞİL) + EXIT_COMM_ESTIMATED event."""
        resp = {"executedQty": "0.49", "avgPrice": "100.0"}  # fills YOK
        comm = self.lc._exit_comm_from_response(resp, 49.0, "C3", SYM)
        self.assertAlmostEqual(comm, 49.0 * EST_RATE, places=12)
        self.assertNotEqual(comm, 0.0)
        self.assertTrue(self._events("EXIT_COMM_ESTIMATED"))
        # 0 YALNIZCA maliyet tabanı 0 iken oluşur (notional 0 → tahmin 0);
        # eksik VERİ durumunda asla 0 ÜRETİLMEZ (yukarıdaki est yolu)
        comm2 = self.lc._exit_comm_from_response({}, 0.0, "C4", SYM)
        self.assertEqual(comm2, 0.0)


class TestExitScenarios(FillAccountingBase):
    """§6 (i) exit RESULT tahmini + (h) çoklu exit fill toplamı."""

    def test_10_exit_order_result_response_estimates_not_zero(self):
        """Kendi çıkış emrimiz FILLED döner (RESULT respType) →
        _check_flat_and_finalize exit_cid dalı: exit_comm = taker tahmini
        (0 DEĞİL — eski kod 0.0 yazardı), EXIT_COMM_ESTIMATED kaydı
        düşer, pozisyon CLOSED ile net muhasebe yazılır."""
        pos_id = self._open()
        pos = self._pos(pos_id)
        units = pos["units"]                 # 0.49 (49 USDT / 100)
        self.assertAlmostEqual(units, 0.49, places=9)
        self.lc._submit_exit(pos_id, abs(units), "test_exit_5_2")
        pos = self._pos(pos_id)
        self.assertEqual(pos["status"], "CLOSED")
        # tahmin: executedQty × avgPrice × taker oranı — fake'in GERÇEK
        # komisyonu (0.049) DEĞİL ama 0 DA DEĞİL
        est = units * 100.0 * EST_RATE
        self.assertAlmostEqual(pos["exit_comm"], est, places=12)
        self.assertNotEqual(pos["exit_comm"], 0.0)
        self.assertTrue(self._events("EXIT_COMM_ESTIMATED"))
        # net zarar tahmini exit komisyonunu İÇERİR (eski kod 0 yazardı)
        loss = self.lc.rm.position_net_loss(pos, self.clock())
        self.assertAlmostEqual(
            loss, -pos["realized"] + pos["entry_comm"] + est, places=12)

    def test_11_multi_exit_fill_commissions_summed(self):
        """Kapanış ÜÇ fill'le gerçekleşir (harici/manual kapanış — borsa
        flat, exit_client_id YOK) → strict matcher TÜM fill'lerin
        komisyonunu TOPLAR, fiyat VWAP ile yazılır."""
        pos_id = self._open()
        _cid, r = self._entry_resp(pos_id)
        executed = float(r["executedQty"])
        # borsa tarafında pozisyon harici kapandı
        self.ex.set_position(SYM, 0.0)
        # kapanış fill'leri: tek emir (orderId 8000), TERS yön (SELL),
        # tamamı positionSide=BOTH, toplam miktar == giriş executedQty
        self.clock.advance(H)
        parts = [(executed * 0.4, 100.0, 0.020),
                 (executed * 0.3, 101.0, 0.015),
                 (executed * 0.3, 102.0, 0.014)]
        for i, (q, p, c) in enumerate(parts):
            self.ex.trades.append({
                "time": int(self.clock()) + i, "symbol": SYM,
                "side": "SELL", "price": str(p), "qty": str(q),
                "commission": str(c), "buyer": False, "orderId": 8000,
                "tradeId": 9500 + i, "commissionAsset": "USDT",
                "positionSide": "BOTH", "maker": False})
        pos = self._pos(pos_id)
        self.assertTrue(self.lc._resolve_unexpected_flat(pos, {}))
        pos = self._pos(pos_id)
        self.assertEqual(pos["status"], "CLOSED")
        # komisyon = ÜÇ fill'in TOPLAMI (0.049) — tek fill'e düşmez
        self.assertAlmostEqual(pos["exit_comm"], 0.049, places=12)
        # VWAP: (0.196×100 + 0.147×101 + 0.147×102) / 0.49 = 100.9
        self.assertAlmostEqual(pos["exit_px"], 100.9, places=9)


class TestEntryScenarios(FillAccountingBase):
    """§6 (m) maker komisyonu + (p) borsa/DB miktar uyuşmazlığı."""

    def test_20_maker_fill_commission_from_record(self):
        """Maker fill: komisyon KAYITTAN gelir — taker oranı varsayımı
        KULLANILMAZ. Fake maker oranı 0.0002 (taker 0.001'den FARKLI)."""
        pos_id = self._open()
        _cid, r = self._entry_resp(pos_id)
        oid = r["orderId"]
        executed = float(r["executedQty"])
        maker_comm = 49.0 * 0.0002          # 0.0098 — taker'dan FARKLI
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": str(executed),
            "commission": str(maker_comm), "buyer": True, "orderId": oid,
            "tradeId": 9600, "commissionAsset": "USDT",
            "positionSide": "BOTH", "maker": True})
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        # KAYITTAKİ değer — tahmin (0.0245) da taker oranı (0.049) da DEĞİL
        self.assertAlmostEqual(pos["entry_comm"], maker_comm, places=12)
        self.assertNotAlmostEqual(pos["entry_comm"], 49.0 * EST_RATE,
                                  places=6)
        self.assertNotAlmostEqual(pos["entry_comm"], 49.0 * REAL_RATE,
                                  places=6)

    def test_21_qty_mismatch_keeps_unknown_and_events(self):
        """Borsa/DB uyuşmazlığı: userTrades fill miktarı saklanan
        executedQty ile TUTMAZ → kanıt YOK: CONFIRMED YAZILMAZ (UNKNOWN
        kalır), tahmin zararı korur, ENTRY_COMM_INCOMPLETE_HISTORY düşer."""
        pos_id = self._open()
        _cid, r = self._entry_resp(pos_id)
        oid = r["orderId"]
        executed = float(r["executedQty"])
        est = self._pos(pos_id)["entry_comm"]
        # geçmişte yalnız YARISI var (eksik/gecikmiş kayıt)
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": str(executed * 0.5),
            "commission": "0.0245", "buyer": True, "orderId": oid,
            "tradeId": 9700, "commissionAsset": "USDT",
            "positionSide": "BOTH"})
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "UNKNOWN")
        # sayısal değer DEĞİŞMEDİ (eksik kanıtla değer uydurulMAZ)
        self.assertAlmostEqual(pos["entry_comm"], est, places=12)
        self.assertTrue(self._events("ENTRY_COMM_INCOMPLETE_HISTORY"))
        # entry_fills defterine de YAZILMADI (kanıtsız fill işlenmez)
        self.assertEqual(
            self.lc.rm.db.execute(
                "SELECT COUNT(*) FROM entry_fills").fetchone()[0], 0)


# ---- §7: 4 üretim pozisyonu — eski/yeni muhasebe karşılaştırması -----------
# VPS salt-okunur kanıt (2026-12-04): positions + userTrades mutabakatı.
# entry_comm=0.0 (eski/yanlış) — gerçek giriş komisyonları userTrades'ten.
# exit_comm ve realized DB'de DOĞRU (matcher yolu çalışmıştı).

PROD_POSITIONS = [
    # (symbol, units, entry_px, exit_px, realized, exit_comm,
    #  funding_sum, real_entry_comm)
    ("ENAUSDT", 185.0, 0.10676, 0.10726, -0.09250000000000008,
     0.009921550000000001, 0.0, 0.0098753),
    ("1000BONKUSDT", 11752.0, 0.002143, 0.0021, 0.5053360000000008,
     0.0123396, -0.00310455, 0.01259226),
    ("1000SHIBUSDT", 10007.0, 0.003588, 0.003634, -0.460321999999996,
     0.01818271, 0.00332797, 0.01795255),
    ("AAVEUSDT", 0.3, 91.67, 95.92, -1.275, 0.014388, 0.01510026,
     0.01375050),
]
REAL_ENTRY_COMMS = [p[7] for p in PROD_POSITIONS]


class TestProductionReconciliation(unittest.TestCase):
    """§7: eski (entry_comm=0) vs düzeltilmiş net PnL — TEST DB üzerinde
    (üretim DB'sine backfill YASAK, görev emri §5). Düzeltilmiş muhasebe
    zararı DAHA BÜYÜK gösterir: eksik komisyon alkalaması KALDIRILIR.
    STRATEGY_NO_GO kararı bu çalışmadan DEĞİŞMEZ."""

    def _prod_db(self):
        """Üretim değerleriyle (entry_comm=0 — eski kusurlu kayıtlar)
        RiskManager kur; realized/exit_comm birebir üretim DB'sinden."""
        import canary_risk
        tmp = tempfile.TemporaryDirectory()
        rm = canary_risk.RiskManager(os.path.join(tmp.name, "prod.db"))
        rm.db.row_factory = sqlite3.Row   # ad-erişimli satırlar
        ts = T0
        for (sym, units, epx, xpx, realized, xcomm,
             funding, _real_ec) in PROD_POSITIONS:
            # realized üretim değeriyle BİREBİR: yön −1 (SHORT hepsi)
            self.assertAlmostEqual(
                -1 * units * (xpx - epx), realized, places=9,
                msg=f"{sym} realized çapraz doğrulaması")
            rm.db.execute(
                "INSERT INTO positions (symbol, direction, units, entry_px,"
                " entry_ts, entry_comm, entry_comm_status, status, exit_px,"
                " exit_ts, exit_comm, realized) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (sym, -1, units, epx, ts, 0.0, "UNKNOWN", "CLOSED",
                 xpx, ts + H, xcomm, realized))
            if funding != 0.0:
                rm.note_funding(rm.db.execute(
                    "SELECT last_insert_rowid()").fetchone()[0],
                    ts + H // 2, funding)
            ts += 10 * H
        rm.db.commit()
        return rm, tmp

    def test_30_old_accounting_matches_production_db(self):
        """Eski (kusurlu) muhasebe yeniden üretilir: net zarar =
        −realized + entry_comm(0!) + exit_comm − funding."""
        rm, tmp = self._prod_db()
        try:
            now = T0 + 100 * H
            for i, pos in enumerate(rm.db.execute(
                    "SELECT * FROM positions").fetchall()):
                loss = rm.position_net_loss(dict(pos), now)
                (_s, _u, _e, _x, realized, xcomm, funding,
                 _r) = PROD_POSITIONS[i]
                self.assertAlmostEqual(
                    loss, -realized + 0.0 + xcomm - funding, places=9)
        finally:
            tmp.cleanup()

    def test_31_corrected_accounting_increases_loss_by_real_comms(self):
        """Düzeltilmiş muhasebe: gerçek userTrades komisyonları
        (CONFIRMED) uygulandığında her pozisyonun net zararı TAM OLARAK
        eksik komisyon kadar BÜYÜR — alkalama kaldırılır."""
        rm, tmp = self._prod_db()
        try:
            now = T0 + 100 * H
            pos_ids = [r["pos_id"] for r in rm.db.execute(
                "SELECT pos_id FROM positions").fetchall()]
            old = [rm.position_net_loss(rm._pos(pid), now)
                   for pid in pos_ids]
            for pid, real_ec in zip(pos_ids, REAL_ENTRY_COMMS):
                self.assertTrue(rm.set_entry_comm(
                    pid, real_ec, "CONFIRMED", force=True))
            new = [rm.position_net_loss(rm._pos(pid), now)
                   for pid in pos_ids]
            for i, (o, n) in enumerate(zip(old, new)):
                self.assertAlmostEqual(
                    n - o, REAL_ENTRY_COMMS[i], places=9,
                    msg=f"{PROD_POSITIONS[i][0]} zarar farkı")
                self.assertGreater(n, o)    # zarar BÜYÜR — PnL iyileşmez
        finally:
            tmp.cleanup()

    def test_32_total_delta_equals_missing_commissions(self):
        """Toplam düzeltme = 4 pozisyonun eksik giriş komisyonları toplamı
        (0.05417061 USDT). Toplam zarar büyür; STRATEGY_NO_GO değişmez."""
        rm, tmp = self._prod_db()
        try:
            now = T0 + 100 * H
            old_total = rm.total_net_loss(now)
            pos_ids = [r["pos_id"] for r in rm.db.execute(
                "SELECT pos_id FROM positions").fetchall()]
            for pid, real_ec in zip(pos_ids, REAL_ENTRY_COMMS):
                rm.set_entry_comm(pid, real_ec, "CONFIRMED", force=True)
            new_total = rm.total_net_loss(now)
            self.assertAlmostEqual(
                new_total - old_total, sum(REAL_ENTRY_COMMS), places=9)
            self.assertAlmostEqual(sum(REAL_ENTRY_COMMS),
                                   0.05417061, places=8)
            self.assertGreater(new_total, old_total)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
