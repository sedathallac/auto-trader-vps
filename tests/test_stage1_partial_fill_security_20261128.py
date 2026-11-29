"""CANARY MASTER AŞAMA 1 (P0) 2026-11-28 — KISMI DOLUM / AÇIK EMİR /
GERÇEK POZİSYON / KORUMA TUTARLILIĞI testleri.

Düzeltilen kaynak kusurları (canary_live.py):
  K1: _resolve_entry_order_locked pos_id'li emrin ek fill'lerini işlemiyor
      ve kısmi dolmuş girişin KALANINI iptal etmiyordu → borsa pozisyonu
      defter ötesinde büyür, drift yalnız bayrak. Yeni:
      _manage_partial_entry_remainder (kümülatif executedQty + kalan iptal
      + cancel/fill yarışında yeniden sorgu + belirsizlikte ikinci POST
      yok) + _apply_entry_fill_growth (idempotent kümülatif defter).
  K2: "NEW" durumu yazılabilir ama hiçbir tarama listesinde YOKTU →
      SUBMITTED'a normalleştirildi (try_entry + resolver).
  K3: "EXPIRED_IN_MATCH" (IOC kalıntısı) fill setlerinde YOKTU → eklendi
      (resolver + _confirm_fill_from_exchange).
  K4: pozisyon deftere işlendi ama live_positions satırı yazılamadan
      kesilme → _verify_protections eskiden sessizce ATLIYORDU; yeni
      _repair_missing_live_pos_row (koruma varsa onar+doğrula, yoksa
      P_FAILED + reduce-only çıkış; okunamıyorsa retry).

Kapsanan zorunlu senaryolar: 16 regresyon testi + ek talimatın 10
crash/eşzamanlılık senaryosu (a-j). Ağ çağrısı YOK (FakeExchange), gerçek
DB YOK (izole TemporaryDirectory), yeni giriş POST'u iddia edilen yerde
0 (post_calls öncesi/sonrası).

Önceki paketler (17+12+11+18+16+15+12) görev kuralı gereği TEKRAR
ÇALIŞTIRILMAZ.
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    EnaFlatReconcileBase, T0, BAR)
from tests.blok28_1_fake import make_canary, prime
from canary_exchange import UnknownResult
from canary_live import (
    CLIENT_PREFIX, O_PARTIAL, O_CANCELED, O_SUBMITTED, P_VERIFIED,
    P_FAILED, P_TRIGGERED, P_CLEANUP, X_NONE, WorkerLockHeld)

CID = "C281E1"
SYM = "ETHUSDT"


class Stage1PartialBase(EnaFlatReconcileBase):
    """Kısmi dolmuş GİRİŞ emri düzeneği: 0.99 lot hedefli SELL giriş 0.4
    dolar, emir borsada AÇIK kalır (gerçek GET salt-okunur semantiği —
    fake'in IOC mutasyonu test-lokal geri alınır)."""

    def setUp(self):
        super().setUp()
        self.query_fail = False
        self._install_readonly_query()

    def _install_readonly_query(self):
        """Gerçek GET /fapi/v1/order SALT-OKUNURDUR: kısmi dolmuş emir
        sorguyla EXPIRED'a dönüşmez. Fake'in mutasyonu geri alınır
        (paylaşılan FakeExchange'e DOKUNULMAZ — test-lokal sarmalama)."""
        prev = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            o = self.ex._find_order(symbol, order_id, client_order_id)
            before = o["status"] if o else None
            resp = prev(symbol, order_id, client_order_id)
            if o is not None and before == "PARTIALLY_FILLED" \
                    and o["status"] == "EXPIRED":
                o["status"] = "PARTIALLY_FILLED"
                resp = dict(resp, status="PARTIALLY_FILLED")
            return resp

        self.ex.query_order = query_order

    # -- kurulum / yardımcılar ------------------------------------------------

    def _partial_entry(self, fill=0.4, bar_no=400):
        """0.99 lot hedefli SHORT giriş `fill` kadar dolar; POST yanıtı
        PARTIALLY_FILLED → 'risk döngüsü izleyecek'; emir borsada AÇIK."""
        self.ex.partial_fill_qty[CID] = fill
        recs = self.lc.try_entry(SYM, -1, 100.0, T0 + bar_no * BAR,
                                 self.lc._now())
        rec = recs[0]
        # sonuç: kısmi durum (risk döngüsü izler) veya POST timeout (UNKNOWN)
        self.assertTrue("risk döngüsü" in rec["result"]
                        or "ENTRY_UNKNOWN" in rec["result"],
                        f"Beklenmedik sonuç: {rec['result']}")
        # defter durumu: kısmi dolmuş (açık emir) veya POST timeout (UNKNOWN)
        self.assertIn(self._order_status(CID), (O_PARTIAL, "UNKNOWN"))
        self.assertAlmostEqual(self._open_qty(SYM), fill, places=9)
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return rec

    def _grow_entry(self, to_qty, px=100.0):
        """Ek fill: emrin kümülatif executedQty'si ve borsa pozisyonu
        gerçekten büyür (SHORT → daha negatif)."""
        o = self.ex.orders[CID]
        cur = float(o["executedQty"])
        o["executedQty"] = str(to_qty)
        o["avgPrice"] = str(px)
        o["cumQuote"] = str(to_qty * px)
        self.ex.positions[SYM]["positionAmt"] -= (to_qty - cur)

    def _resolve(self):
        self.lc._resolve_entry_order(CID, SYM)

    def _patch_cancel_unknown(self):
        """İptal sonucu BELİRSİZ (UnknownResult) — ikinci POST sözleşmesi."""
        orig = self.ex.cancel_order

        def boom(symbol, order_id=None, client_order_id=None):
            raise UnknownResult("DELETE", "/fapi/v1/order",
                                client_order_id, RuntimeError("timeout"))

        self.ex.cancel_order = boom
        return orig

    def _order_status(self, cid=CID):
        return self.lc._order_row(cid)["status"]

    def _entry_posts(self):
        return [c for c in self.ex.post_calls if c["method"] == "new_order"]

    def _cancel_posts(self):
        return [c for c in self.ex.post_calls if c["method"] == "cancel_order"]

    def _events(self, kind):
        return self.lc._db_execute(
            "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()

    def _pos_count(self):
        return self.lc._db_execute(
            "SELECT COUNT(*) FROM positions").fetchone()[0]


class TestPartialFillResolution(Stage1PartialBase):

    # 1) 0.4/0.99 açık emir: gerçek miktar deftere işlenir, KALAN iptal
    #    edilir, koruma GERÇEK pozisyonu kapsar (closePosition=true)
    def test_partial_fill_books_real_qty_and_cancels_remainder(self):
        self._partial_entry(0.4)
        self._resolve()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "OPEN")
        self.assertAlmostEqual(pos["units"], 0.4, places=9)
        self.assertEqual(self._order_status(CID), O_CANCELED)
        cancels = self._cancel_posts()
        self.assertEqual(len(cancels), 1)
        self.assertEqual(cancels[0]["client_order_id"], CID)
        # giriş emri TEK (yeniden POST yok)
        self.assertEqual(len(self._entry_posts()), 1)
        # koruma: gerçek 0.4 için yerleşti + doğrulandı + closePosition
        lp = self.lc._live_pos_row(1)
        self.assertEqual(lp["protection_status"], P_VERIFIED)
        algo = self.ex.algos[lp["protection_client_id"]]
        self.assertEqual(algo["closePosition"], "true")
        self.assertGreater(len(self._events("ENTRY_FILLED")), 0)

    # 2) cancel başarılı → terminal; tekrarlı çözümleme YENİ iş ÜRETMEZ
    def test_cancel_success_terminal_no_reprocessing(self):
        self._partial_entry(0.4)
        self._resolve()
        after_first = [dict(c) for c in self.ex.post_calls]
        self._resolve()
        self._resolve()
        self.assertEqual(self._order_status(CID), O_CANCELED)
        self.assertEqual(len(self._cancel_posts()), 1)      # iptal TEK
        self.assertAlmostEqual(self.lc.rm._pos(1)["units"], 0.4, places=9)
        self.assertEqual(self._pos_count(), 1)              # pozisyon TEK
        self.assertEqual(self.ex.post_calls, after_first)   # yeniden iş YOK

    # 3) cancel sırasında fill 0.4→0.7 (yarış): -2011 → YENİ sorgu,
    #    KÜMÜLATİF miktar esas → defter 0.7, çift kayıt YOK
    def test_fill_during_cancel_race_books_cumulative(self):
        self._partial_entry(0.4)
        orig_cancel = self._patch_cancel_unknown()
        try:
            self._resolve()          # 0.4 işlendi, iptal belirsiz → bekler
        finally:
            self.ex.cancel_order = orig_cancel
        self.assertEqual(self._order_status(CID), O_PARTIAL)
        # yarış: iptal işlenmeden emir 0.7'ye kadar DOLDU (cancel -2011)
        self.ex.cancel_fills_first.add(CID)
        self._grow_entry(0.7)
        self._resolve()
        pos = self.lc.rm._pos(1)
        self.assertAlmostEqual(pos["units"], 0.7, places=9)  # kümülatif
        self.assertAlmostEqual(pos["entry_px"], 100.0, places=9)
        self.assertEqual(self._order_status(CID), "FILLED")
        self.assertEqual(self._pos_count(), 1)
        self.assertGreater(len(self._events("ENTRY_FILL_GROWTH")), 0)
        # giriş yeniden POST edilmedi
        self.assertEqual(len(self._entry_posts()), 1)

    # 4) cancel/query timeout (belirsiz): ikinci POST YOK, bekleyen kalır,
    #    sonraki döngü TAMAMLAR
    def test_cancel_unknown_result_no_second_post_pending_retried(self):
        self._partial_entry(0.4)
        orig_cancel = self._patch_cancel_unknown()
        try:
            self._resolve()
            # belirsizlikte bile pozisyon defterde, koruma yerleşik
            self.assertAlmostEqual(self.lc.rm._pos(1)["units"], 0.4,
                                   places=9)
            self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                             P_VERIFIED)
            self.assertEqual(self._order_status(CID), O_PARTIAL)
            self.assertEqual(len(self._entry_posts()), 1)   # yeniden POST yok
            self.assertEqual(len(self._cancel_posts()), 0)
        finally:
            self.ex.cancel_order = orig_cancel
        self._resolve()              # sonraki döngü: iptal TAMAMLANIR
        self.assertEqual(self._order_status(CID), O_CANCELED)
        self.assertEqual(len(self._cancel_posts()), 1)

    # 5) UNKNOWN giriş (POST uygulandı, yanıt alınamadı): client id ile
    #    çözülür, ASLA yeniden POST edilmez
    def test_unknown_entry_never_reposts(self):
        self.ex.timeout_client_ids.add(CID)      # POST uygulandı + timeout
        self._partial_entry(0.4)
        self.assertEqual(self._order_status(CID), "UNKNOWN")
        self._resolve()
        self.assertAlmostEqual(self.lc.rm._pos(1)["units"], 0.4, places=9)
        self.assertEqual(self._order_status(CID), O_CANCELED)
        self.assertEqual(len(self._entry_posts()), 1)       # TEK giriş POST

    # 6) EXPIRED_IN_MATCH (IOC kalıntısı): fill TAŞIYAN terminal durum →
    #    deftere işlenir (eski sette YOKTU → fill kaybı)
    def test_expired_in_match_books_fill(self):
        self._partial_entry(0.4)
        self.ex.orders[CID]["status"] = "EXPIRED_IN_MATCH"
        self._resolve()
        self.assertAlmostEqual(self.lc.rm._pos(1)["units"], 0.4, places=9)
        self.assertEqual(self._order_status(CID), "EXPIRED_IN_MATCH")
        # terminal → kalan iptal ÇAĞRILMADI
        self.assertEqual(len(self._cancel_posts()), 0)

    # 7) NEW durumu: SUBMITTED'a normalleştirilir (tarama listelerinde
    #    YOKTU → emir sonsuza dek izlenmezdi); sonraki fill işlenir
    def test_new_status_normalized_stays_scanned(self):
        self._partial_entry(0.4)
        o = self.ex.orders[CID]
        o["status"] = "NEW"
        o["executedQty"] = "0"
        o["cumQuote"] = "0"
        self._resolve()
        self.assertEqual(self._order_status(CID), O_SUBMITTED)
        self.assertNotEqual(self._order_status(CID), "NEW")
        # emir daha sonra dolar → çözümleme DEVAM EDER (izlenmediği için
        # kaybolmaz)
        o["status"] = "FILLED"
        o["executedQty"] = "0.4"
        o["avgPrice"] = "100.0"
        o["cumQuote"] = "40.0"
        self._resolve()
        self.assertAlmostEqual(self.lc.rm._pos(1)["units"], 0.4, places=9)
        self.assertEqual(self._order_status(CID), "FILLED")

    # 8) kümülatif uyum: ek fill sonrası defter = borsa (drift KALMAZ)
    def test_cumulative_growth_updates_ledger_no_drift(self):
        self._partial_entry(0.4)
        orig_cancel = self._patch_cancel_unknown()
        try:
            self._resolve()
        finally:
            self.ex.cancel_order = orig_cancel
        self._grow_entry(0.7)
        self._resolve()
        pos = self.lc.rm._pos(1)
        self.assertAlmostEqual(pos["units"], 0.7, places=9)
        self.assertAlmostEqual(
            pos["direction"] * pos["units"],
            self.ex.positions[SYM]["positionAmt"], places=9)  # drift yok
        self.assertGreater(len(self._events("ENTRY_FILL_GROWTH")), 0)

    # 9) koruma-gerçek pozisyon uyumu: stop GERÇEK miktar üzerinden
    #    hesaplandı (0.4, hedef 0.99 DEĞİL)
    def test_protection_covers_real_position(self):
        self._partial_entry(0.4)
        self._resolve()
        pos = self.lc.rm._pos(1)
        lp = self.lc._live_pos_row(1)
        algo = self.ex.algos[lp["protection_client_id"]]
        # SHORT: stop giriş ÜSTÜNDE, mesafe gerçek 0.4 biriminden
        self.assertGreater(float(algo["triggerPrice"]), pos["entry_px"])
        usable = 5.0 - pos["entry_comm"]
        dist = usable / 0.4
        self.assertAlmostEqual(float(algo["triggerPrice"]),
                               pos["entry_px"] + dist, delta=1.0)
        self.assertEqual(algo["workingType"], "MARK_PRICE")

    # 10) koruma yenilemede korumasız pencere YOK: büyüme işlenirken
    #     koruma emri ASLA iptal edilmez, aynı algo kalır
    def test_no_unprotected_window_on_growth(self):
        self._partial_entry(0.4)
        orig_cancel = self._patch_cancel_unknown()
        try:
            self._resolve()
        finally:
            self.ex.cancel_order = orig_cancel
        lp = self.lc._live_pos_row(1)
        prot_cid = lp["protection_client_id"]
        algos_before = set(self.ex.algos)
        self._grow_entry(0.7)
        self._resolve()
        lp2 = self.lc._live_pos_row(1)
        self.assertEqual(lp2["protection_client_id"], prot_cid)
        self.assertEqual(lp2["protection_status"], P_VERIFIED)
        self.assertEqual(set(self.ex.algos), algos_before)  # algo YAŞIYOR
        # koruma iptal ÇAĞRILMADI (yalnız giriş kalanı iptal edildi)
        for c in self._cancel_posts():
            self.assertNotEqual(c.get("client_order_id"), prot_cid)

    # 11) açık emirde ikinci giriş engeli: PARTIALLY_FILLED bekleyen giriş
    #     yeni giriş zincirini BLOKLAR
    def test_open_partial_order_blocks_second_entry(self):
        self._partial_entry(0.4)
        recs = self.lc.try_entry(SYM, -1, 100.0, T0 + 401 * BAR,
                                 self.lc._now())
        rec = recs[0]
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertTrue(any("bekleyen giriş emri" in b
                            for b in rec["blockers"]))
        self.assertEqual(len(self._entry_posts()), 1)   # ikinci emir YOK

    # 12) yabancı emre dokunmama: çözümleme yalnız SAHİPLİĞİ KANITLANMIŞ
    #     (defter satırlı, C281 önekli) emri iptal eder
    def test_foreign_order_untouched(self):
        self._partial_entry(0.4)
        # yabancı (C281 öneksiz) kısmi dolmuş emir aynı sembolde AÇIK
        self.ex.partial_fill_qty["FOREIGN1"] = 2.0
        self.ex.new_order(SYM, "SELL", "MARKET", quantity="3.0",
                          client_order_id="FOREIGN1")
        self.assertEqual(self.ex.orders["FOREIGN1"]["status"],
                         "PARTIALLY_FILLED")
        self._resolve()
        self.assertEqual(self.ex.orders["FOREIGN1"]["status"],
                         "PARTIALLY_FILLED")             # DOKUNULMADI
        foreign_cancels = [c for c in self._cancel_posts()
                           if c["client_order_id"] == "FOREIGN1"]
        self.assertEqual(len(foreign_cancels), 0)
        self.assertEqual(len(self._cancel_posts()), 1)   # yalnız C281E1
        self.assertEqual(self._cancel_posts()[0]["client_order_id"], CID)

    # 13) eşzamanlı resolver: iki iş parçacığı aynı emri çözer → TEK
    #     pozisyon, TEK iptal, çift muhasebe YOK (_entry_lock serileştirir)
    def test_concurrent_resolvers_single_booking(self):
        self._partial_entry(0.4)
        barrier = threading.Barrier(2)
        errors = []

        def worker():
            try:
                barrier.wait(timeout=5)
                self._resolve()
            except Exception as e:                      # pragma: no cover
                errors.append(e)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(self._pos_count(), 1)
        self.assertAlmostEqual(self.lc.rm._pos(1)["units"], 0.4, places=9)
        self.assertEqual(len(self._cancel_posts()), 1)
        self.assertEqual(len(self._events("ENTRY_FILLED")), 1)


