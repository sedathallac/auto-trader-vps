"""GÖREV 2026-11-28 — LINKED ORDER SIDE / POSITIONSIDE FAIL-CLOSED SON
KONTROLÜ testleri. Yalnızca BU görevin yeni senaryoları (önceki 16 Algo
FILLED / 18 transaction / 11 recovery / 12 actualOrderId-CAS / 17
fallback / 2 regression paketleri TEKRAR ÇALIŞTIRILMAZ).

Hedef: `_verify_linked_order` katı alan doğrulaması —
- side ZORUNLU: BUY/SELL olmalı, eksik/boş/bilinmeyen RED;
- side pozisyonun KAPANIŞ yönüyle birebir (SHORT→BUY, LONG→SELL);
- positionSide ZORUNLU: BOTH yalnız AÇIKÇA varsa kabul (tek-yönlü mod),
  LONG/SHORT pozisyon tarafıyla birebir; eksik/boş/bilinmeyen RED;
- direction (DB) yalnız -1/+1 kabul — başka değer fail-closed RED;
- orderId/symbol birebir + clientOrderId çelişki koruması KORUNUR.

Düzenek: `_verify_linked_order` DOĞRUDAN çağrılır (tek çağıran
`_finalize_algo_terminal`'dır; buradaki birim testleri fonksiyonun kendi
sözleşmesini doğrular). Gerçek Binance bağlantısı YOK — sorgu
FakeExchange ile simüle edilir; emir POST YOK; izole TemporaryDirectory.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    EnaFlatReconcileBase)


class StrictFieldsBase(EnaFlatReconcileBase):
    """Doğrudan çağrı düzeneği: FakeExchange'e bağlı normal emri
    enjekte et, `_verify_linked_order`'ı çağır. Pozisyon/sinyal makinesi
    GEREKMEZ — yalnız exchange.query_order + defter (_order_row)
    kullanılır. direction SENARYOYA göre verilir: -1 SHORT pozisyon →
    BUY/SHORT beklenir; +1 LONG pozisyon → SELL/LONG beklenir."""

    def setUp(self):
        super().setUp()
        self.query_fail = False   # taban varsayılan True — sorgu AÇIK

    def _order(self, order_id=990003, symbol="ETHUSDT", side="BUY",
               position_side="BOTH", coid="ALGOLINK990003",
               status="FILLED"):
        """Bağlı normal emri borsaya enjekte et (aynı coid yeniden
        yazılır — tek emir kalır). side/position_side=None → alan HİÇ YOK
        (eksik senaryoları); "" → boş string senaryosu."""
        o = {"orderId": order_id, "symbol": symbol,
             "type": "STOP_MARKET", "status": status,
             "clientOrderId": coid, "executedQty": "1.0",
             "avgPrice": "97.0"}
        if side is not None:
            o["side"] = side
        if position_side is not None:
            o["positionSide"] = position_side
        self.ex.orders[coid] = o
        return o

    def _verify(self, direction=-1, order_id=990003, symbol="ETHUSDT"):
        return self.lc._verify_linked_order(symbol, order_id,
                                            direction=direction)


class TestLinkedOrderStrictFields(StrictFieldsBase):

    # 1) doğru BUY + BOTH (SHORT pozisyon, tek-yönlü mod) → KABUL
    def test_buy_both_accepted(self):
        self._order(side="BUY", position_side="BOTH")
        o = self._verify(direction=-1)
        self.assertIsNotNone(o)
        self.assertEqual(o["orderId"], 990003)
        self.assertEqual(o["symbol"], "ETHUSDT")

    # 2) doğru SELL + BOTH (LONG pozisyon, tek-yönlü mod) → KABUL
    def test_sell_both_accepted(self):
        self._order(side="SELL", position_side="BOTH")
        o = self._verify(direction=1)
        self.assertIsNotNone(o)
        self.assertEqual(o["orderId"], 990003)
        self.assertEqual(o["symbol"], "ETHUSDT")

    # 3) doğru BUY + SHORT (SHORT pozisyon, hedge modu) → KABUL
    def test_buy_short_accepted(self):
        self._order(side="BUY", position_side="SHORT")
        o = self._verify(direction=-1)
        self.assertIsNotNone(o)
        self.assertEqual(o["positionSide"], "SHORT")

    # 4) doğru SELL + LONG (LONG pozisyon, hedge modu) → KABUL
    def test_sell_long_accepted(self):
        self._order(side="SELL", position_side="LONG")
        o = self._verify(direction=1)
        self.assertIsNotNone(o)
        self.assertEqual(o["positionSide"], "LONG")

    # 5) side EKSİK (alan hiç yok) → red
    def test_side_missing_rejected(self):
        self._order(side=None, position_side="BOTH")
        self.assertIsNone(self._verify(direction=-1))

    # 6) side BOŞ string → red
    def test_side_empty_rejected(self):
        self._order(side="", position_side="BOTH")
        self.assertIsNone(self._verify(direction=-1))

    # 7) side GEÇERSİZ (bilinmeyen değer) → red
    def test_side_invalid_rejected(self):
        self._order(side="PURCHASE", position_side="BOTH")
        self.assertIsNone(self._verify(direction=-1))

    # 8) side TERS (SHORT pozisyon SELL ile kapanamaz) → red
    def test_side_wrong_direction_rejected(self):
        self._order(side="SELL", position_side="BOTH")
        self.assertIsNone(self._verify(direction=-1))

    # 9) positionSide EKSİK (alan hiç yok) → red
    def test_positionside_missing_rejected(self):
        self._order(side="BUY", position_side=None)
        self.assertIsNone(self._verify(direction=-1))

    # 10) positionSide BOŞ string → red
    def test_positionside_empty_rejected(self):
        self._order(side="BUY", position_side="")
        self.assertIsNone(self._verify(direction=-1))

    # 11) positionSide GEÇERSİZ (bilinmeyen değer) → red
    def test_positionside_invalid_rejected(self):
        self._order(side="BUY", position_side="HEDGE")
        self.assertIsNone(self._verify(direction=-1))

    # 12) positionSide TERS (SHORT pozisyonda LONG tarafı) → red
    def test_positionside_wrong_side_rejected(self):
        self._order(side="BUY", position_side="LONG")
        self.assertIsNone(self._verify(direction=-1))

    # 13) direction SIFIR (DB yönü geçersiz) → fail-closed red
    def test_direction_zero_rejected(self):
        self._order(side="BUY", position_side="BOTH")
        self.assertIsNone(self._verify(direction=0))

    # 13b) direction GEÇERSİZ (2, "x") → fail-closed red
    def test_direction_invalid_rejected(self):
        self._order(side="BUY", position_side="BOTH")
        self.assertIsNone(self._verify(direction=2))
        self.assertIsNone(self._verify(direction="x"))

    # 14) geçerli emir AYNI orderId ve symbol ile doğrulanır; kimlik
    #     kontrolleri (orderId/symbol birebir + clientOrderId çelişkisi)
    #     aynen KORUNUR
    def test_valid_order_identity_preserved(self):
        self._order(side="BUY", position_side="SHORT")
        o = self._verify(direction=-1)
        self.assertIsNotNone(o)
        self.assertEqual(o["orderId"], 990003)      # AYNI orderId
        self.assertEqual(o["symbol"], "ETHUSDT")    # AYNI symbol
        # symbol uyuşmuyor (fake orderId ile bulur, kaynak reddeder) → red
        self._order(symbol="BTCUSDT", side="BUY", position_side="SHORT")
        self.assertIsNone(self._verify(direction=-1))
        # orderId uyuşmuyor (yanıt başka kimlik taşıyor) → red
        self._order(side="BUY", position_side="SHORT")
        orig_q = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            r = orig_q(symbol, order_id, client_order_id)
            if r is not None and order_id == 990003:
                r = dict(r)
                r["orderId"] = 888      # istenen kimlik DEĞİL
            return r

        self.ex.query_order = query_order
        self.assertIsNone(self._verify(direction=-1))
        self.ex.query_order = orig_q
        # clientOrderId çelişkisi: aynı coid defterde FARKLI exchange_id
        # ile duruyor → red (koruma aynen korundu)
        self._order(side="BUY", position_side="SHORT")
        self.lc._upsert_order("ALGOLINK990003", "PROTECTION", "ETHUSDT",
                              "NEW", exchange_id="555")
        self.assertIsNone(self._verify(direction=-1))


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
