"""tests/test_entry_commission_accounting_20261202.py — GÖREV 8 §2 (P0):
GERÇEK İŞLEM MUHASEBESİ — giriş komisyonu kök nedeni ve düzeltme kanıtları.

KÖK NEDEN (kaynak kod):
  - canary_exchange.new_order newOrderRespType="RESULT" ile gönderir
    (canary_exchange.py:343) → Binance POST yanıtı fills[] TAŞIMAZ;
  - eski _on_entry_filled: comm = sum(... for f in resp.get("fills", []))
    → sum([]) = 0.0 yazılırdı → pozisyon zararı gerçek komisyonda ALKALANIRDI
    (canary_risk.position_net_loss entry_comm'i zarara ekler);
  - ikincil kusur: _apply_entry_fill_growth oranı entry_comm=0'dan türetirdi
    → ek fill'ler komisyonsuz büyürdü.

DÜZELTME SÖZLEŞMESİ (yerel, 2026-12-02):
  - 0 YASAK: fill verisi yoksa muhafazakâr taker tahmini yazılır
    (TAKER_FEE_PCT × notional) + entry_comm_status=UNKNOWN;
  - üç durum AYRI: CONFIRMED (gerçek fill'ler) / UNKNOWN (henüz
    doğrulanmadı, sayısal değer tahmin) / ESTIMATED (doğrulama terminal
    başarısız — USDT dışı varlık / kapanış);
  - fill kimliği (order_id, trade_id) idempotent: aynı fill yeniden
    işlenirse İKİNCİ KEZ komisyon EKLENMEZ (entry_fills PK);
  - doğrulama: salt-okunur userTrades + orderId eşleşmesi + miktar çapraz
    doğrulaması (eksik geçmiş → kanıt YOK);
  - USDT dışı komisyon varlığı OTOMATİK çevrilMEZ (kur verisi yok);
  - mevcut (canlı) pozisyon kayıtları DEĞİŞTİRİLMEZ — düzeltme yalnız
    YENİ fill'ler için; eski DB satırları yalnız UNKNOWN etiketi alır.

Üretim-gerçekçi mod: FakeExchange.resp_no_fills=True → POST/query
yanıtlarından fills[] KALDIRILIR, userTrades kayıtları orderId/tradeId/
commissionAsset TAŞIR (üretimdeki ayrım birebir). commission_rate=0.001
(üretim taker %0.05'ten FARKLI) → tahmin ile gerçek değer AYIRT EDİLİR.

Tüm testler sentetik FakeExchange + geçici dizinlerde (ağ/gerçek emir YOK).
"""
import json
import os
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


class EntryCommBase(unittest.TestCase):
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
        cid, rj = self.lc._entry_order_row(pos_id)
        return cid, json.loads(rj or "{}")

    def _probe(self):
        """Doğrulama döngüsünü kadans beklemeden ÇAĞIR (risk_tick'teki
        adımın birebir gövdesi — 60s kapısı test süresini katlamasın)."""
        for pos in self.lc.rm.open_positions():
            self.lc._confirm_entry_commission(pos, self.clock())

    def _tick(self):
        self.clock.advance(61_000)        # probe kadansını aş
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
        return self.lc.risk_tick()

    def _events(self, kind):
        return self.lc.rm.db.execute(
            "SELECT detail FROM risk_events WHERE kind=?",
            (kind,)).fetchall()


