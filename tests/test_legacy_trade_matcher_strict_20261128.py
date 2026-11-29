"""GÖREV 2026-11-28 — LEGACY TRADE MATCHER STRICT FIELD VALIDATION
testleri. Yalnızca BU görevin yeni senaryoları (önceki 15 linked-order /
16 algo-FILLED / 18 transaction / 11 recovery / 12 actualOrderId-CAS /
17 fallback / 2 regression paketleri TEKRAR ÇALIŞTIRILMAZ).

Hedef: `_select_close_trades` + `_match_close_via_protection_order`
katı trade-alan doğrulaması —
- pozisyon direction yalnız -1/+1 (başka değer fail-closed);
- buyer GERÇEKTEN boolean olmalı (eksik/None/string "false" RED);
- LONG kapanışı buyer=False, SHORT kapanışı buyer=True;
- positionSide ZORUNLU: BOTH yalnız AÇIKÇA varsa kabul, LONG/SHORT
  pozisyon yönüyle birebir; eksik/boş/bilinmeyen RED;
- actualOrderId ↔ userTrades.orderId birebir + tek emir + tam miktar
  KORUNUR; belirsiz işlem pozisyonu CLOSED YAPMAZ.

Düzenek: legacy koruma-kanıtı yolu (ENTRY kaydı silinir, koruma TRIGGERED
+ actualOrderId=990003). Kapanış fill'i FakeExchange userTrades'ine
senaryoya göre alan eksikleriyle enjekte edilir. Gerçek Binance bağlantısı
YOK; emir POST YOK; izole TemporaryDirectory.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    EnaFlatReconcileBase, DT_CLOSE)
from canary_live import P_TRIGGERED


class LegacyMatcherBase(EnaFlatReconcileBase):
    """Legacy kapanış eşleştirme düzeneği: benimsenmiş SHORT pozisyon
    (direction -1 → kapanış BUY/buyer=True, hedge tarafı SHORT) + ENTRY
    kaydı SİLİNİŞ (legacy yol) + koruma TRIGGERED + actualOrderId."""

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
        # legacy senaryo: pos_id'li ENTRY satırı yok → koruma-kanıtı yolu
        self.lc._db_execute(
            "DELETE FROM live_orders WHERE kind='ENTRY' AND pos_id=1")
        self.lc.db.commit()
        # koruma TETİKLENDİ; tetiklenen normal emir actualOrderId ile bağlı
        a = self.ex.algos[prot_cid]
        a["algoStatus"] = "TRIGGERED"
        a["status"] = "TRIGGERED"
        a["actualOrderId"] = "990003"
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return pos, qty, prot_cid

    def _close_trade(self, qty, px=97.0, comm=0.025, order_id=990003,
                     buyer=True, position_side="SHORT",
                     include_buyer=True, include_position_side=True):
        """Kapanış fill'ini userTrades'e yaz (borsayı flat yap).
        include_buyer/include_position_side=False → alan HİÇ YOK;
        buyer/position_side ham değerleriyle string "false", boş string,
        bilinmeyen değer senaryoları kurulur."""
        t = int(self.clock())
        self.ex.positions["ETHUSDT"] = {"positionAmt": 0.0,
                                        "entryPrice": 0.0}
        rec = {"time": t, "symbol": "ETHUSDT",
               "side": "BUY" if buyer else "SELL",
               "price": str(px), "qty": str(qty),
               "commission": str(comm)}
        if include_buyer:
            rec["buyer"] = buyer
        if include_position_side:
            rec["positionSide"] = position_side
        if order_id is not None:
            rec["orderId"] = order_id
        self.ex.trades.append(rec)
        return t

    def _linked_order(self, qty):
        """Tetiklenen normal emrin borsadaki kaydı (cleanup doğrulaması
        için — gerçek GET /fapi/v1/order yanıtı positionSide taşır)."""
        self.ex.orders["ALGOLINK990003"] = {
            "orderId": 990003, "symbol": "ETHUSDT", "side": "BUY",
            "type": "STOP_MARKET", "status": "FILLED",
            "clientOrderId": "ALGOLINK990003", "positionSide": "SHORT",
            "executedQty": str(qty), "avgPrice": "97.0"}

    def _assert_unresolved(self):
        """Kural 8+12: kanıt YOK → pozisyon OPEN kalır, muhasebe/event/
        işaret YOK, yeni emir POST YOK."""
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")
        self.assertIsNone(row["exit_px"])
        self.assertIsNone(row["exit_ts"])
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        self.assertEqual(self.ex.post_calls, self.posts_before)


class TestLegacyTradeMatcherStrict(LegacyMatcherBase):

    # 1) buyer EKSİK (alan hiç yok) → eski kod False VARSAYIYORDU → red
    def test_buyer_missing_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, include_buyer=False)
        self._assert_unresolved()

    # 2) buyer string "false" (boolean DEĞİL) → red
    def test_buyer_string_false_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, buyer="false")
        self._assert_unresolved()

    # 3) buyer YANLIŞ (SHORT kapanışı BUY olmalı; SELL = aynı yön) →
    #    kapanış adayı yok → unresolved
    def test_buyer_wrong_direction_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, buyer=False)
        self._assert_unresolved()

    # 4) positionSide EKSİK (alan hiç yok) → red
    def test_positionside_missing_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, include_position_side=False)
        self._assert_unresolved()

    # 5) positionSide BOŞ string → red
    def test_positionside_empty_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, position_side="")
        self._assert_unresolved()

    # 6) positionSide BİLİNMEYEN değer → red
    def test_positionside_unknown_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, position_side="HEDGE")
        self._assert_unresolved()

    # 7) LONG/SHORT TERS (SHORT pozisyonda LONG tarafı) → red
    def test_positionside_wrong_side_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, position_side="LONG")
        self._assert_unresolved()

    # 8) BOTH AÇIKÇA mevcut (tek-yönlü mod) → doğru yönde KABUL
    def test_positionside_both_explicit_accepted(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        t = self._close_trade(qty, position_side="BOTH")
        self._linked_order(qty)
        self.assertTrue(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        self.assertAlmostEqual(row["exit_px"], 97.0, places=9)
        self.assertEqual(row["exit_ts"], t)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)

    # 9) GERÇEK Binance alanlarıyla (boolean buyer + hedge SHORT
    #    positionSide + orderId) TAM kapanış → başarılı
    def test_full_real_fields_close_resolves(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        t = self._close_trade(qty, px=97.0, comm=0.025,
                              position_side="SHORT")
        self._linked_order(qty)
        self.assertTrue(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        self.assertAlmostEqual(row["exit_px"], 97.0, places=9)
        self.assertAlmostEqual(row["exit_comm"], 0.025, places=9)
        self.assertEqual(row["exit_ts"], t)
        realized = -1 * qty * (97.0 - pos["entry_px"])
        self.assertAlmostEqual(row["realized"], realized, places=9)
        events = self._pos_events("POSITION_CLOSED")
        self.assertEqual(len(events), 1)
        self.assertIn("protection_trigger_provenance", events[0][0])
        # koruma durumu emrin GERÇEK durumuna yazıldı (yanlış canceled YOK)
        self.assertEqual(
            self.lc._live_pos_row(1)["protection_status"], P_TRIGGERED)
        # tetiklenmiş emir iptal EDİLMEDİ
        self.assertEqual(self.ex.post_calls, self.posts_before)

    # 10) actualOrderId ↔ userTrades.orderId UYUŞMAZLIĞI (tam miktar ama
    #     YABANCI emir) → red
    def test_actualorderid_mismatch_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty, order_id=990099)
        self._assert_unresolved()

    # 11) TEKRARLI reconciliation → ikinci kapanış/muhasebe YOK
    def test_repeated_reconciliation_no_double_booking(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        t = self._close_trade(qty)
        self._linked_order(qty)
        self.assertTrue(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        # ikinci uzlaştırma: zaten kapalı → True, ama çift iş YOK
        self.assertTrue(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row2 = self.lc.rm._pos(1)
        self.assertEqual(row2["status"], "CLOSED")
        self.assertEqual(row2["exit_ts"], row["exit_ts"])
        self.assertEqual(row2["exit_px"], row["exit_px"])
        self.assertEqual(row2["realized"], row["realized"])
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)
        self.assertEqual(self.ex.post_calls, self.posts_before)

    # 12) pozisyon direction GEÇERSİZ (0) → fail-closed → unresolved
    def test_direction_invalid_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._close_trade(qty)
        self.lc._db_execute(
            "UPDATE positions SET direction=0 WHERE pos_id=1")
        self.lc.db.commit()
        self._assert_unresolved()


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
