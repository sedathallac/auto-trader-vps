"""GÖREV 2026-11-28 — SQLITE TRANSACTION YARIŞI VE TRIGGERED ORDER
CLEANUP DÜZELTMESİ testleri. Yalnızca BU iki kusurun yeni senaryoları
(önceki 11 recovery, 12 actualOrderId/CAS, 17 fallback ve 2 regression
paketleri TEKRAR ÇALIŞTIRILMAZ).

KUSUR 1 — `_finalize_close` kritik bölümü: koşullu positions UPDATE +
rowcount kontrolü + live_positions işaretleri + tek commit artık aynı
`with self._lock:` bloğunda. Eski yapıda UPDATE (`_db_execute` kilidi
bırakır) ile lock bloğu arasında başka thread aynı SQLite bağlantısında
commit yapabiliyordu → CLOSED, P_CLEANUP/X_CONFIRMED yazılmadan kalıcı
olabiliyordu.

KUSUR 2 — TRIGGERED algo cleanup'ı: actualOrderId ZORUNLU; bağlı normal
emir `query_order` (salt-okunur) ile sorgulanır ve kimliği doğrulanır
(orderId + symbol birebir; clientOrderId çelişki kontrolü). NEW/
PARTIALLY_FILLED → bağlı emir AÇIK → pending; FILLED → P_TRIGGERED;
CANCELED/EXPIRED/REJECTED → P_CANCELED. Algo düzeyi FILLED: doküman
algoStatus enum'u listelemediğinden (semantik belirsiz) normal emir
sorgusu YAPILMAKSIZIN tamam sayılır.

Test-lokal fixture onarımı (paylaşılan fake DOKUNULMADI): FakeExchange
`query_order` IOC-benzeri davranışla PARTIALLY_FILLED'ı EXPIRED'a
değiştirir; gerçek Binance GET /fapi/v1/order SALT-OKUNURdur (durum
değiştirmez) — PARTIALLY_FILLED senaryosu yerinde sarmalanarak gerçek
semantik restore edilir (taban sınıfın yeni_order/query_order yamalarıyla
aynı desen).

Ağ çağrısı YOK (FakeExchange), gerçek DB YOK (izole TemporaryDirectory),
yeni emir POST YOK.
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    T_ENTRY, DT_CLOSE)
from tests.test_protection_cleanup_recovery_20261128 import RecoveryBase
from canary_live import (X_CONFIRMED, P_CLEANUP, P_CANCELED, P_TRIGGERED,
                         O_CANCELED, O_TRIGGERED)


# ---------------------------------------------------------------------------
# KUSUR 1 — _finalize_close transaction kilit aralığı
# ---------------------------------------------------------------------------

class TestTransactionCriticalSection(RecoveryBase):
    """İki thread ile GERÇEK kilit aralığı: finalize transaction'ı açıkken
    başka thread'in aynı bağlantıda commit yapan işlemi (_set_state)
    denemesi — eski kodda araya girebiliyordu, yeni kritik bölümde
    edemez."""

    def test_two_thread_no_interleaved_commit(self):
        pos, qty, prot_cid = self._armed()
        self.ex.outage = True      # cleanup pending kalsın (P_CLEANUP görünür)
        a_in_critical = threading.Event()
        b_done = threading.Event()
        b_committed_early = threading.Event()
        orig = self.lc._update_live_pos

        def update_live_pos(*a, **kw):
            # finalize kritik bölümünün İÇİNDEYİZ (positions UPDATE işlendi,
            # commit HENÜZ yok). Bu pencerede B commit yapabilir mi?
            a_in_critical.set()
            if b_done.wait(0.5):
                b_committed_early.set()   # eski kusur: araya girme BAŞARILI
            return orig(*a, **kw)

        self.lc._update_live_pos = update_live_pos
        result = {}

        def finalize():
            try:
                result["ret"] = self.lc._finalize_close(
                    pos, 97.0, 0.025, T_ENTRY + DT_CLOSE, source="thr")
            except Exception as e:            # pragma: no cover
                result["err"] = e

        def committer():
            a_in_critical.wait(5)
            # aynı SQLite bağlantısında commit yapan işlem — _set_state
            # (_db_execute UPDATE + db.commit)
            self.lc._set_state("probe_two_thread", "1")
            b_done.set()

        tb = threading.Thread(target=committer)
        tf = threading.Thread(target=finalize)
        tb.start()
        tf.start()
        tf.join(15)
        tb.join(15)
        self.ex.outage = False
        # B, A'nın transaction'ı tamamlanmadan commit edemedi
        self.assertFalse(b_committed_early.is_set())
        self.assertNotIn("err", result)
        self.assertIsNotNone(result.get("ret"))
        # B yine de (A'dan SONRA) tamamlandı — yazımı kalıcı
        self.assertTrue(b_done.is_set())
        self.assertEqual(self.lc._get_state("probe_two_thread"), "1")
        # CLOSED + X_CONFIRMED + P_CLEANUP BİRLİKTE kalıcı (atomik)
        self.assertEqual(self.lc.rm._pos(1)["status"], "CLOSED")
        lp = self.lc._live_pos_row(1)
        self.assertEqual(lp["exit_status"], X_CONFIRMED)
        self.assertEqual(lp["protection_status"], P_CLEANUP)

    def test_failure_before_commit_rolls_back_both(self):
        pos, qty, prot_cid = self._armed()
        p_before = self._pstatus()

        def update_live_pos(*a, **kw):
            # positions UPDATE BAŞARILI olduktan sonra, live_positions
            # yazımı commit öncesi hata verdi
            raise RuntimeError(
                "simüle: live_positions yazımı commit öncesi hata")

        self.lc._update_live_pos = update_live_pos
        with self.assertRaises(RuntimeError):
            self.lc._finalize_close(pos, 97.0, 0.025, T_ENTRY + DT_CLOSE,
                                    source="fail_sim")
        del self.lc._update_live_pos      # örnek yamasını kaldır
        # ikisi de ROLLBACK: muhasebe YOK, işaret YOK, event YOK
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")
        self.assertEqual(row["realized"], 0.0)
        lp = self.lc._live_pos_row(1)
        self.assertNotEqual(lp["exit_status"], X_CONFIRMED)
        self.assertEqual(lp["protection_status"], p_before)
        self.assertEqual(len(self._events("POSITION_CLOSED")), 0)
        # temiz retry: CAS hâlâ OPEN ile eşleşir — kapanış tamamlanır
        ret = self.lc._finalize_close(pos, 97.0, 0.025, T_ENTRY + DT_CLOSE,
                                      source="retry")
        self.assertIsNotNone(ret)
        self.assertEqual(self.lc.rm._pos(1)["status"], "CLOSED")
        lp = self.lc._live_pos_row(1)
        self.assertEqual(lp["exit_status"], X_CONFIRMED)
        # retry'ın inline temizliği: algo NEW → doğrulamalı iptal tamam
        self.assertEqual(lp["protection_status"], P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)


# ---------------------------------------------------------------------------
# KUSUR 2 — TRIGGERED algo → actualOrderId → normal emir doğrulaması
# ---------------------------------------------------------------------------

class TestTriggeredLinkedOrder(RecoveryBase):
    """TRIGGERED korumanın bağlı normal emri (actualOrderId) gerçeğin
    borsadan sorgulanarak doğrulanması; açık emir → pending, terminal
    durum → gerçek nihai durum.

    Not: her senaryo AYRI test yöntemi — aynı yöntem içinde ikinci
    `_armed()` çağrısı DUPLICATE_SIGNAL üretir (instance sinyal belleği)."""

    def _linked_order(self, order_id=990003, symbol="ETHUSDT",
                      status="FILLED", coid="ALGOLINK990003"):
        """TRIGGERED algo'nun borsadaki bağlı normal emri (algo motoru
        yerleştirdi — clientOrderId bizim önekimizde DEĞİL). GÖREV
        2026-11-28 katı alan düzeltmesi fixture onarımı: gerçek
        GET /fapi/v1/order yanıtı positionSide'ı HER ZAMAN taşır —
        kurulum pozisyonu SHORT (hedge tarafı)."""
        o = {"orderId": order_id, "symbol": symbol, "side": "BUY",
             "type": "STOP_MARKET", "status": status,
             "clientOrderId": coid, "executedQty": "1.0",
             "avgPrice": "97.0", "positionSide": "SHORT"}
        self.ex.orders[coid] = o
        return o

    def _trigger_algo(self, prot_cid, order_id=990003):
        a = self.ex.algos[prot_cid]
        a["algoStatus"] = "TRIGGERED"
        a["status"] = "TRIGGERED"
        if order_id is not None:
            a["actualOrderId"] = str(order_id)

    def _patch_readonly_linked_query(self):
        """Zorunlu fixture onarımı (test-lokal): fake query_order
        PARTIALLY_FILLED'ı EXPIRED'a çevirir (IOC-benzeri); gerçek
        Binance GET /fapi/v1/order SALT-OKUNURdur — bağlı emir senaryosu
        için gerçek semantik restore edilir."""
        orig_q = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            o = orig_q(symbol, order_id, client_order_id)
            if o is not None and order_id == 990003 \
                    and o.get("status") == "EXPIRED":
                o = dict(o)
                o["status"] = "PARTIALLY_FILLED"
            return o

        self.ex.query_order = query_order

    # 1) bağlı emir NEW → AÇIK → cleanup tamam DEĞİL (pending)
    def test_triggered_linked_new_order_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._assert_crash_state(pos, prot_cid)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(status="NEW")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertNotEqual(self._order_status(prot_cid), O_TRIGGERED)
        self.assertEqual(self.ex.post_calls, posts)   # iptal DENENMEDİ

    # 2) bağlı emir PARTIALLY_FILLED → hâlâ AÇIK → pending
    def test_triggered_linked_partially_filled_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._assert_crash_state(pos, prot_cid)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(status="PARTIALLY_FILLED")
        self._patch_readonly_linked_query()
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 3) bağlı emir FILLED → GERÇEK nihai durum (yanlış canceled YOK)
    def test_triggered_linked_filled_records_real_state(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._assert_crash_state(pos, prot_cid)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_TRIGGERED)
        self.assertEqual(self._order_status(prot_cid), O_TRIGGERED)
        # kanıt kaydı: actualOrderId + bağlı emir durumu order satırında
        self.assertIn("990003", self.lc._order_row(prot_cid)["result"])
        self.assertEqual(self.ex.post_calls, posts)   # iptal YOK

    # 4a) bağlı emir CANCELED → canlı emir YOK → cleanup tamam
    def test_triggered_linked_canceled_complete(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(status="CANCELED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)
        self.assertEqual(self.ex.post_calls, posts)

    # 4b) bağlı emir EXPIRED → canlı emir YOK → cleanup tamam
    def test_triggered_linked_expired_complete(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(status="EXPIRED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)
        self.assertEqual(self.ex.post_calls, posts)

    # 4c) bağlı emir REJECTED → canlı emir YOK → cleanup tamam
    def test_triggered_linked_rejected_complete(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(status="REJECTED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)
        self.assertEqual(self.ex.post_calls, posts)

    # 5a) actualOrderId alanı HİÇ YOK → kanıt YOK → pending (bağlı emir
    #     borsada OLSA BİLE)
    def test_triggered_actualorderid_field_missing_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid, order_id=None)
        self._linked_order(status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 5b) actualOrderId BOŞ string (tetiklenmemiş) → pending
    def test_triggered_actualorderid_empty_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid, order_id="")
        self._linked_order(status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 5c) actualOrderId geçersiz ("abc") → pending
    def test_triggered_actualorderid_invalid_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid, order_id="abc")
        self._linked_order(status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 5d) actualOrderId "0" → pending
    def test_triggered_actualorderid_zero_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid, order_id="0")
        self._linked_order(status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 6) normal emir sorgusu hata veriyor → pending; erişim dönünce tamam
    def test_linked_order_query_failure_stays_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._trigger_algo(prot_cid)
        self._linked_order(status="FILLED")
        self.query_fail = True     # taban yaması: query_order → hata
        try:
            done = self._sweep()
        finally:
            self.query_fail = False
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        # erişim döndü → aynı pending iş tamamlanır
        done2 = self._sweep()
        self.assertEqual(done2, [{"pos_id": 1, "cid": prot_cid,
                                  "done": True}])
        self.assertEqual(self._pstatus(), P_TRIGGERED)

    # 7a) bağlı emir BAŞKA SEMBOLDE (orderId aynı) → kimlik reddi
    def test_linked_order_wrong_symbol_rejected(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(symbol="BTCUSDT", status="FILLED")
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 7b) sorgu yanıtı BAŞKA orderId döndürüyor → kimlik reddi
    def test_linked_order_wrong_orderid_response_rejected(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(status="FILLED")
        orig_q = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            o = orig_q(symbol, order_id, client_order_id)
            if o is not None and order_id == 990003:
                o = dict(o)
                o["orderId"] = 888      # istenen kimlik DEĞİL
            return o

        self.ex.query_order = query_order
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 7c) clientOrderId bizim başka emrimizin kimliği (çelişki) → red
    def test_linked_order_clientid_collision_rejected(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        posts = [dict(c) for c in self.ex.post_calls]
        self._trigger_algo(prot_cid)
        self._linked_order(status="FILLED", coid=prot_cid)
        self.lc._db_execute(
            "UPDATE live_orders SET exchange_id='555' WHERE client_id=?",
            (prot_cid,))
        self.lc.db.commit()
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, posts)

    # 8) algo düzeyi FILLED → SORGUSUZ başarı yolu KALDIRILDI (GÖREV
    #    2026-11-28 algo-FILLED düzeltmesi): FILLED de TRIGGERED gibi
    #    actualOrderId → query_order doğrulama zincirinden geçer
    def test_algo_filled_requires_linked_query(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        a = self.ex.algos[prot_cid]
        a["algoStatus"] = "FILLED"
        a["status"] = "FILLED"
        a["actualOrderId"] = "990003"
        self._linked_order(status="FILLED")
        calls = []
        orig_q = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            calls.append((symbol, order_id))
            return orig_q(symbol, order_id, client_order_id)

        self.ex.query_order = query_order
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_TRIGGERED)
        self.assertEqual(self._order_status(prot_cid), O_TRIGGERED)
        # normal emir SORGULANDI — doğru sembol ve kimlikle
        self.assertEqual(calls, [("ETHUSDT", 990003)])

    # 9) recovery yeniden çalıştığında tamamlanmış işlem TEKRARLANMAZ
    def test_recovery_rerun_no_reprocess_after_linked_completion(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._trigger_algo(prot_cid)
        self._linked_order(status="FILLED")
        self.assertEqual(len(self._sweep()), 1)
        posts = [dict(c) for c in self.ex.post_calls]
        n_ev = len(self._events("PROTECTION_CLEANUP_RECOVERY"))
        n_closed = len(self._events("POSITION_CLOSED"))
        self.assertEqual(self._sweep(), [])
        # doğrudan cleanup çağrısı da no-op (idempotent, kanıt yeniden
        # doğrulanır, durum değişmez, yeni POST yok)
        self.assertTrue(
            self.lc._cleanup_protection_verified(1, "ETHUSDT", prot_cid))
        self.assertEqual(self._pstatus(), P_TRIGGERED)
        self.assertEqual(self._order_status(prot_cid), O_TRIGGERED)
        self.assertEqual(self.ex.post_calls, posts)
        self.assertEqual(len(self._events("PROTECTION_CLEANUP_RECOVERY")),
                         n_ev)
        self.assertEqual(len(self._events("POSITION_CLOSED")), n_closed)


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
