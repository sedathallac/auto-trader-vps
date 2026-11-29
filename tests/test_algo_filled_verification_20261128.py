"""GÖREV 2026-11-28 — ALGO FILLED DURUMUNDA NORMAL EMİR DOĞRULAMASI
testleri. Yalnızca BU görevin yeni senaryoları (önceki 18/11/12/17/2
testlik paketler TEKRAR ÇALIŞTIRILMAZ).

Kural: Algo TRIGGERED ve Algo FILLED durumları cleanup açısından AYNI
bağımsız normal emir doğrulama zincirinden geçer — sorgusuz başarı yolu
TAMAMEN KALDIRILDI. Binance Query Algo Order yanıtı tetiklenen normal
emri yalnız `actualOrderId` ile bildirir; bağlı emir `query_order`
(salt-okunur GET /fapi/v1/order) ile sorgulanır ve kimliği doğrulanır
(orderId/symbol birebir; side/positionSide pozisyon yönüyle uyumlu;
clientOrderId çelişkisi red). NEW/PARTIALLY_FILLED → pending;
FILLED → P_TRIGGERED; CANCELED/EXPIRED/REJECTED → P_CANCELED;
actualOrderId eksik/geçersiz, sorgu hatası veya çelişki → pending.
Otomatik normal emir iptali YOK — açık/kısmi emirler operatör kararı
gereği pending kalır.

Ağ çağrısı YOK (FakeExchange), gerçek DB YOK (izole TemporaryDirectory),
emir POST YOK (yalnızca salt-okunur sorgular izlenir).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_protection_cleanup_recovery_20261128 import RecoveryBase
from canary_live import (P_CLEANUP, P_CANCELED, P_TRIGGERED,
                         O_CANCELED, O_TRIGGERED)


class AlgoFilledBase(RecoveryBase):
    """Ortak yardımcılar: algo-düzeyi FILLED + bağlı normal emri borsaya
    enjekte et. Kurulum pozisyonu 1 = ETHUSDT SHORT (direction -1 →
    beklenen kapanış side BUY, hedge positionSide SHORT)."""

    def _fill_algo(self, prot_cid, order_id=990003):
        """Koruma emri kesinti sırasında ALGO düzeyinde FILLED oldu;
        actualOrderId bağlı normal emre işaret eder (None → alan YOK)."""
        a = self.ex.algos[prot_cid]
        a["algoStatus"] = "FILLED"
        a["status"] = "FILLED"
        if order_id is not None:
            a["actualOrderId"] = str(order_id)

    def _linked_order(self, order_id=990003, symbol="ETHUSDT",
                      status="FILLED", coid="ALGOLINK990003",
                      side="BUY", position_side="SHORT"):
        """Algo motorunun yerleştirdiği bağlı normal emri (clientOrderId
        bizim önekimizde DEĞİL — defterde yok). side/positionSide
        senaryoya göre ayarlanabilir (SHORT pozisyon → BUY/SHORT uyumlu).
        GÖREV 2026-11-28 katı alan düzeltmesi fixture onarımı: gerçek
        GET /fapi/v1/order yanıtı positionSide'ı HER ZAMAN taşır —
        varsayılan artık açık "SHORT" (hedge modu; kurulum pozisyonu
        SHORT); None → alan YOK (eksik-senaryo testleri için)."""
        o = {"orderId": order_id, "symbol": symbol, "side": side,
             "type": "STOP_MARKET", "status": status,
             "clientOrderId": coid, "executedQty": "1.0",
             "avgPrice": "97.0"}
        if position_side is not None:
            o["positionSide"] = position_side
        self.ex.orders[coid] = o
        return o

    def _record_queries(self):
        """query_order çağrılarını (symbol, order_id) olarak kaydet —
        sorgusuz başarı yolunun KALDIRILDIĞININ doğrudan kanıtı. Taban
        sınıfın kendi query_order yamasının ÜZERİNE sarmalar (stripping
        ve query_fail semantiği korunur)."""
        calls = []
        orig_q = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            calls.append((symbol, order_id))
            return orig_q(symbol, order_id, client_order_id)

        self.ex.query_order = query_order
        return calls

    def _patch_readonly_linked_query(self):
        """Zorunlu fixture onarımı (test-lokal; paylaşılan fake DOKUNULMADI
        — §6 + önceki paketler tekrar çalıştırılamaz): fake query_order
        PARTIALLY_FILLED'ı EXPIRED'a mutasyon eder (IOC-benzeri); gerçek
        Binance GET /fapi/v1/order SALT-OKUNURdur."""
        orig_q = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            o = orig_q(symbol, order_id, client_order_id)
            if o is not None and order_id == 990003 \
                    and o.get("status") == "EXPIRED":
                o = dict(o)
                o["status"] = "PARTIALLY_FILLED"
            return o

        self.ex.query_order = query_order


class TestAlgoFilledLinkedVerification(AlgoFilledBase):
    """Algo FILLED + actualOrderId → query_order → normal emir durumu.

    Not: her senaryo AYRI test yöntemi — aynı yöntem içinde ikinci
    `_armed()` çağrısı DUPLICATE_SIGNAL üretir (instance sinyal belleği)."""

    # 1) Algo FILLED + bağlı emir NEW → AÇIK → pending (otomatik iptal YOK)
    def test_algo_filled_linked_new_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        self._linked_order(status="NEW")
        calls = self._record_queries()
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertNotEqual(self._order_status(prot_cid), O_TRIGGERED)
        # sorgu YAPILDI ama emir açık → pending; iptal DENENMEDİ
        self.assertEqual(calls, [("ETHUSDT", 990003)])
        self.assertEqual(self.ex.post_calls, posts)

    # 2) Algo FILLED + bağlı emir PARTIALLY_FILLED → hâlâ AÇIK → pending
    def test_algo_filled_linked_partially_filled_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        self._linked_order(status="PARTIALLY_FILLED")
        self._patch_readonly_linked_query()   # fake mutasyonunu geri al
        calls = self._record_queries()
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(calls, [("ETHUSDT", 990003)])
        self.assertEqual(self.ex.post_calls, posts)   # iptal DENENMEDİ

    # 3) Algo FILLED + bağlı emir FILLED → DOĞRULANMIŞ başarılı terminal
    #    (uyumlu side=BUY + uyumlu hedge positionSide=SHORT ile)
    def test_algo_filled_linked_filled_verified_success(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        self._linked_order(status="FILLED", side="BUY",
                           position_side="SHORT")
        calls = self._record_queries()
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_TRIGGERED)
        self.assertEqual(self._order_status(prot_cid), O_TRIGGERED)
        # kanıt kaydı: actualOrderId + bağlı emir durumu order satırında
        self.assertIn("990003", self.lc._order_row(prot_cid)["result"])
        self.assertIn("FILLED", self.lc._order_row(prot_cid)["result"])
        self.assertEqual(calls, [("ETHUSDT", 990003)])
        self.assertEqual(self.ex.post_calls, posts)   # iptal YOK

    # 4) Algo FILLED + bağlı emir CANCELED → GERÇEK terminal durumu
    def test_algo_filled_linked_canceled_terminal(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        self._linked_order(status="CANCELED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)
        self.assertEqual(self.ex.post_calls, posts)

    # 4b) Algo FILLED + bağlı emir EXPIRED → desteklenen terminal durumu
    def test_algo_filled_linked_expired_terminal(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._fill_algo(prot_cid)
        self._linked_order(status="EXPIRED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)

    # 4c) Algo FILLED + bağlı emir REJECTED → desteklenen terminal durumu
    def test_algo_filled_linked_rejected_terminal(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._fill_algo(prot_cid)
        self._linked_order(status="REJECTED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)

    # 5a) actualOrderId alanı YOK → tetiklenen emir kanıtı YOK → pending
    def test_algo_filled_no_actualorderid_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid, order_id=None)
        self._linked_order(status="FILLED")
        calls = self._record_queries()
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        # kanıt yok → bağlı emir SORGULANMADI BİLE (sorgusuz başarı YOK)
        self.assertEqual(calls, [])
        self.assertEqual(self.ex.post_calls, posts)

    # 5b) actualOrderId boş string → geçersiz → pending
    def test_algo_filled_empty_actualorderid_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._fill_algo(prot_cid, order_id="")
        self._linked_order(status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)

    # 5c) actualOrderId "0" → geçersiz → pending
    def test_algo_filled_zero_actualorderid_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._fill_algo(prot_cid, order_id="0")
        self._linked_order(status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)

    # 6) normal emir sorgusu HATA veriyor → kanıt YOK → pending; erişim
    #    dönünce AYNI iş tamamlanır (retry)
    def test_algo_filled_query_failure_stays_pending_then_completes(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        self._linked_order(status="FILLED")
        self.query_fail = True      # taban yaması: query_order → hata
        try:
            done = self._sweep()
        finally:
            self.query_fail = False
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)
        # erişim döndü → sorgu başarılı → DOĞRULANMIŞ terminal
        done2 = self._sweep()
        self.assertEqual(done2, [{"pos_id": 1, "cid": prot_cid,
                                  "done": True}])
        self.assertEqual(self._pstatus(), P_TRIGGERED)

    # 7) orderId uyuşmuyor → başka emir → kimlik reddi → pending
    def test_algo_filled_orderid_mismatch_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        self._linked_order(status="FILLED")
        orig_q = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            o = orig_q(symbol, order_id, client_order_id)
            if o is not None:           # yanıttaki orderId ÇELİŞKİLİ
                o = dict(o)
                o["orderId"] = 888001
            return o

        self.ex.query_order = query_order
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 8) symbol uyuşmuyor → başka sembolün emri → kimlik reddi → pending
    def test_algo_filled_symbol_mismatch_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        # fake orderId ile bulur ama symbol yanlış → kaynak kontrolü reddeder
        self._linked_order(symbol="BTCUSDT", status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 9) side çelişkisi → SHORT pozisyon SELL ile kapanamaz → pending
    def test_algo_filled_side_mismatch_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        self._linked_order(status="FILLED", side="SELL")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 10) positionSide çelişkisi → SHORT pozisyonda LONG tarafı → pending
    def test_algo_filled_positionside_mismatch_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._fill_algo(prot_cid)
        self._linked_order(status="FILLED", side="BUY",
                           position_side="LONG")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 11) Algo FILLED durumunda query_order GERÇEKTEN çağrılıyor:
    #     sorgu sayısı ve argümanları (symbol, order_id) assert edilir
    def test_algo_filled_query_order_actually_called(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._fill_algo(prot_cid)
        self._linked_order(status="FILLED")
        calls = self._record_queries()
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        # TAM OLARAK BİR sorgu — doğru sembol ve actualOrderId ile
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls, [("ETHUSDT", 990003)])
        self.assertEqual(self._pstatus(), P_TRIGGERED)

    # 12) tekrarlı recovery aynı emri yeniden finalize ETMEZ (tarama boş;
    #     doğrudan çağrı idempotent no-op; yeni POST/event YOK)
    def test_algo_filled_repeat_recovery_no_refinalize(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._fill_algo(prot_cid)
        self._linked_order(status="FILLED")
        self.assertEqual(len(self._sweep()), 1)      # ilk restart
        posts = [dict(c) for c in self.ex.post_calls]
        n_ev = len(self._events("PROTECTION_CLEANUP_RECOVERY"))
        n_closed = len(self._events("POSITION_CLOSED"))
        # ikinci/üçüncü restart: pending yok → hiçbir işlem YOK
        self.assertEqual(self._sweep(), [])
        self.assertEqual(self._sweep(), [])
        self.assertEqual(self.ex.post_calls, posts)
        self.assertEqual(len(self._events("PROTECTION_CLEANUP_RECOVERY")),
                         n_ev)
        self.assertEqual(len(self._events("POSITION_CLOSED")), n_closed)
        # doğrudan çağrı: idempotent — durum ZATEN terminal, YENİ yazım
        # yan etkisi yok (aynı nihai durum, yeni iptal/event YOK)
        self.assertTrue(
            self.lc._cleanup_protection_verified(1, "ETHUSDT", prot_cid))
        self.assertEqual(self._pstatus(), P_TRIGGERED)
        self.assertEqual(self._order_status(prot_cid), O_TRIGGERED)
        self.assertEqual(self.ex.post_calls, posts)
        cancels = [c for c in self.ex.post_calls
                   if c["method"] == "cancel_algo_order"]
        self.assertEqual(cancels, [])      # tetiklenmiş emir iptal EDİLMEDİ


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