class TestCrashRecovery(Stage1PartialBase):
    """Ek talimatın 10 crash/eşzamanlılık senaryosu (a-j)."""

    # (a) intent DB yazıldıktan sonra kesilme: emir hiç borsaya gitmedi →
    #     -2011 → CANCELED; pozisyon YOK; iptal POST'u YOK
    def test_crash_after_intent_write(self):
        self.lc._upsert_order("C281E9", "ENTRY", SYM, "INTENT",
                              params={"side": "SELL", "quantity": "0.99",
                                      "type": "MARKET"})
        self.lc._resolve_entry_order("C281E9", SYM)
        self.assertEqual(self._order_status("C281E9"), O_CANCELED)
        self.assertEqual(self._pos_count(), 0)
        self.assertEqual(len(self._cancel_posts()), 0)

    # (b) POST sonrası yanıt alınmadan kesilme: borsada emir VAR, defter
    #     INTENT → restart sonrası çözülür (0.4 işlenir + kalan iptal)
    def test_crash_after_post_before_status_write(self):
        self._partial_entry(0.4)
        # crash simülasyonu: durum yazımı gerçeğe aykırı olarak INTENT'te
        # kaldı (borsada emir + pozisyon 0.4 VAR)
        self.lc._upsert_order(CID, "ENTRY", SYM, "INTENT")
        self.assertEqual(self._order_status(CID), "INTENT")
        self._resolve()
        self.assertAlmostEqual(self.lc.rm._pos(1)["units"], 0.4, places=9)
        self.assertEqual(self._order_status(CID), O_CANCELED)

    # (c) emir kabul sonrası UNKNOWN (POST uygulandı + timeout) → test 5
    #     (test_unknown_entry_never_reposts) ile birebir kapsanır; burada
    #     restart varyantı: YENİ instance aynı DB'de çözer
    def test_crash_unknown_order_resolved_by_new_instance(self):
        self.ex.timeout_client_ids.add(CID)
        self._partial_entry(0.4)
        self.assertEqual(self._order_status(CID), "UNKNOWN")
        lc2 = make_canary(self.tmp.name, self.ex)
        prime(lc2)
        pos = lc2.rm._pos(1)
        self.assertAlmostEqual(pos["units"], 0.4, places=9)
        self.assertEqual(lc2._order_row(CID)["status"], O_CANCELED)

    # (d) kısmi fill sonrası kesilme: 0.4 işlendi + iptal belirsiz kaldı →
    #     restart sonrası kalan iptal TAMAMLANIR, çift kayıt YOK
    def test_crash_after_partial_fill_restart_completes(self):
        self._partial_entry(0.4)
        orig_cancel = self._patch_cancel_unknown()
        try:
            self._resolve()
        finally:
            self.ex.cancel_order = orig_cancel
        lc2 = make_canary(self.tmp.name, self.ex)
        prime(lc2)
        self.assertEqual(lc2._order_row(CID)["status"], O_CANCELED)
        self.assertAlmostEqual(lc2.rm._pos(1)["units"], 0.4, places=9)
        rows = lc2._db_execute(
            "SELECT COUNT(*) FROM positions").fetchone()[0]
        self.assertEqual(rows, 1)                     # pozisyon TEK

    # (e) cancel sonrası sonuç almadan kesilme: borsada CANCELED ama defter
    #     PARTIAL → restart yeniden SORGULAR, iptal TEKRAR DENENMEZ
    def test_crash_after_cancel_applied_no_retry(self):
        self._partial_entry(0.4)
        self._resolve()                               # iptal UYGULANDI
        self.assertEqual(self.ex.orders[CID]["status"], "CANCELED")
        cancels = len(self._cancel_posts())
        # crash simülasyonu: durum yazımı PARTIAL'ta kaldı
        self.lc._upsert_order(CID, "ENTRY", SYM, O_PARTIAL)
        lc2 = make_canary(self.tmp.name, self.ex)
        prime(lc2)
        self.assertEqual(lc2._order_row(CID)["status"], O_CANCELED)
        self.assertAlmostEqual(lc2.rm._pos(1)["units"], 0.4, places=9)
        # iptal TEKRAR DENENMEDİ (borsadaki terminal durum esas alındı)
        cancels2 = len([c for c in self.ex.post_calls
                        if c["method"] == "cancel_order"])
        self.assertEqual(cancels2, cancels)

    # (f) cancel sırasında yeni fill → test 3
    #     (test_fill_during_cancel_race_books_cumulative) ile kapsanır.

    # (g) pozisyon deftere işlendi ama live_positions satırı yazılamadan
    #     kesilme: koruma borsada VAR → satır ONARILIR + doğrulanır;
    #     korumasız sessizce kabul EDİLMEZ
    def test_crash_window_live_pos_row_repaired(self):
        self._partial_entry(0.4)
        self._resolve()
        prot_cid = self.lc._live_pos_row(1)["protection_client_id"]
        # crash penceresi: live_positions satırı YAZILAMADI
        self.lc._db_execute("DELETE FROM live_positions WHERE pos_id=1")
        self.lc.db.commit()
        self.assertIsNone(self.lc._live_pos_row(1))
        self.clock.advance(31_000)      # _verify_protections 30sn throttle'ı
        self.lc._verify_protections(self.lc._now())
        lp = self.lc._live_pos_row(1)
        self.assertIsNotNone(lp)
        self.assertEqual(lp["protection_client_id"], prot_cid)
        self.assertEqual(lp["protection_status"], P_VERIFIED)
        self.assertEqual(len(self._events("LIVE_POS_ROW_REPAIRED")), 1)

    # (g2) aynı pencere ama koruma HİÇ yok → P_FAILED + reduce-only çıkış
    #      (korumasız pozisyon sessizce kabul EDİLMEZ)
    def test_crash_window_without_protection_exits(self):
        self.ex.positions[SYM] = {"positionAmt": -0.4, "entryPrice": 100.0}
        pos_id = self.lc.rm.open_position(SYM, -1, 40.0, 100.0,
                                          self.lc._now(), 0.0)
        # (live_positions satırı hiç yazılmadı — crash penceresi)
        self.clock.advance(31_000)      # _verify_protections 30sn throttle'ı
        self.lc._verify_protections(self.lc._now())
        lp = self.lc._live_pos_row(pos_id)
        self.assertIsNotNone(lp)
        self.assertEqual(lp["protection_status"], P_FAILED)
        self.assertNotEqual(lp["exit_status"], X_NONE)   # çıkış başladı
        self.assertGreater(
            len(self._events("LIVE_POS_ROW_MISSING_UNPROTECTED")), 0)

    # (h) CLOSED işaretlendikten sonra cleanup tamamlanmadan kesilme:
    #     CLOSED + P_CLEANUP → restart/risk döngüsü DOĞRULAMALI tamamlar
    #     (çift kapanış/çift event YOK)
    def test_crash_after_closed_before_cleanup(self):
        self._partial_entry(0.4)
        self._resolve()
        lp = self.lc._live_pos_row(1)
        prot_cid = lp["protection_client_id"]
        # koruma tetiklendi + bağlı emir DOLDU (gerçek alanlarla)
        a = self.ex.algos[prot_cid]
        a["algoStatus"] = "TRIGGERED"
        a["status"] = "TRIGGERED"
        a["actualOrderId"] = "990003"
        self.ex.orders["ALGOLINK990003"] = {
            "orderId": 990003, "symbol": SYM, "side": "BUY",
            "type": "STOP_MARKET", "status": "FILLED",
            "clientOrderId": "ALGOLINK990003", "positionSide": "SHORT",
            "executedQty": "0.4", "avgPrice": "97.0"}
        self.ex.positions[SYM] = {"positionAmt": 0.0, "entryPrice": 0.0}
        t = int(self.clock())
        self.ex.trades.append({
            "time": t, "symbol": SYM, "side": "BUY", "price": "97.0",
            "qty": "0.4", "commission": "0.02", "buyer": True,
            "orderId": 990003, "positionSide": "SHORT"})
        # crash simülasyonu: muhasebe KAPANDI, temizlik YARIM kaldı
        self.lc._db_execute(
            "UPDATE positions SET status='CLOSED', exit_px=97.0, "
            "exit_ts=?, exit_comm=0.02, realized=1.2 WHERE pos_id=1", (t,))
        self.lc._update_live_pos(1, protection_status=P_CLEANUP)
        self.lc.risk_tick()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "CLOSED")
        self.assertAlmostEqual(pos["exit_px"], 97.0, places=9)
        self.assertAlmostEqual(pos["realized"], 1.2, places=9)
        self.assertEqual(
            self.lc._live_pos_row(1)["protection_status"], P_TRIGGERED)
        # tek POSITION_CLOSED event (recovery yolu "(recovered)" yazar)
        closed = self._events("POSITION_CLOSED")
        self.assertEqual(len(closed), 1)

    # (i) iki worker eşzamanlı reconciliation: OS flock — ikinci worker
    #     WorkerLockHeld ile REDDEDİLİR
    def test_two_workers_cannot_reconcile_concurrently(self):
        lc2 = make_canary(self.tmp.name, self.ex)
        self.lc.acquire_worker_lock()
        try:
            with self.assertRaises(WorkerLockHeld):
                lc2.acquire_worker_lock()
        finally:
            self.lc.release_worker_lock()
        lc2.acquire_worker_lock()          # kilit boşaldı → artık alabilir
        lc2.release_worker_lock()

    # (j) iki worker eşzamanlı giriş rezervasyonu: ortak giriş kapısı
    #     (flock) doluysa emir GÖNDERİLMEZ (fail-closed BLOCKED)
    def test_concurrent_entry_reservation_busy_gate_blocks(self):
        import canary_live as cl
        orig_gate = cl.entry_gate

        def fast_gate(db_path, timeout_s=None):
            return orig_gate(db_path, timeout_s=0.05)

        cl.entry_gate = fast_gate
        try:
            holder = orig_gate(self.lc.db_path, timeout_s=None)
            holder.__enter__()             # kapı bizde (farklı fd → engeller)
            try:
                recs = self.lc.try_entry(SYM, -1, 100.0, T0 + 401 * BAR,
                                         self.lc._now())
                rec = recs[0]
                self.assertEqual(rec["result"], "BLOCKED")
                self.assertTrue(any("entry-gate" in b
                                    for b in rec["blockers"]))
                self.assertIsNone(self.lc._order_row(CID))  # INTENT yok
                self.assertEqual(len(self._entry_posts()), 0)  # POST yok
            finally:
                holder.__exit__(None, None, None)
        finally:
            cl.entry_gate = orig_gate
        # kapı boşaldı → aynı giriş ARTIK başlayabilir
        recs = self.lc.try_entry(SYM, -1, 100.0, T0 + 402 * BAR,
                                 self.lc._now())
        self.assertNotEqual(recs[0]["result"], "BLOCKED")


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
