"""GÖREV 2026-11-28 — KRİTİK ENA UZLAŞTIRMA GÜVENLİK DÜZELTMESİ testleri.

KUSUR A — fallback bypass (canary_live._resolve_unexpected_flat):
  strict matcher (_match_close_fills_from_history) None döndürdüğünde eski
  prot_cid dalı kanıtsız kapatma yapabiliyordu. Artık ENTRY kaydı VARSA
  yalnız matcher geçerli; ENTRY kaydı YOKSA legacy yol koruma emrinin
  BAĞIMSIZ borsa kanıtıyla (provenance + TRIGGERED + tek-emir tam kapanış)
  çalışır. Kanıt yoksa UNRESOLVED.

KUSUR B — _finalize_close atomik çift kapanış koruması:
  kapanış muhasebesi tek koşullu UPDATE (WHERE status IN ('OPEN',
  'SAFE_EXIT')) ile compare-and-set; ikinci/eşzamanlı çağrı hiçbir muhasebe
  üretmez.

Ağ çağrısı YOK (FakeExchange), gerçek DB YOK (izole TemporaryDirectory),
yeni emir POST YOK (post_calls öncesi/sonrası karşılaştırılır).
"""
import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    EnaFlatReconcileBase, T_ENTRY, DT_CLOSE)
from canary_live import CLIENT_PREFIX, X_CONFIRMED, P_TRIGGERED


# ---------------------------------------------------------------------------
# KUSUR A — fallback bypass savunması (ENTRY kaydı VAR + prot_cid VAR)
# ---------------------------------------------------------------------------

class TestFallbackBypassDefense(EnaFlatReconcileBase):
    """ENTRY kaydı mevcutken strict matcher başarısızsa eski prot_cid
    fallback ÇALIŞMAMALI — pozisyon UNRESOLVED kalmalı (bypass kapalı)."""

    def _armed_position(self):
        """Ortak ön koşul: benimsenmiş pozisyon + GERÇEK yerleşmiş koruma
        (prot_cid MEVCUT, P_VERIFIED) + borsada pozisyon AÇIK."""
        rec = self._lost_entry()
        self.assertIn("FILL_UNCONFIRMED", rec["result"])
        qty = self._open_qty()
        self.assertGreater(qty, 0)
        self._adopt_tick()               # benimseme + koruma yerleşimi
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "OPEN")
        lp = self.lc._live_pos_row(1)
        self.assertTrue(lp["protection_client_id"])   # prot_cid MEVCUT
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return pos, qty, lp["protection_client_id"]

    def _assert_unresolved(self, pos):
        """UNRESOLVED sontracts: OPEN, kapanış muhasebesi yok, event yok,
        yeni emir POST yok."""
        self.assertFalse(
            self.lc._resolve_unexpected_flat(pos, {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")
        self.assertIsNone(row["exit_px"])
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        self.assertEqual(self.ex.post_calls, self.posts_before)

    # 1) provenance bozuk + prot_cid var + ters trade var → unresolved
    def test_bad_provenance_with_protcid_stays_unresolved(self):
        pos, qty, prot_cid = self._armed_position()
        self.lc._db_execute(
            "UPDATE live_orders SET result=? WHERE client_id=?",
            (json.dumps({"clientOrderId": "NOT-OUR-ORDER",
                         "symbol": "ETHUSDT", "side": "SELL",
                         "executedQty": str(qty)}), f"{CLIENT_PREFIX}E1"))
        self.lc.db.commit()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty, 99.0)
        self._assert_unresolved(pos)

    # 2) kısmi kapanış + prot_cid var → legacy fallback ÇALIŞMAZ
    def test_partial_close_with_protcid_no_legacy_close(self):
        pos, qty, prot_cid = self._armed_position()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty * 0.4, 99.0)
        self._assert_unresolved(pos)

    # 3) fazla kapanış + prot_cid var → legacy fallback ÇALIŞMAZ
    def test_overclose_with_protcid_no_legacy_close(self):
        pos, qty, prot_cid = self._armed_position()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty * 1.5, 99.0)
        self._assert_unresolved(pos)

    # 4) trade geçmişi sorgusu başarısız + prot_cid var → fallback YOK
    def test_trade_history_failure_with_protcid_no_legacy_close(self):
        pos, qty, prot_cid = self._armed_position()
        self.clock.advance(DT_CLOSE)
        self.ex.outage = True           # userTrades GET başarısız
        self._manual_close(qty, 99.0)   # doğrudan durum değişimi (API yok)
        self._assert_unresolved(pos)

    # 5) yanlış yönlü trade → kapanmaz
    def test_wrong_side_close_with_protcid_not_matched(self):
        pos, qty, prot_cid = self._armed_position()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty, 99.0, buyer=False)   # pozisyonla AYNI yön
        self._assert_unresolved(pos)

    # 9) tekrarlanan uzlaştırma döngüsü → fallback üzerinden kapanış YOK
    def test_repeated_reconciliation_cycle_never_closes_via_fallback(self):
        pos, qty, prot_cid = self._armed_position()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty * 0.4, 99.0)
        self._assert_unresolved(pos)
        # ikinci tam risk döngüsü (drift → resolve) — hâlâ kapanış YOK
        self.ex.outage = False
        self.lc.risk_tick()
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")
        self.assertIsNone(row["exit_px"])
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        self.assertEqual(
            self.lc._get_state("unowned_position_seen"), "1")
        drifts = self._pos_events("POSITION_DRIFT")
        self.assertTrue(any("FLAT_UNRESOLVED" in d[0] for d in drifts))


