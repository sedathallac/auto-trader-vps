"""GÖREV 2026-11-28 (SON) — ACTUALORDERID + FİNALİZE SONUÇ DOĞRULAMASI
testleri. Yalnızca BU ek düzeltmenin yeni senaryoları (önceki 17 ve 2
testlik paketler TEKRAR ÇALIŞTIRILMAZ).

A. Legacy protection fallback — actualOrderId eşleştirmesi:
  Binance USDⓈ-M Query Algo Order yanıtı tetiklenen gerçek emri
  actualOrderId alanıyla bildirir (tetiklenmediyse BOŞ string); yanıtta
  plain "orderId" alanı YOKTUR. Eski kod algo.get("orderId") okuyordu →
  gerçek yanıtta HER ZAMAN None → legacy yol kanıtsız tek-emir
  VARSAYIMINA düşüyordu. Artık actualOrderId ZORUNLU; userTrades.orderId
  birebir eşleşmeli; eksik/boş/sıfır/geçersiz → UNRESOLVED.

B. _finalize_close dönüş değerinin doğrulanması:
  CAS kaybeden çağrı güncel DB durumunu YENİDEN OKUR — CLOSED → başka
  çağrı tamamlamıştır (başarı, çift muhasebe YOK); OPEN/SAFE_EXIT/başka
  → başarı SAYILMAZ (UNRESOLVED).

C. Commit-sonrası dayanıklılık:
  X_CONFIRMED işareti muhasebe UPDATE'iyle AYNI SQLite transaction'ında
  (işaret muhasebeden kopamaz); commit öncesi işaret hatası → rollback
  (temiz retry); commit sonrası rm.enforce hatası → muhasebe+işaret
  kalıcı, _progress_exit işareti gördüğü için akışı TEKRAR ilerletmez.

Ağ çağrısı YOK (FakeExchange), gerçek DB YOK (izole TemporaryDirectory),
yeni emir POST YOK (post_calls öncesi/sonrası karşılaştırılır).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    EnaFlatReconcileBase, T_ENTRY, DT_CLOSE)
from canary_live import X_CONFIRMED


# ---------------------------------------------------------------------------
# ortak kurulum — ENTRY kaydı OLMAYAN (legacy) korumalı pozisyon
# ---------------------------------------------------------------------------

class ActualOrderIdBase(EnaFlatReconcileBase):

    def _legacy_setup(self):
        """Benimsenmiş SHORT pozisyon + yerleşmiş koruma (prot_cid MEVCUT)
        + ENTRY emir kaydı SİLİNMİŞ → yalnız legacy koruma yolu çalışır."""
        rec = self._lost_entry()
        self.assertIn("FILL_UNCONFIRMED", rec["result"])
        qty = self._open_qty()
        self.assertGreater(qty, 0)
        self._adopt_tick()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "OPEN")
        lp = self.lc._live_pos_row(1)
        prot_cid = lp["protection_client_id"]
        self.assertTrue(prot_cid)
        self.lc._db_execute(
            "DELETE FROM live_orders WHERE kind='ENTRY' AND pos_id=1")
        self.lc.db.commit()
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return pos, qty, prot_cid

    def _trigger_algo(self, prot_cid, actual_oid):
        """Koruma emrini 'tetiklendi' durumuna kur. actual_oid=None →
        actualOrderId alanı HİÇ SET EDİLMEZ (alan-yok senaryosu)."""
        a = self.ex.algos[prot_cid]
        a["algoStatus"] = "TRIGGERED"
        a["status"] = "TRIGGERED"
        if actual_oid is not None:
            a["actualOrderId"] = actual_oid
        return a

    def _close_trade(self, qty, px=97.0, comm=0.025, order_id=990003,
                     ts=None):
        """Borsayı flat yap + ters yönlü (BUY) gerçek fill kaydı. GÖREV
        2026-11-28 katı alan düzeltmesi fixture onarımı: gerçek
        userTrades yanıtı positionSide'ı HER ZAMAN taşır (SHORT hedge)."""
        t = int(ts if ts is not None else self.clock())
        self.ex.positions["ETHUSDT"] = {"positionAmt": 0.0,
                                        "entryPrice": 0.0}
        self.ex.trades.append({
            "time": t, "symbol": "ETHUSDT", "side": "BUY",
            "price": str(px), "qty": str(qty), "commission": str(comm),
            "buyer": True, "orderId": order_id, "positionSide": "SHORT"})
        return t

    def _assert_unresolved(self):
        """UNRESOLVED sözleşmesi: OPEN, kapanış muhasebesi yok, işaret
        yok, event yok, yeni emir POST yok."""
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")
        self.assertIsNone(row["exit_px"])
        self.assertIsNone(row["exit_ts"])
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        self.assertNotEqual(
            self.lc._live_pos_row(1)["exit_status"], X_CONFIRMED)
        self.assertEqual(self.ex.post_calls, self.posts_before)