class TestMandatoryScenarios(EntryCommBase):
    """GÖREV 8 §2 zorunlu 8 senaryosu."""

    # ---- (1) TEK FILL -------------------------------------------------------

    def test_01_single_fill_estimate_then_confirm(self):
        """Tek fill: POST fills YOK → tahmin + UNKNOWN (0 DEĞİL);
        userTrades'ten doğrulanınca KESİN değer + CONFIRMED."""
        pos_id = self._open()
        pos = self._pos(pos_id)
        # kök neden kanıtı: eski kod buraya 0.0 yazardı
        self.assertAlmostEqual(pos["entry_comm"],
                               49.0 * EST_RATE, places=12)
        self.assertNotEqual(pos["entry_comm"], 0.0)
        self.assertEqual(pos["entry_comm_status"], "UNKNOWN")
        self.assertTrue(self._events("ENTRY_COMM_ESTIMATED"))
        # userTrades'te TEK gerçek fill (üretim modunda orderId taşır)
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(pos["entry_comm"],
                               49.0 * REAL_RATE, places=12)
        self.assertTrue(self._events("ENTRY_COMM_CONFIRMED"))

    # ---- (2) BİR EMİRDE ÇOKLU FILL ------------------------------------------

    def test_02_multi_fill_single_order_sums_all(self):
        """Bir emirde çoklu fill: ÜÇ fill'in komisyonu doğru TOPLANIR."""
        pos_id = self._open()
        _cid, r = self._entry_resp(pos_id)
        oid = r["orderId"]
        executed = float(r["executedQty"])
        # otomatik tek-fill kaydını ÜÇ parçalı gerçek çoklu fill'e böl
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        parts = [(executed * 0.2, 0.010),
                 (executed * 0.3, 0.015),
                 (executed * 0.5, 0.024)]
        for i, (q, c) in enumerate(parts):
            self.ex.trades.append({
                "time": int(self.clock()) + i, "symbol": SYM,
                "side": "BUY", "price": "100.0", "qty": str(q),
                "commission": str(c), "buyer": True, "orderId": oid,
                "tradeId": 9000 + i, "commissionAsset": "USDT",
                "positionSide": "BOTH"})
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(pos["entry_comm"], 0.049, places=12)
        totals = self.lc.rm.entry_fill_totals(oid)
        self.assertEqual(totals["fills"], 3)       # hepsi kaydedildi
        self.assertAlmostEqual(totals["commission"], 0.049, places=12)

    # ---- (3) KISMİ FILL -----------------------------------------------------

    def test_03_partial_fill_commission_only_filled_part(self):
        """Kısmi fill: komisyon yalnız DOLAN miktar üzerinden — hedef
        değil. IOC benzeri kalıcı kısmi (borsada kalan iptal edilir)."""
        self.ex.partial_fill_qty["C281E1"] = 0.2   # 0.49 hedefin 0.2'si
        rec = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * H,
                                self.clock(), notional=49.0)[0]
        self.assertIn("PARTIALLY_FILLED", rec["result"])
        self._tick()      # çözümleme döngüsü: fill deftere işlenir+kalan iptal
        poss = self.lc.rm.open_positions()
        self.assertEqual(len(poss), 1)
        pos_id = poss[0]["pos_id"]
        pos = self._pos(pos_id)
        self.assertAlmostEqual(pos["units"], 0.2, places=9)
        # tahmin yalnız DOLAN kısmın notional'ı üzerinden: 0.2×100×%0.05
        self.assertAlmostEqual(pos["entry_comm"],
                               0.2 * 100 * EST_RATE, places=12)
        self.assertEqual(pos["entry_comm_status"], "UNKNOWN")
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(pos["entry_comm"],
                               0.2 * 100 * REAL_RATE, places=12)

    def test_03b_partial_fill_growth_then_full_confirm(self):
        """Kısmi fill BÜYÜMESİ (eski kusurun birebir kanıtı): legacy
        entry_comm=0 satırında oran 0 olurdu → ek fill KOMİSYONSUZ
        büyürdü. Yeni sözleşme: oran bilinmiyorsa taker tahmini; büyüme
        UNKNOWN'a düşer; doğrulama TÜM fill'leri yeniden toplar."""
        pos_id = self._open()
        cid, r = self._entry_resp(pos_id)
        # LEGACY simülasyonu: eski kusurlu satır (entry_comm=0 — üretimdeki
        # RESULT respType kurbanı) + büyüme
        self.lc.rm.db.execute(
            "UPDATE positions SET entry_comm=0 WHERE pos_id=?", (pos_id,))
        self.lc.rm.db.commit()
        grown = dict(r, executedQty="0.79", avgPrice="100.0",
                     cumQuote="79.0", status="FILLED")
        self.lc._apply_entry_fill_growth(cid, SYM, pos_id, grown)
        pos = self._pos(pos_id)
        self.assertAlmostEqual(pos["units"], 0.79, places=9)
        # ESKİ DAVRANIŞTA 0 KALIRDI → kanıt: delta 0.30×100 için tahmin
        self.assertAlmostEqual(pos["entry_comm"],
                               30.0 * EST_RATE, places=12)
        self.assertEqual(pos["entry_comm_status"], "UNKNOWN")
        # geçmişte TOPLAM 0.79 fill → doğrulama KESİN toplam yazar
        oid = r["orderId"]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.30", "commission": "0.030",
            "buyer": True, "orderId": oid, "tradeId": 9100,
            "commissionAsset": "USDT", "positionSide": "BOTH"})
        self.lc._db_execute(
            "UPDATE live_orders SET result=? WHERE client_id=?",
            (json.dumps(grown), cid))
        self.lc.db.commit()
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(pos["entry_comm"], 0.049 + 0.030,
                               places=12)

    # ---- (4) AYNI FİLL YENİDEN İŞLENMESİ ------------------------------------

    def test_04_same_fill_reprocessed_no_double_count(self):
        """İdempotency: aynı fill yeniden işlenirse komisyon İKİNCİ KEZ
        eklenmez (fill kimliği PK + CONFIRMED koruması)."""
        pos_id = self._open()
        _cid, r = self._entry_resp(pos_id)
        oid = r["orderId"]
        self._probe()
        before = self._pos(pos_id)["entry_comm"]
        totals_before = self.lc.rm.entry_fill_totals(oid)
        # doğrulama döngüsünü ÜÇ kez daha çalıştır (yeniden işlem)
        for _ in range(3):
            self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(pos["entry_comm"], before, places=12)
        totals = self.lc.rm.entry_fill_totals(oid)
        self.assertEqual(totals["fills"], totals_before["fills"])
        self.assertAlmostEqual(totals["commission"],
                               totals_before["commission"], places=12)
        # risk_tick kadansı üzerinden de (tam üretim yolu)
        self._tick()
        self._tick()
        self.assertAlmostEqual(self._pos(pos_id)["entry_comm"], before,
                               places=12)

    # ---- (5) GECİKMELİ userTrades CevABI ------------------------------------

    def test_05_delayed_user_trades_confirms_later(self):
        """Gecikmeli cevap: ilk denemede geçmiş YOK → UNKNOWN kalır (tahmin
        zararı korur); fill geç gelirse SONRAKİ döngüde doğrulanır."""
        pos_id = self._open()
        self.ex.trades = []             # henüz userTrades'te YOK
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "UNKNOWN")
        self.assertAlmostEqual(pos["entry_comm"], 49.0 * EST_RATE,
                               places=12)   # tahmin ZARARI KORUR (0 değil)
        _cid, r = self._entry_resp(pos_id)
        oid = r["orderId"]
        # fill geç geldi (borsa gecikmesi)
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": str(r["executedQty"]),
            "commission": str(49.0 * REAL_RATE), "buyer": True,
            "orderId": oid, "tradeId": 9200, "commissionAsset": "USDT",
            "positionSide": "BOTH"})
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(pos["entry_comm"], 49.0 * REAL_RATE,
                               places=12)

    # ---- (6) USDT DIŞI KOMİSYON VARLIĞI --------------------------------------

    def test_06_non_usdt_commission_asset_not_converted(self):
        """Komisyon USDT dışı varlıkla (BNB) gelirse: OTOMATİK kur çevrimi
        YOK → tahmin kalır, ESTIMATED etiketiyle (kalıcı, görünür)."""
        pos_id = self._open()
        _cid, r = self._entry_resp(pos_id)
        oid = r["orderId"]
        self.ex.trades = []             # BNB'lik fill'le değiştir
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": str(r["executedQty"]),
            "commission": "0.0095", "buyer": True, "orderId": oid,
            "tradeId": 9300, "commissionAsset": "BNB",
            "positionSide": "BOTH"})
        self._probe()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "ESTIMATED")
        # sayısal değer TAHMİN olarak kaldı — BNB→USDT çevrimi YAPILMADI
        self.assertAlmostEqual(pos["entry_comm"], 49.0 * EST_RATE,
                               places=12)
        self.assertTrue(self._events("ENTRY_COMM_NON_USDT"))

    # ---- (7) FILL GEÇMİŞİ HİÇ BULUNAMAMASI -----------------------------------

    def test_07_fill_history_never_found_safe_behavior(self):
        """Fill geçmişi HİÇ yok: UNKNOWN + tahmin (0 DEĞİL) → risk zararı
        tahminle muhafazakâr; kapanınca ESTIMATED'a emekli (kalıcı etiket)."""
        pos_id = self._open()
        self.ex.trades = []
        self._probe()
        self._tick()                    # cadence üzerinden de dene
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "UNKNOWN")
        est = 49.0 * EST_RATE
        self.assertAlmostEqual(pos["entry_comm"], est, places=12)
        # GÜVENLİ DAVRANIŞ kanıtı: pozisyon net zarari tahmini İÇERİR
        # (eski kod 0 yazardı → zarar alkalanırdı)
        loss = self.lc.rm.position_net_loss(pos, self.clock())
        self.assertAlmostEqual(loss, est, places=12)
        # kapanış → doğrulama penceresi kapandı → ESTIMATED (değer aynı)
        self.lc.rm.close_position(pos_id, 100.0, self.clock(),
                                  exit_comm=0.049)
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "ESTIMATED")
        self.assertAlmostEqual(pos["entry_comm"], est, places=12)

    # ---- (8) ENTRY + EXIT KOMİSYONU NET PnL'DE YALNIZ BİR KEZ -----------------

    def test_08_entry_exit_commission_once_in_net_pnl(self):
        """Entry + exit komisyonu + funding net PnL'ye YALNIZ BİR KEZ
        girer; yeniden doğrulama değeri DEĞİŞTİRMEZ."""
        pos_id = self._open()
        _cid, _r = self._entry_resp(pos_id)
        self._probe()                   # entry_comm → CONFIRMED 0.049
        entry_comm = self._pos(pos_id)["entry_comm"]
        self.assertAlmostEqual(entry_comm, 49.0 * REAL_RATE, places=12)
        # funding: -0.01 (ödenmiş → zarara +0.01)
        self.lc.rm.note_funding(pos_id, self.clock(), -0.01)
        # kapanış: exit komisyonu GERÇEK (0.049)
        self.lc.rm.close_position(pos_id, 90.0, self.clock(),
                                  exit_comm=0.049)
        pos = self._pos(pos_id)
        # realized = 0.49 × (90-100) = -4.9 → zarar 4.9
        self.assertAlmostEqual(pos["realized"], -4.9, places=9)
        # NET ZARAR = realized + entry_comm + exit_comm + funding (BİR KEZ)
        loss = self.lc.rm.position_net_loss(pos, self.clock())
        expected = 4.9 + entry_comm + 0.049 + 0.01
        self.assertAlmostEqual(loss, expected, places=12)
        # entry_fills defteri position_net_loss'a ASLA doğrudan girmez
        # (yalnız positions.entry_comm üzerinden — çift sayım kapalı)
        self.assertAlmostEqual(
            self.lc.rm.total_net_loss(self.clock()), expected, places=12)
        # kapatılmış pozisyonda yeniden doğrulama → değer DEĞİŞMEZ
        self._probe()
        pos = self._pos(pos_id)
        self.assertAlmostEqual(pos["entry_comm"], entry_comm, places=12)
        self.assertAlmostEqual(
            self.lc.rm.total_net_loss(self.clock()), expected, places=12)


