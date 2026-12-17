"""CANARY P1-B2 2026-12-17 — KORUMA YERLEŞİMİ TOCTOU YARIŞ KAPANIŞI.

Bağımsız kabul denetimi (2026-12-17, e22d9fa) bulgusu: iki thread
  canary-strategy → _on_entry_filled → _place_protection
  canary-risk     → _verify_protections_one → _recover_lost_protection
                                                      → _place_protection
AYNI deterministik cid (C281P{pos_id}) için, O_INTENT yazımı ile POST
yanıtı arasındaki pencerede eşzamanlı yerleşim başlatabiliyordu: risk
thread'i stratejinin henüz borsaya ulaşmamış POST'unu 'emir yok' (-2011)
olarak yorumlayıp İKİNCİ POST'u gönderebiliyordu (GET kontrolü tek başına
yeterli kanıt DEĞİL — denetim bulgusu B2).

Düzeltme (bu dosyanın kanıtladığı sözleşme):
  R1. Yerleşim zincirinin TAMAMI (durum okuma → imzalı GET → intent/cid
      yazımı → POST → borsa kabul kaydı) process-içi TEK
      _protection_placement_lock (RLock) altında; iki eşzamanlı worker
      aynı koruma için ikinci POST ÜRETEMEZ — kaybeden taraf kilidi
      aldıktan sonra durumu YENİDEN okur ve kazananın emrini BULUP
      YENİDEN KULLANIR.
  R2. POST timeout / belirsiz yanıt (UnknownResult, 'uygulandı ama yanıt
      yok') → P_PENDING; sonraki tur ÖNCE imzalı GET ile mevcut emri
      BULUR → ikinci POST YOK.
  R3. Farklı pozisyonların yerleşimleri global kilitle SERİLEŞİR —
      çapraz parametre bulaşması / kayıt karışması YOK.
  R4. Kurtarma yeniden-kontrol sorgusu okunamazsa (API hatası) kurtarma
      YAPILMAZ (fail-closed), protection_unverifiable latch KORUNUR.

Determinizm: zamanlama şansına dayanmaz — tüm eşzamanlılık
threading.Event bariyerleriyle kontrol edilir (test_db_cursor_race
deseni). FakeExchange + izole TemporaryDirectory DB; ağ çağrısı YOK,
gerçek emir YOK.
"""
import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_exchange import BinanceApiError          # noqa: E402
from canary_live import P_PENDING, P_VERIFIED, X_NONE  # noqa: E402
from tests.blok28_1_fake import (T0, FakeClock, FakeExchange,  # noqa: E402
                                 make_canary, open_one, prime)

BAR = 4 * 3600 * 1000
SYM = "ETHUSDT"          # tick 0.01, mark 100, stop 95.05 (fixture matematiği)
SYM2 = "SOLUSDT"         # ikinci pozisyon (tick 0.01) — izolasyon testi
CID1 = "C281P1"
CID2 = "C281P2"
BAR_TS = T0 + 4 * 3600_000              # open_one'un varsayılan bar damgası


def run_in_thread(results, key, fn):
    """Thread gövdesi: istisna YUTULMAZ — sonuç kaydına hata olarak yazılır
    (join sonrası assert ile görünür olur)."""
    def _run():
        try:
            results[key] = {"ok": True, "value": fn()}
        except BaseException as e:              # noqa: B036 — test kanıtı
            results[key] = {"ok": False, "error": e}
    return _run