# ---------------------------------------------------------------------------
# A — actualOrderId emir bağı (legacy koruma yolu)
# ---------------------------------------------------------------------------

class TestActualOrderIdLink(ActualOrderIdBase):
    """Binance Algo yanıtı şemasına göre actualOrderId ZORUNLU bağ;
    kanıtsız tek-emir varsayımıyla kapanış YOK."""

    # A1) actualOrderId mevcut + yanıtta plain orderId alanı YOK →
    #     doğru emir bağlantısı kurulur, tam kapanış çözülür
    def test_actualorderid_present_no_orderid_field_links(self):
        pos, qty, prot_cid = self._legacy_setup()
        algo = self._trigger_algo(prot_cid, "990003")
        self.assertNotIn("orderId", algo)   # Binance şeması: alan YOK
        self.clock.advance(DT_CLOSE)
        t = self._close_trade(qty, px=97.0, comm=0.025, order_id=990003)
        self.assertTrue(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        # fiyat/komisyon/zaman GERÇEK kayıtlardan
        self.assertAlmostEqual(row["exit_px"], 97.0, places=6)
        self.assertAlmostEqual(row["exit_comm"], 0.025, places=9)
        self.assertEqual(row["exit_ts"], t)
        events = self._pos_events("POSITION_CLOSED")
        self.assertEqual(len(events), 1)
        self.assertIn("protection_trigger_provenance", events[0][0])
        self.assertEqual(
            self.lc._live_pos_row(1)["exit_status"], X_CONFIRMED)

    # A2) actualOrderId BOŞ string (tetiklenmemiş) → UNRESOLVED
    def test_empty_actualorderid_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self._trigger_algo(prot_cid, "")
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty)
        self._assert_unresolved()

    # A3) actualOrderId alanı HİÇ YOK → UNRESOLVED (link kurulamaz;
    #     tek-emir varsayımına DÜŞÜLMEZ)
    def test_missing_actualorderid_field_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self._trigger_algo(prot_cid, None)
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty)
        self._assert_unresolved()

    # A4) sıfır / sayısal-olmayan kimlik → UNRESOLVED
    def test_zero_or_invalid_actualorderid_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self._trigger_algo(prot_cid, "0")
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty)
        self._assert_unresolved()
        self.ex.algos[prot_cid]["actualOrderId"] = "abc"   # geçersiz
        self._assert_unresolved()

    # A5) fill farklı emirden (orderId ≠ actualOrderId) → RED
    def test_usertrades_orderid_mismatch_rejected(self):
        pos, qty, prot_cid = self._legacy_setup()
        self._trigger_algo(prot_cid, "990003")
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, order_id=990099)   # tam miktar, YABANCI emir
        self._assert_unresolved()

    # A6) karışık fill'ler: bağlantılı + ilgisiz emir, toplam TAM olsa
    #     bile RED (ilgisiz tek emir miktarı tamamlıyor olsa da)
    def test_mixed_linked_and_unrelated_fills_rejected(self):
        pos, qty, prot_cid = self._legacy_setup()
        self._trigger_algo(prot_cid, "990003")
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty / 2, order_id=990003)
        self._close_trade(qty / 2, order_id=990099)   # tesadüfi tamamlama
        self._assert_unresolved()

    # A7) actualOrderId'e BAĞLI çok fill, toplam tam → başarılı kapanış
    #     (VWAP + komisyon toplamı + son fill zamanı gerçek kayıtlardan)
    def test_multi_fill_linked_full_close_resolves(self):
        pos, qty, prot_cid = self._legacy_setup()
        self._trigger_algo(prot_cid, "990003")
        self.clock.advance(DT_CLOSE)
        t1 = self._close_trade(qty / 2, px=96.0, comm=0.02,
                               order_id=990003)
        self.clock.advance(60_000)
        t2 = self._close_trade(qty / 2, px=98.0, comm=0.03,
                               order_id=990003)
        self.assertTrue(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        self.assertAlmostEqual(row["exit_px"], 97.0, places=6)  # VWAP
        self.assertAlmostEqual(row["exit_comm"], 0.05, places=9)
        self.assertEqual(row["exit_ts"], t2)          # son gerçek fill
        self.assertGreater(t2, t1)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)