# ---------------------------------------------------------------------------
# KUSUR A §5 — ilgisiz aynı-sembol işlem savunması (orderId/positionSide)
# ---------------------------------------------------------------------------

class TestUnrelatedTradeDefense(EnaFlatReconcileBase):
    """Miktar toplamının tesadüfen eşit çıkması TEK BAŞINA kanıt değildir:
    farklı emirlerden/etiketsiz/yabancı-taraf fill'ler kapanış SAYILMAZ."""

    def _armed(self):
        rec = self._lost_entry()
        self.assertIn("FILL_UNCONFIRMED", rec["result"])
        qty = self._open_qty()
        self._adopt_tick()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "OPEN")
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return pos, qty

    # 8) iki FARKLI emrin fill'leri toplamda tam miktarı tutsa da kapanmaz
    def test_unrelated_orders_coincidental_sum_not_closed(self):
        pos, qty = self._armed()
        self.clock.advance(DT_CLOSE)
        t = self.clock()
        self._manual_close(qty / 2, 99.0)          # orderId 990001
        self.ex.trades.append({                     # orderId 990002 — ilgisiz
            "time": int(t), "symbol": "ETHUSDT", "side": "BUY",
            "price": "100.0", "qty": str(qty - qty / 2),
            "commission": "0.01", "buyer": True, "orderId": 990002,
            "positionSide": "SHORT"})
        self.ex.positions["ETHUSDT"] = {"positionAmt": 0.0,
                                        "entryPrice": 0.0}
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        self.assertEqual(self.ex.post_calls, self.posts_before)

    # orderId'siz fill → ayrım kurulamıyor → kanıt YOK
    def test_trade_without_orderid_not_matched(self):
        pos, qty = self._armed()
        self.clock.advance(DT_CLOSE)
        self.ex.positions["ETHUSDT"] = {"positionAmt": 0.0,
                                        "entryPrice": 0.0}
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": "ETHUSDT", "side": "BUY",
            "price": "99.0", "qty": str(qty), "commission": "0.02",
            "buyer": True})                       # orderId ALAN YOK
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        self.assertEqual(self.lc.rm._pos(1)["status"], "OPEN")

    # hedge modunda başka tarafın (LONG) fill'i — SHORT kapanışı SAYILMAZ
    def test_foreign_positionside_not_matched(self):
        pos, qty = self._armed()
        self.clock.advance(DT_CLOSE)
        self.ex.positions["ETHUSDT"] = {"positionAmt": 0.0,
                                        "entryPrice": 0.0}
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": "ETHUSDT", "side": "BUY",
            "price": "99.0", "qty": str(qty), "commission": "0.02",
            "buyer": True, "orderId": 990009, "positionSide": "LONG"})
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        self.assertEqual(self.lc.rm._pos(1)["status"], "OPEN")


# ---------------------------------------------------------------------------
# KUSUR A — legacy yol (ENTRY kaydı YOK): yalnız bağımsız borsa kanıtı
# ---------------------------------------------------------------------------