class TestAccountingUnits(unittest.TestCase):
    """Muhasese primitiflerinin birim kanıtları (risk modülü)."""

    def _rm(self):
        import canary_risk
        with tempfile.TemporaryDirectory() as td:
            return canary_risk.RiskManager(
                os.path.join(td, "r.db")), td

    def test_note_entry_fill_idempotent(self):
        """(order_id, trade_id) PK: aynı fill ikinci kez SATIR AÇMAZ."""
        import canary_risk
        with tempfile.TemporaryDirectory() as td:
            rm = canary_risk.RiskManager(os.path.join(td, "r.db"))
            self.assertEqual(rm.note_entry_fill(
                5001, 7001, commission=0.01, qty=0.2), 1)   # yeni
            self.assertEqual(rm.note_entry_fill(
                5001, 7001, commission=0.01, qty=0.2), 0)   # yinelenen
            t = rm.entry_fill_totals(5001)
            self.assertEqual((t["fills"], t["commission"]), (1, 0.01))

    def test_set_entry_comm_confirmed_never_overwritten(self):
        """CONFIRMED değer asla ezilmez (force'suz); force yalnız büyüme."""
        import canary_risk
        with tempfile.TemporaryDirectory() as td:
            rm = canary_risk.RiskManager(os.path.join(td, "r.db"))
            pid = rm.open_position("ETHUSDT", 1, 49.0, 100.0, T0,
                                   entry_comm=0.049,
                                   entry_comm_status="CONFIRMED")
            self.assertFalse(rm.set_entry_comm(pid, 0.9, "UNKNOWN"))
            pos = rm._pos(pid)
            self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
            self.assertAlmostEqual(pos["entry_comm"], 0.049, places=12)
            # force (büyüme yolu) yazar — sonraki doğrulama düzeltir
            self.assertTrue(rm.set_entry_comm(pid, 0.06, "UNKNOWN",
                                               force=True))
            self.assertEqual(rm._pos(pid)["entry_comm_status"], "UNKNOWN")

    def test_legacy_db_migration_labels_unknown(self):
        """Eski DB (sütunsuz) → geçiş sütun ekler; eski satırın 0'ı
        YENİDEN YAZILMAZ, yalnız UNKNOWN etiketi alır."""
        import canary_risk
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "legacy.db")
            db = sqlite3_connect(db_path)
            db.executescript(
                "CREATE TABLE positions (pos_id INTEGER PRIMARY KEY "
                "AUTOINCREMENT, symbol TEXT NOT NULL, direction INTEGER "
                "NOT NULL, units REAL NOT NULL, entry_px REAL NOT NULL, "
                "entry_ts INTEGER NOT NULL, entry_comm REAL NOT NULL "
                "DEFAULT 0, status TEXT NOT NULL DEFAULT 'OPEN', "
                "exit_px REAL, exit_ts INTEGER, exit_comm REAL, "
                "realized REAL NOT NULL DEFAULT 0);")
            db.execute("INSERT INTO positions (symbol, direction, units,"
                       " entry_px, entry_ts, entry_comm, status, realized)"
                       " VALUES ('ETHUSDT', 1, 0.49, 100.0, ?, 0, 'OPEN',"
                       " 0)", (T0,))
            db.commit()
            db.close()
            rm = canary_risk.RiskManager(db_path)      # geçiş burada
            pos = rm._pos(1)
            self.assertEqual(pos["entry_comm"], 0)     # değer DOKUNULMADI
            self.assertEqual(pos["entry_comm_status"], "UNKNOWN")