# ---------------------------------------------------------------------------
# B — _finalize_close SONUCUNUN doğrulanması (CAS kaybeden çağrı)
# ---------------------------------------------------------------------------

class TestFinalizeResultVerification(ActualOrderIdBase):

    # B1) CAS kaybeden çağrı DB'yi yeniden okur: gerçekten CLOSED ise
    #     başka çağrı tamamlamıştır → başarı; çift muhasebe/event YOK
    def test_cas_loser_with_db_closed_true_no_double_accounting(self):
        pos, qty, prot_cid = self._legacy_setup()
        self._trigger_algo(prot_cid, "990003")
        self.clock.advance(DT_CLOSE)
        t = self._close_trade(qty, order_id=990003)
        # ilk çağrı kapanışı tamamlar
        r1 = self.lc._finalize_close(pos, 93.0, 0.11, t, source="first")
        self.assertIsNotNone(r1)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)
        # BAYAT (OPEN) anlık görüntüyle yeniden uzlaştırma: kanıt hâlâ
        # geçerli → matcher eşleşir → CAS KAYBEDER → DB CLOSED → başarı
        self.assertEqual(pos["status"], "OPEN")     # bayat anlık görüntü
        self.assertTrue(self.lc._resolve_unexpected_flat(pos, {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        self.assertAlmostEqual(row["exit_px"], 93.0, places=9)  # korunur
        self.assertEqual(row["exit_ts"], t)
        self.assertAlmostEqual(row["exit_comm"], 0.11, places=9)
        # ikinci kapanış üretmedi: hâlâ TEK event
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)

    # B2) doğrulayıcı sözleşme: OPEN / SAFE_EXIT → başarı SAYILMAZ;
    #     CLOSED → başarı (CAS kaybı yalnız stub ile simüle edilir —
    #     gerçek CAS OPEN/SAFE_EXIT üzerinde KAZANIR, kaybetmez)
    def test_verified_helper_rejects_open_and_safe_exit(self):
        pos_id = self.lc.rm.open_position(
            "ETHUSDT", -1, 99.0, 100.0, T_ENTRY, 0.01)
        pos = self.lc.rm._pos(pos_id)
        orig = self.lc._finalize_close

        def stub(*a, **kw):        # CAS kaybetti (rowcount != 1) simülasyonu
            return None

        self.lc._finalize_close = stub
        try:
            # OPEN → uzlaştırma başarılı SAYILMAZ
            self.assertFalse(
                self.lc._finalize_close_verified(pos, 99.0, 0.01, T_ENTRY))
            # SAFE_EXIT → yine başarı SAYILMAZ
            self.lc._db_execute(
                "UPDATE positions SET status='SAFE_EXIT' WHERE pos_id=?",
                (pos_id,))
            self.lc.db.commit()
            self.assertFalse(
                self.lc._finalize_close_verified(pos, 99.0, 0.01, T_ENTRY))
            # CLOSED → başka çağrı tamamlamış → başarı
            self.lc._db_execute(
                "UPDATE positions SET status='CLOSED' WHERE pos_id=?",
                (pos_id,))
            self.lc.db.commit()
            self.assertTrue(
                self.lc._finalize_close_verified(pos, 99.0, 0.01, T_ENTRY))
        finally:
            self.lc._finalize_close = orig


# ---------------------------------------------------------------------------
# C — commit-sonrası hata dayanıklılığı (durum + toparlama işareti)
# ---------------------------------------------------------------------------

class TestPostCommitDurability(ActualOrderIdBase):

    # C1) commit SONRASI rm.enforce hatası: muhasebe + X_CONFIRMED işareti
    #     kalıcı ve TUTARLI; _progress_exit kapanmış pozisyonu tekrar
    #     ilerletmez; tekrar finalize çift muhasebe ÜRETMEZ
    #     R3-P0 (2026-12-09) sözleşme güncellemesi: kural-9 enforce çağrısı
    #     artık istisna korumalı — commit'ten SONRA patlamak kapanış
    #     akışını düşürüp POSITION_CLOSED olayını kaybettiriyordu. Yeni
    #     sözleşme DAHA GÜÇLÜDÜR: istisna yükselmez, hata görünür not
    #     edilir (ENFORCE_ERROR + kalıcı koruma ENTRY kilidi) ve eski
    #     denetim-izi gap'i KAPANIR (olay yazılır).
    def test_enforce_failure_after_commit_state_and_marker_consistent(self):
        pos, qty, prot_cid = self._legacy_setup()
        ts = T_ENTRY + DT_CLOSE
        orig = self.lc.rm.enforce

        def boom(*a, **kw):
            raise RuntimeError("enforce hatası")

        self.lc.rm.enforce = boom
        try:
            # R3-P0: istisna YÜKSELMEZ — kapanış akışı tamamlanır
            realized = self.lc._finalize_close(pos, 97.0, 0.025, ts,
                                               source="dur")
        finally:
            self.lc.rm.enforce = orig
        self.assertIsNotNone(realized)
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")       # muhasebe kalıcı
        self.assertAlmostEqual(row["exit_px"], 97.0, places=9)
        self.assertAlmostEqual(row["exit_comm"], 0.025, places=9)
        self.assertEqual(row["exit_ts"], ts)
        # toparlama işareti muhasebeyle AYNI transaction'da yazıldı
        self.assertEqual(
            self.lc._live_pos_row(1)["exit_status"], X_CONFIRMED)
        # R3-P0: denetim-izi gap'i KAPANDI — olay artık yazılır
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)
        # hata GÖRÜNÜR not edildi + kalıcı koruma ENTRY kilidi set
        self.assertGreaterEqual(len(self.lc.rm.db.execute(
            "SELECT detail FROM risk_events WHERE kind='ENFORCE_ERROR'"
        ).fetchall()), 1)
        self.assertEqual(
            self.lc._get_state("protection_entry_lock"), "1")
        # _progress_exit işareti görür → yarım kalan çıkış akışı TEKRAR
        # ayağa kalkmaz (istisna YOK, yeni emir POST YOK)
        posts = [dict(c) for c in self.ex.post_calls]
        self.lc._progress_exit(1)
        self.assertEqual(self.ex.post_calls, posts)
        # tekrar finalize → no-op
        self.assertIsNone(
            self.lc._finalize_close(pos, 50.0, 9.9, ts + 1, source="r"))
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)

    # C2) işaret yazımı (commit ÖNCESİ) hatası → rollback: pozisyon OPEN
    #     kalır, muhasebe YOK; kanıtla temiz retry mümkün
    def test_marker_failure_rolls_back_close_atomically(self):
        pos, qty, prot_cid = self._legacy_setup()
        ts = T_ENTRY + DT_CLOSE
        orig = self.lc._update_live_pos

        def boom(*a, **kw):
            raise RuntimeError("işaret yazımı hatası")

        self.lc._update_live_pos = boom
        try:
            with self.assertRaises(RuntimeError):
                self.lc._finalize_close(pos, 97.0, 0.025, ts, source="m")
        finally:
            self.lc._update_live_pos = orig
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")   # rollback — muhasebe YOK
        self.assertIsNone(row["exit_px"])
        self.assertIsNone(row["exit_ts"])
        self.assertIsNone(row["exit_comm"])
        self.assertEqual(row["realized"], 0.0)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        self.assertNotEqual(
            self.lc._live_pos_row(1)["exit_status"], X_CONFIRMED)
        # temiz retry: aynı kanıtla kapanış sonra TAMAMLANABİLİR
        r = self.lc._finalize_close(pos, 97.0, 0.025, ts, source="m2")
        self.assertIsNotNone(r)
        self.assertEqual(self.lc.rm._pos(1)["status"], "CLOSED")
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)

    # C3) tekrarlanan finalize (düz + doğrulanmış yol): event/PnL/ledger
    #     tekrarı OLUŞMAZ — DB ilk değerlerde kalır, tek event
    def test_repeated_finalize_no_duplicate_accounting(self):
        pos, qty, prot_cid = self._legacy_setup()
        ts = T_ENTRY + DT_CLOSE
        r1 = self.lc._finalize_close(pos, 97.0, 0.025, ts, source="a")
        self.assertIsNotNone(r1)
        r2 = self.lc._finalize_close(pos, 50.0, 9.9, ts + 9, source="b")
        self.assertIsNone(r2)
        # doğrulanmış yol (bayat OPEN anlık görüntü) başarı der ama
        # YENİ muhasebe/event ÜRETMEZ
        self.assertTrue(self.lc._finalize_close_verified(
            pos, 50.0, 9.9, ts + 9, source="c"))
        row = self.lc.rm._pos(1)
        self.assertAlmostEqual(row["exit_px"], 97.0, places=9)  # korunur
        self.assertEqual(row["exit_ts"], ts)
        self.assertAlmostEqual(row["exit_comm"], 0.025, places=9)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