class TestLegacyNoEntryRecord(EnaFlatReconcileBase):
    """ENTRY kaydı bulunmayan pozisyonlar: koruma emri kanıtı ZORUNLU."""

    def _legacy_setup(self):
        rec = self._lost_entry()
        self.assertIn("FILL_UNCONFIRMED", rec["result"])
        qty = self._open_qty()
        self._adopt_tick()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "OPEN")
        lp = self.lc._live_pos_row(1)
        prot_cid = lp["protection_client_id"]
        self.assertTrue(prot_cid)
        # ENTRY kaydını kaldır — legacy senaryo (pos_id'li ENTRY satırı yok)
        self.lc._db_execute(
            "DELETE FROM live_orders WHERE kind='ENTRY' AND pos_id=1")
        self.lc.db.commit()
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return pos, qty, prot_cid

    def _triggered_close_trade(self, qty, px=97.0, comm=0.025):
        """Borsa durumunu 'koruma tetiklendi + gerçekleşti' olarak kur:
        pozisyon flat + ters yönlü TEK emrin gerçek fill'i. GÖREV
        2026-11-28 katı alan düzeltmesi fixture onarımı: gerçek
        userTrades yanıtı positionSide'ı HER ZAMAN taşır (SHORT hedge)."""
        t = int(self.clock())
        self.ex.positions["ETHUSDT"] = {"positionAmt": 0.0,
                                        "entryPrice": 0.0}
        self.ex.trades.append({
            "time": t, "symbol": "ETHUSDT", "side": "BUY",
            "price": str(px), "qty": str(qty), "commission": str(comm),
            "buyer": True, "orderId": 990003, "positionSide": "SHORT"})
        return t

    # 6) prot_cid var ama algo gerçekleşme kanıtı yok → KAPANMAZ
    def test_no_trigger_proof_stays_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._triggered_close_trade(qty)
        # algo hâlâ NEW — tetiklenme kanıtı YOK
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        self.assertEqual(self.ex.post_calls, self.posts_before)

    # 6b) provenance bozuk (taraf uyuşmaz) → KAPANMAZ
    def test_algo_side_mismatch_stays_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.ex.algos[prot_cid]["side"] = "SELL"    # SHORT koruması değil
        self.ex.algos[prot_cid]["algoStatus"] = "TRIGGERED"
        self.ex.algos[prot_cid]["status"] = "TRIGGERED"
        self.clock.advance(DT_CLOSE)
        self._triggered_close_trade(qty)
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        self.assertEqual(self.lc.rm._pos(1)["status"], "OPEN")

    # 6c) algo borsada yok (sorgu hatası) → KAPANMAZ
    def test_algo_missing_on_exchange_stays_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        del self.ex.algos[prot_cid]
        self.clock.advance(DT_CLOSE)
        self._triggered_close_trade(qty)
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        self.assertEqual(self.lc.rm._pos(1)["status"], "OPEN")

    # 7) BÜTÜN bağımsız kanıtlar mevcut + tam kapanış → kapanabilmeli
    def test_full_protection_trigger_proof_resolves(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.ex.algos[prot_cid]["algoStatus"] = "TRIGGERED"
        self.ex.algos[prot_cid]["status"] = "TRIGGERED"
        # GÖREV 2026-11-28 A fixture onarımı: Binance Query Algo Order
        # şemasında tetiklenen emir actualOrderId alanıyla bildirilir
        # (plain "orderId" alanı YOKTUR) — fill'in orderId'siyle eşleşir
        self.ex.algos[prot_cid]["actualOrderId"] = "990003"
        # GÖREV 2026-11-28 kusur 2 fixture onarımı: cleanup zinciri artık
        # TRIGGERED algo'nun actualOrderId ile bağlı normal emrini
        # SORGULAR — emir borsada FILLED olarak durur (yeni 18-test
        # paketindeki test_triggered_linked_filled_records_real_state
        # ile aynı şekil; sorgu GET'tir, post_calls'a girmez)
        # GÖREV 2026-11-28 katı alan düzeltmesi fixture onarımı: gerçek
        # GET /fapi/v1/order yanıtı positionSide'ı HER ZAMAN taşır (SHORT)
        self.ex.orders["ALGOLINK990003"] = {
            "orderId": 990003, "symbol": "ETHUSDT", "side": "BUY",
            "type": "STOP_MARKET", "status": "FILLED",
            "clientOrderId": "ALGOLINK990003", "positionSide": "SHORT",
            "executedQty": str(qty), "avgPrice": "97.0"}
        self.clock.advance(DT_CLOSE)
        t_close = self._triggered_close_trade(qty, px=97.0, comm=0.025)
        self.assertTrue(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        # fiyat/komisyon/zaman GERÇEK kayıtlardan (uydurma yok)
        self.assertAlmostEqual(row["exit_px"], 97.0, places=9)
        self.assertAlmostEqual(row["exit_comm"], 0.025, places=9)
        self.assertEqual(row["exit_ts"], t_close)
        realized = -1 * qty * (97.0 - pos["entry_px"])
        self.assertAlmostEqual(row["realized"], realized, places=9)
        # kaynak etiketi: koruma-kanıtı legacy yolu
        events = self._pos_events("POSITION_CLOSED")
        self.assertEqual(len(events), 1)
        self.assertIn("protection_trigger_provenance", events[0][0])
        # GÖREV 2026-11-28 recovery düzeltmesi: temizlik artık DOĞRULAMALI
        # (_cleanup_protection_verified) — algo zaten TRIGGERED olduğundan
        # iptal GEREKMEZ, HİÇBİR yeni POST yapılmaz (eski akış tetiklenmiş
        # emri yine de iptal etmeye çalışıyordu) ve koruma durumu emrin
        # GERÇEK durumuna yazılır (yanlış canceled YOK)
        self.assertEqual(self.ex.post_calls, self.posts_before)
        self.assertEqual(
            self.lc._live_pos_row(1)["protection_status"], P_TRIGGERED)


# ---------------------------------------------------------------------------
# KUSUR B — _finalize_close atomik çift kapanış koruması
# ---------------------------------------------------------------------------

class TestFinalizeCloseIdempotency(EnaFlatReconcileBase):
    """Tek koşullu UPDATE (compare-and-set): yalnız ilk çağrı muhasebe
    üretir; tekrar, eşzamanlılık ve zaten-kapalı durumu no-op."""

    def _make_pos(self):
        # 3. parametre NOTIONAL (units = notional/entry_px = 0.99)
        pos_id = self.lc.rm.open_position(
            "ETHUSDT", -1, 99.0, 100.0, T_ENTRY, 0.01)
        return self.lc.rm._pos(pos_id)

    # 10-11) iki çağrı: yalnız ilki muhasebe üretir; ikincisi DB'yi
    # FARKLI değerlerle çağırsa bile ÜZERİNE YAZAMAZ
    def test_double_finalize_single_accounting(self):
        pos = self._make_pos()
        ts1, ts2 = T_ENTRY + 3_600_000, T_ENTRY + 7_200_000
        r1 = self.lc._finalize_close(pos, 99.0, 0.031, ts1, source="t1")
        self.assertAlmostEqual(r1, 0.99, places=9)
        r2 = self.lc._finalize_close(pos, 50.0, 9.9, ts2, source="t2")
        self.assertIsNone(r2)                       # no-op — muhasebe YOK
        row = self.lc.rm._pos(pos["pos_id"])
        self.assertEqual(row["status"], "CLOSED")
        self.assertAlmostEqual(row["exit_px"], 99.0, places=9)  # üzerine YAZILMADI
        self.assertEqual(row["exit_ts"], ts1)
        self.assertAlmostEqual(row["exit_comm"], 0.031, places=9)
        self.assertAlmostEqual(row["realized"], 0.99, places=9)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)

    # 12) pozisyon zaten CLOSED (başka yoldan) → hiçbir kapanış etkisi YOK
    def test_finalize_on_already_closed_position_no_effect(self):
        pos = self._make_pos()
        self.lc._db_execute(
            "UPDATE positions SET status='CLOSED' WHERE pos_id=?",
            (pos["pos_id"],))
        self.lc.db.commit()
        r = self.lc._finalize_close(pos, 99.0, 0.031, T_ENTRY + 3_600_000,
                                    source="t")
        self.assertIsNone(r)
        row = self.lc.rm._pos(pos["pos_id"])
        self.assertEqual(row["status"], "CLOSED")
        self.assertIsNone(row["exit_px"])           # muhasebe YAZILMADI
        self.assertIsNone(row["exit_ts"])
        self.assertIsNone(row["exit_comm"])
        self.assertEqual(row["realized"], 0.0)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)

    # 13) eşzamanlı iki çağrı: yalnız BİRİ kapanışı gerçekleştirir
    def test_concurrent_finalize_single_winner(self):
        pos = self._make_pos()
        ts = T_ENTRY + 3_600_000
        results = []
        errors = []
        barrier = threading.Barrier(2)

        def worker(px):
            try:
                barrier.wait(timeout=5)
                results.append(self.lc._finalize_close(
                    pos, px, 0.01, ts, source="conc"))
            except Exception as e:              # pragma: no cover
                errors.append(e)

        t1 = threading.Thread(target=worker, args=(99.0,))
        t2 = threading.Thread(target=worker, args=(101.0,))
        t1.start(); t2.start(); t1.join(10); t2.join(10)
        self.assertEqual(errors, [])
        # tam olarak bir çağrı muhasebe üretti
        winners = [r for r in results if r is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(results), 2)
        row = self.lc.rm._pos(pos["pos_id"])
        self.assertEqual(row["status"], "CLOSED")
        self.assertIn(row["exit_px"], (99.0, 101.0))
        expected = (-1 * 0.99 * (row["exit_px"] - 100.0))
        self.assertAlmostEqual(row["realized"], expected, places=9)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)

    # 14) iddia sonrası ikincil kayıt hatası: muhasebe ATOMİK ve tutarlı
    # (GÖREV 2026-11-28 C: X_CONFIRMED işareti artık muhasebeyle AYNI
    # transaction'da — commit-sonrası ilk adım rm.enforce; hata verirse
    # muhasebe+işaret kalıcı kalır, çift muhasebe ÜRETİLMEZ.
    # R3-P0 (2026-12-09) sözleşme güncellemesi: kural-9 enforce çağrısı
    # istisna korumalı — commit'ten SONRA istisna yükselmesi kapanış
    # akışını düşürüyordu. Yeni sözleşme: istisna yükselmez, hata görünür
    # not edilir (ENFORCE_ERROR + kalıcı koruma ENTRY kilidi); muhasebe
    # tutarlılığı ve idempotency iddiaları DEĞİŞMEDİ)
    def test_failure_after_claim_leaves_accounting_consistent(self):
        pos = self._make_pos()
        ts = T_ENTRY + 3_600_000
        orig = self.lc.rm.enforce

        def boom(*a, **kw):
            raise RuntimeError("ikincil kayıt hatası")

        self.lc.rm.enforce = boom
        try:
            # R3-P0: istisna YÜKSELMEZ — kapanış tamamlanır
            r1 = self.lc._finalize_close(pos, 99.0, 0.031, ts,
                                         source="fail")
        finally:
            self.lc.rm.enforce = orig
        self.assertIsNotNone(r1)
        # hata GÖRÜNÜR not edildi + kalıcı koruma ENTRY kilidi set
        self.assertGreaterEqual(len(self.lc.rm.db.execute(
            "SELECT detail FROM risk_events WHERE kind='ENFORCE_ERROR'"
        ).fetchall()), 1)
        self.assertEqual(
            self.lc._get_state("protection_entry_lock"), "1")
        # kapanış muhasebesi TEK atomik UPDATE'te TAM yazıldı — tutarlı
        row = self.lc.rm._pos(pos["pos_id"])
        self.assertEqual(row["status"], "CLOSED")
        self.assertAlmostEqual(row["exit_px"], 99.0, places=9)
        self.assertEqual(row["exit_ts"], ts)
        self.assertAlmostEqual(row["exit_comm"], 0.031, places=9)
        self.assertAlmostEqual(row["realized"], 0.99, places=9)
        # ve tekrar çağrı çift muhasebe ÜRETMEZ (idempotent kalır)
        r2 = self.lc._finalize_close(pos, 50.0, 9.9, ts + 1, source="t2")
        self.assertIsNone(r2)
        self.assertAlmostEqual(
            self.lc.rm._pos(pos["pos_id"])["exit_px"], 99.0, places=9)


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