class TestRestartReconciliation(EntryCommBase):
    """GÖREV 9 §3: restart sonrası muhasebe yeniden kurulumu.

    Süreç kapanıp aynı DB ile yeniden açıldığında: (1) UNKNOWN tahmini
    AYNEN korunur (restart tek başına doğrulama İCAT ETMEZ); (2) kalıcı
    emir satırı + userTrades kanıtıyla probe CONFIRMED'a ulaşır;
    (3) entry_fills defteri yeniden işlemde ÇOĞALMAZ (PK idempotensi
    süreçler arası da geçerli — DB'ye yazılıdır)."""

    def test_restart_probe_confirms_without_double_count(self):
        pos_id = self._open()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "UNKNOWN")
        est = pos["entry_comm"]
        self.assertAlmostEqual(est, 49.0 * EST_RATE, places=9)
        # --- YENİDEN BAŞLATMA: eski süreç kapanır, aynı DB yeni süreç ---
        db_dir = self.tmp.name
        self.lc.stop()
        self.lc = make_canary(db_dir, self.ex)
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
        prime(self.lc)
        pos2 = self._pos(pos_id)
        # restart MUHASEBEYİ DEĞİŞTİRMEZ: tahmin + UNKNOWN aynen durur
        self.assertEqual(pos2["entry_comm_status"], "UNKNOWN")
        self.assertAlmostEqual(pos2["entry_comm"], est, places=9)
        # --- kalıcı kanıtla doğrulama ---
        self._probe()
        pos3 = self._pos(pos_id)
        self.assertEqual(pos3["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(pos3["entry_comm"], 49.0 * REAL_RATE,
                               places=9)
        # --- defter süreçler arası idempotent ---
        n = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM entry_fills").fetchone()[0]
        self.assertGreaterEqual(n, 1)
        self._probe()
        self._probe()
        n2 = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM entry_fills").fetchone()[0]
        self.assertEqual(n, n2, msg="restart sonrası yeniden işlem "
                                    "entry_fills'i çoğalttı")
        pos4 = self._pos(pos_id)
        self.assertAlmostEqual(pos4["entry_comm"], 49.0 * REAL_RATE,
                               places=9)


def sqlite3_connect(p):
    import sqlite3
    return sqlite3.connect(p)


if __name__ == "__main__":
    unittest.main()