class RaceBase(unittest.TestCase):
    """Kurulum: doğrulanmış korumalı LONG pozisyon (pos_id=1)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()

    def _algo_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_algo_order"]

    def _events(self, kind):
        rows = self.lc.rm.db.execute(
            "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()
        return [r[0] for r in rows]

    def _params(self, cid):
        o = self.lc._order_row(cid)
        return o, (json.loads(o["params"]) if o and o.get("params") else {})

    def _tick(self):
        self.clock.advance(60_000)          # 30s koruma kadansını aş
        self.lc.risk_tick()


class TestConcurrentPlacementSinglePost(RaceBase):

    def test_r1_strategy_midpost_recovery_reuses_existing(self):
        """R1 — ana yarış: strateji thread'i POST'un ORTASINDA bloklanmışken
        risk thread'i doğrulama turuna girer ('absent' kararı kilitsiz
        GET'le verilir), kurtarma yerleşim kilidine TAKILIR; strateji
        tamamladığında MEVCUT emri bulup yeniden kullanır — TOPLAM TEK
        POST, mükerrer stop YOK."""
        post_entered = threading.Event()    # strateji POST'un içinde
        release_post = threading.Event()    # ana test serbest bırakır
        b_queried = threading.Event()       # risk thread'i sorguya vardı
        orig_post = self.ex.new_algo_order
        orig_query = self.ex.query_algo_order

        def hooked_post(symbol, side, type_, trigger_price, **kw):
            post_entered.set()
            release_post.wait(timeout=10)   # POST borsaya ULAŞMADI
            # (algo henüz borsaya kayıtlı değil)
            return orig_post(symbol, side, type_,
                             trigger_price, **kw)

        def hooked_query(symbol=None, algo_id=None, client_algo_id=None):
            if post_entered.is_set() and not release_post.is_set():
                b_queried.set()             # risk thread'inin kilitsiz
            return orig_query(symbol=symbol, algo_id=algo_id,  # sorgusu
                              client_algo_id=client_algo_id)

        self.ex.new_algo_order = hooked_post
        self.ex.query_algo_order = hooked_query
        results = {}
        try:
            # canary-strategy yolu: TAM giriş zinciri (try_entry → fill →
            # _on_entry_filled → _place_protection → POST blokta)
            tA = threading.Thread(target=run_in_thread(
                results, "a",
                lambda: self.lc.try_entry(SYM, 1, 100.0, BAR_TS, T0)),
                name="canary-strategy")
            tA.start()
            self.assertTrue(post_entered.wait(timeout=5),
                            "strateji thread'i POST'a ulaşmadı")
            # bu noktada kanıtlanabilir ara durum: pozisyon açık, emir
            # satırı INTENT, cid yazılı, borsada algo HENÜZ YOK
            self.assertEqual(self.lc._order_row(CID1)["status"], "INTENT")
            self.assertNotIn(CID1, self.ex.algos)
            # canary-risk yolu: periyodik doğrulama (tek pozisyonluk gövde
            # — üretimde risk_tick → _verify_protections buraya çağırır)
            tB = threading.Thread(target=run_in_thread(
                results, "b",
                lambda: self.lc._verify_protections_one(
                    self.lc.rm._pos(1), T0)),
                name="canary-risk")
            tB.start()
            # risk thread'i 'absent' kararını verdi (-2011 sorgusu) ve
            # kurtarma yerleşim kilidine girdi
            self.assertTrue(b_queried.wait(timeout=5),
                            "risk thread'i sorguya ulaşmadı")
            tB.join(1.0)
            self.assertTrue(tB.is_alive(),
                            "risk thread'i kilidi beklemeli (serileştirme "
                            "kanıtı) — strateji hâlâ POST içinde")
            # POST henüz UÇUŞTA: fake kaydı orig_post İÇİNDE yapılır —
            # borsada algo YOK, post_calls kaydı da YOK
            self.assertEqual(len(self._algo_posts()), 0)
            self.assertNotIn(CID1, self.ex.algos)
            # stratejinin POST'unu serbest bırak → kayıt + kabul yazımı
            release_post.set()
            tA.join(timeout=10)
            tB.join(timeout=10)
            self.assertFalse(tA.is_alive())
            self.assertFalse(tB.is_alive())
        finally:
            self.ex.new_algo_order = orig_post
            self.ex.query_algo_order = orig_query
        for k in ("a", "b"):
            self.assertTrue(results[k]["ok"],
                            f"thread {k} istisna üretti: "
                            f"{results[k].get('error')!r}")
        # --- nihai kanıtlar: TEK POST, mevcut emir yeniden kullanıldı ---
        self.assertEqual(len(self._algo_posts()), 1,
                         "mükerrer stop: ikinci POST üretildi")
        self.assertFalse(results["b"]["value"],
                         "kurtarma turu doğrulanmış SAYILMAZ (fail-closed)")
        self.assertIn(CID1, self.ex.algos)
        self.assertEqual(float(self.ex.algos[CID1]["triggerPrice"]), 95.05)
        # strateji thread'i kabul edilen emri kayda aldı (ECHO + algo kimliği)
        o, want = self._params(CID1)
        self.assertEqual(o["status"], "NEW")
        self.assertEqual(want.get("triggerPriceSource"), "exchange_echo")
        self.assertTrue(want.get("exchangeAlgoId"))
        # risk thread'i kurtarma YENİDEN KONTROLÜNDE mevcut emri buldu
        skips = self._events("PROTECTION_PLACE_SKIPPED_EXISTING")
        self.assertTrue(any("recovery_recheck" in s for s in skips),
                        f"recovery_recheck yolu kanıtlanamadı: {skips}")
        # ikinci POST denemesi → PROTECTION_RETRY olayı da YOK
        self.assertEqual(len(self._events("PROTECTION_RETRY")), 0)
        # koruma gerçekten sağlam: sonraki tur tek sorguyla doğrular
        self._tick()
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_VERIFIED)
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "0")


class TestAmbiguousPostTimeout(RaceBase):

    def test_r2_timeout_applied_retry_gets_existing_no_second_post(self):
        """R2 — POST timeout (emir UYGULANDI, yanıt alınamadı:
        UnknownResult) → P_PENDING; sonraki tur ÖNCE imzalı GET ile
        mevcut emri BULUR → ikinci POST YOK, P_VERIFIED, çıkış YOK."""
        self.ex.timeout_client_ids = {CID1}     # uygula + UnknownResult
        rec = open_one(self.lc, SYM, 1)
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(len(self._algo_posts()), 1)
        # belirsiz sonuç: emir borsada YAŞIYOR ama kayıt UNKNOWN/PENDING
        self.assertIn(CID1, self.ex.algos)
        self.assertEqual(self.lc._order_row(CID1)["status"], "UNKNOWN")
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_PENDING)
        self.assertEqual(len(self._events("PROTECTION_RETRY")), 0)
        # sonraki risk turu: retry kümesi UNKNOWN'ı kapsar → doğrulama
        # ÖNCE GET ile mevcut emri bulur (körlemesine yeniden POST YOK)
        self._tick()
        self.assertEqual(len(self._algo_posts()), 1,
                         "timeout sonrası ikinci POST YOK")
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_VERIFIED)
        self.assertEqual(len(self._events("PROTECTION_RETRY")), 0)
        self.assertEqual(self.lc._live_pos_row(1)["exit_status"], X_NONE)
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "0")


class TestDifferentPositionsIsolated(RaceBase):

    def test_r3_global_lock_positions_do_not_corrupt_each_other(self):
        """R3 — farklı pozisyonların yerleşimleri global kilitle serileşir:
        pos1'in POST'u ortasında blokluken pos2'nin yerleşimi KİLİTTE
        bekler; sonra İKİSİ DE kendi doğrusal kaydıyla tamamlanır (çapraz
        bulaşma / karışmış params YOK).

        Notional: toplam cap 100 USDT → 50 + 49 (iki-pozisyon testlerinin
        kanonik boyutları — test_operational_two_position_cap deseni)."""
        rec1 = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * 3600_000,
                                 self.lc._now(), notional=50)[0]
        rec2 = self.lc.try_entry(SYM2, 1, 100.0, T0 + 5 * 3600_000,
                                 self.lc._now(), notional=49)[0]
        self.assertEqual(rec1["result"], "FILLED")
        self.assertEqual(rec2["result"], "FILLED")
        self.assertEqual(len(self._algo_posts()), 2)
        # korumalar borsada kayboldu (yeniden yerleşim senaryosu)
        del self.ex.algos[CID1]
        del self.ex.algos[CID2]
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self.lc._update_live_pos(2, protection_status=P_PENDING)
        post_entered = threading.Event()
        release_post = threading.Event()
        orig_post = self.ex.new_algo_order

        def hooked_post(symbol, side, type_, trigger_price, **kw):
            if kw.get("client_algo_id") == CID1:
                post_entered.set()             # yalnız pos1'in POST'u
                release_post.wait(timeout=10)  # ortasında bloklanır
            return orig_post(symbol, side, type_, trigger_price, **kw)

        self.ex.new_algo_order = hooked_post
        results = {}
        try:
            tA = threading.Thread(target=run_in_thread(
                results, "a",
                lambda: self.lc._place_protection(1, self.lc._now())),
                name="canary-risk-A")
            tA.start()
            self.assertTrue(post_entered.wait(timeout=5))
            tB = threading.Thread(target=run_in_thread(
                results, "b",
                lambda: self.lc._place_protection(2, self.lc._now())),
                name="canary-risk-B")
            tB.start()
            tB.join(1.0)
            self.assertTrue(tB.is_alive(),
                            "pos2 yerleşimi kilidi beklemeli (serileştirme)")
            self.assertNotIn(CID2, self.ex.algos,
                             "kilit tutulurken pos2 POST'u üretemez")
            release_post.set()
            tA.join(timeout=10)
            tB.join(timeout=10)
            self.assertFalse(tA.is_alive())
            self.assertFalse(tB.is_alive())
        finally:
            self.ex.new_algo_order = orig_post
        for k in ("a", "b"):
            self.assertTrue(results[k]["ok"],
                            f"thread {k} istisna üretti: "
                            f"{results[k].get('error')!r}")
        # iki yeniden yerleşim + ilk ikisi = 4 POST; HER pozisyon KENDİ
        # kaydıyla (cid ↔ pos_id ↔ params birebir, bulaşma YOK)
        self.assertEqual(len(self._algo_posts()), 4)
        for cid, pos_id in ((CID1, 1), (CID2, 2)):
            o, want = self._params(cid)
            self.assertEqual(o["pos_id"], pos_id, f"{cid} pos_id bulaştı")
            self.assertEqual(o["status"], "NEW")
            pos = self.lc.rm._pos(pos_id)
            self.assertAlmostEqual(float(want["contractQty"]),
                                   float(pos["units"]), places=8,
                                   msg=f"{cid} sözleşme miktarı bulaştı")
            self.assertTrue(want.get("exchangeAlgoId"))
            self.assertEqual(
                self.lc._live_pos_row(pos_id)["protection_status"],
                P_VERIFIED)
        # iki emir birbirinden FARKLI borsa algo kimlikleri
        _, w1 = self._params(CID1)
        _, w2 = self._params(CID2)
        self.assertNotEqual(w1["exchangeAlgoId"], w2["exchangeAlgoId"])


class TestRecoveryRecheckFailClosed(RaceBase):

    def test_r4_recheck_query_error_no_recovery_latch_preserved(self):
        """R4 — kurtarma yeniden-kontrol sorgusu okunamazsa (-2015 ailesi,
        -2011 DEĞİL) kurtarma YAPILMAZ: görünür olay + mevcut stop DEĞİŞMEDİ
        + protection_unverifiable latch KORUNUR (fail-closed)."""
        open_one(self.lc, SYM, 1)
        self.assertEqual(len(self._algo_posts()), 1)
        orig_open = self.ex.open_algo_orders
        orig_query = self.ex.query_algo_order

        def stale_listing(symbol=None):
            return []                        # bayat/eksik sayfa

        def failing_query(symbol=None, algo_id=None, client_algo_id=None):
            raise BinanceApiError(-2015, "Invalid API-key, IP, or permissions"
                                         " for action.")

        self.ex.open_algo_orders = stale_listing
        self.ex.query_algo_order = failing_query
        try:
            self._tick()
        finally:
            self.ex.open_algo_orders = orig_open
            self.ex.query_algo_order = orig_query
        # kurtarma YAPILMADI: ikinci POST YOK, stop DEĞİŞMEDİ
        self.assertEqual(len(self._algo_posts()), 1)
        self.assertIn(CID1, self.ex.algos)
        self.assertEqual(float(self.ex.algos[CID1]["triggerPrice"]), 95.05)
        # görünür fail-closed kanıtı + latch
        self.assertGreaterEqual(
            len(self._events("PROTECTION_RECOVERY_RECHECK_ERROR")), 1)
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "1")
        self.assertEqual(len(self._events("PROTECTION_RETRY")), 0)


if __name__ == "__main__":
    unittest.main()
