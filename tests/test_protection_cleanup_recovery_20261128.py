"""GÖREV 2026-11-28 — COMMIT SONRASI KORUMA EMRİ TEMİZLİĞİ DAYANIKLI
RECOVERY testleri. Yalnızca BU görevin yeni senaryoları (mevcut 12
actualOrderId/CAS testi ve önceki 17/2 testlik paketler TEKRAR
ÇALIŞTIRILMAZ).

Mekanizma: `_finalize_close` muhasebe kapanışıyla AYNI SQLite
transaction'da `P_CLEANUP` (PROTECTION_CLEANUP_PENDING) işaretini yazar;
temizlik `_cleanup_protection_verified` ile DOĞRULAMALI yapılır (emrin
gerçek durumu Binance'ten salt-okunur sorguyla; iptal sonucu ASLA
varsayılmaz). Commit sonrası kesinti → pending KALICI → restart
(startup_reconcile) ve risk döngüsü (risk_tick) aynı taramayı idempotent
çalıştırır. `_progress_exit`'in X_CONFIRMED atlama davranışı DEĞİŞMEDİ —
recovery normal pozisyon yönetiminden AYRI akıştır.

Ağ çağrısı YOK (FakeExchange), gerçek DB YOK (izole TemporaryDirectory),
yeni emir POST YOK (yalnız mevcut koruma emri iptali simülasyonu).
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    EnaFlatReconcileBase, T_ENTRY, DT_CLOSE)
from canary_live import (X_CONFIRMED, P_CLEANUP, P_CANCELED, P_TRIGGERED,
                         O_CANCELED, O_TRIGGERED)


class RecoveryBase(EnaFlatReconcileBase):
    """Ortak kurulum: korumalı OPEN pozisyon + crash simülasyonu."""

    def setUp(self):
        super().setUp()
        self._install_faithful_algo_cancel()

    def _install_faithful_algo_cancel(self):
        """Zorunlu fixture onarımı (test-lokal; paylaşılan fake DOKUNULMADI —
        §6 kapsamı + 12/17/2 paketleri tekrar çalıştırılamaz): FakeExchange
        `cancel_algo_order` başarılı iptalda yalnızca `status`="CANCELED"
        yazar, `algoStatus` NEW kalır. Gerçek Binance Query Algo Order
        şemasında DURUM alanı `algoStatus`'tur ve iptal sonrası CANCELED
        gösterir — ikinci cleanup sorgusu sahte NEW yüzünden pending'e
        düşüyordu. Taban sınıfın kendi `new_order`/`query_order` yamalarıyla
        AYNI desen: instance üzerinde yerinde sarmalama."""
        orig = self.ex.cancel_algo_order

        def cancel_algo_order(symbol=None, algo_id=None, client_algo_id=None):
            resp = orig(symbol, algo_id, client_algo_id)
            if client_algo_id and client_algo_id in self.ex.algos:
                a = self.ex.algos[client_algo_id]
                if a["status"] == "CANCELED":
                    a["algoStatus"] = "CANCELED"
            return resp

        self.ex.cancel_algo_order = cancel_algo_order

    def _armed(self):
        """Benimsenmiş SHORT pozisyon + GERÇEK yerleşmiş koruma (prot_cid
        MEVCUT, algo NEW) + borsada pozisyon AÇIK."""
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
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return pos, qty, prot_cid

    def _crash_finalize(self, pos, exit_px=97.0, comm=0.025):
        """Commit ile koruma temizliği ARASINDA servis kesildi simülasyonu:
        finalize'ı Binance erişilemezken çağır — muhasebe + X_CONFIRMED +
        P_CLEANUP işareti commit edilir, temizlik YAPILAMAZ (pending kalır).
        Kesinti sonrası borsa geri döner (outage=False)."""
        ts = T_ENTRY + DT_CLOSE
        self.ex.outage = True
        try:
            r = self.lc._finalize_close(pos, exit_px, comm, ts,
                                        source="crash_sim")
        finally:
            self.ex.outage = False
        self.assertIsNotNone(r)          # muhasebe TAMAM (commit edildi)
        return ts

    def _assert_crash_state(self, pos, prot_cid):
        """Crash-sonrası kalıcı pending durumu: CLOSED + X_CONFIRMED +
        P_CLEANUP — restart sonrası GÖRÜNÜR; event yazıldı, iptal YOK."""
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        lp = self.lc._live_pos_row(1)
        self.assertEqual(lp["exit_status"], X_CONFIRMED)
        self.assertEqual(lp["protection_status"], P_CLEANUP)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)
        # iptal DENENMEDİ bile (outage — temizlik başlamadan kesildi)
        self.assertEqual(self.ex.post_calls, self.posts_before)

    def _sweep(self):
        return self.lc.recover_pending_protection_cleanups()

    def _pstatus(self):
        return self.lc._live_pos_row(1)["protection_status"]

    def _order_status(self, cid):
        return self.lc._order_row(cid)["status"]

    def _events(self, kind):
        return self._pos_events(kind)


class TestCrashRecovery(RecoveryBase):

    # 1) commit sonrası temizlik BAŞLAMADAN crash → restart recovery
    #    pending işi BULUR ve tamamlar
    def test_crash_before_cleanup_restart_recovery_completes(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._assert_crash_state(pos, prot_cid)
        # ---- "restart": recovery taraması pending işi bulur ----
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        # doğrulamalı temizlik: algo hâlâ NEW → iptal edildi + doğrulandı
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)
        self.assertEqual(self.ex.algos[prot_cid]["status"], "CANCELED")
        cancels = [c for c in self.ex.post_calls
                   if c["method"] == "cancel_algo_order"]
        self.assertEqual(len(cancels), 1)
        self.assertEqual(cancels[0]["client_algo_id"], prot_cid)
        # tamamlanan iş denetim kaydı
        self.assertEqual(len(self._events("PROTECTION_CLEANUP_RECOVERY")), 1)
        # pending temizlendi → ikinci tarama boş
        self.assertEqual(self._sweep(), [])

    # 2) temizlik sırasında Binance erişim hatası → pending KORUNUR;
    #    sonra tekrar denenebilir (rule 7)
    def test_binance_unavailable_during_recovery_keeps_pending(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._assert_crash_state(pos, prot_cid)
        # recovery de erişemez → pending KALIR
        self.ex.outage = True
        try:
            done = self._sweep()
        finally:
            self.ex.outage = False
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": False}])
        self.assertEqual(self._pstatus(), P_CLEANUP)
        self.assertEqual(self.ex.post_calls, self.posts_before)
        # erişim döndü → aynı pending iş tamamlanır
        done2 = self._sweep()
        self.assertEqual(done2, [{"pos_id": 1, "cid": prot_cid,
                                  "done": True}])
        self.assertEqual(self._pstatus(), P_CANCELED)

    # 3) iptal başarılı → cleanup TAMAMLANMIŞ işaretlenir (inline yol)
    def test_successful_cancel_marks_cleanup_complete(self):
        pos, qty, prot_cid = self._armed()
        ts = T_ENTRY + DT_CLOSE
        r = self.lc._finalize_close(pos, 97.0, 0.025, ts, source="inline")
        self.assertIsNotNone(r)
        # temizlik aynı çağrıda DOĞRULAMALI olarak tamamlandı
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)
        cancels = [c for c in self.ex.post_calls
                   if c["method"] == "cancel_algo_order"]
        self.assertEqual(len(cancels), 1)
        # pending kalmadı → tarama boş
        self.assertEqual(self._sweep(), [])

    # 4) emir zaten canceled → ikinci cleanup GÜVENLİ no-op
    def test_already_canceled_second_cleanup_noop(self):
        pos, qty, prot_cid = self._armed()
        ts = T_ENTRY + DT_CLOSE
        self.lc._finalize_close(pos, 97.0, 0.025, ts, source="inline")
        posts = [dict(c) for c in self.ex.post_calls]
        events = len(self._events("POSITION_CLOSED"))
        # ikinci (yeniden başlatma sonrası kalan) cleanup çağrısı
        ok = self.lc._cleanup_protection_verified(1, "ETHUSDT", prot_cid)
        self.assertTrue(ok)
        self.assertEqual(self._pstatus(), P_CANCELED)   # durum korunur
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)
        self.assertEqual(self.ex.post_calls, posts)     # YENİ iptal YOK
        self.assertEqual(len(self._events("POSITION_CLOSED")), events)

    # 5) emir triggered → GERÇEK durum doğrulanır; yanlış canceled YAZILMAZ
    #    (iptal de denenmez — tetiklenmiş emri iptal etmek anlamsızdır)
    def test_triggered_order_real_state_verified_not_canceled(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._assert_crash_state(pos, prot_cid)
        # koruma emri kesinti sırasında TETİKLENDİ. GÖREV 2026-11-28 kusur 2
        # fixture onarımı: TRIGGERED artık actualOrderId ile bağlı normal
        # emrin SORGULANMASINI gerektiriyor — bağlı emir borsada FILLED
        # olarak durur (yeni 18-test paketindeki
        # test_triggered_linked_filled_records_real_state ile aynı şekil)
        self.ex.algos[prot_cid]["algoStatus"] = "TRIGGERED"
        self.ex.algos[prot_cid]["status"] = "TRIGGERED"
        self.ex.algos[prot_cid]["actualOrderId"] = "990003"
        # GÖREV 2026-11-28 katı alan düzeltmesi fixture onarımı: gerçek
        # GET /fapi/v1/order yanıtı positionSide'ı HER ZAMAN taşır
        # (kurulum pozisyonu SHORT — hedge tarafı)
        self.ex.orders["ALGOLINK990003"] = {
            "orderId": 990003, "symbol": "ETHUSDT", "side": "BUY",
            "type": "STOP_MARKET", "status": "FILLED",
            "clientOrderId": "ALGOLINK990003", "positionSide": "SHORT",
            "executedQty": str(qty), "avgPrice": "97.0"}
        done = self._sweep()
        self.assertEqual(done, [{"pos_id": 1, "cid": prot_cid,
                                 "done": True}])
        self.assertEqual(self._pstatus(), P_TRIGGERED)   # GERÇEK durum
        self.assertEqual(self._order_status(prot_cid), O_TRIGGERED)
        # iptal POST'u YAPILMADI
        self.assertEqual(self.ex.post_calls, self.posts_before)

    # 6) aynı recovery İKİ KEZ çağrılınca çift işlem OLMAZ
    def test_double_recovery_no_duplicate_work(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self.assertEqual(len(self._sweep()), 1)
        posts = [dict(c) for c in self.ex.post_calls]
        n_ev = len(self._events("PROTECTION_CLEANUP_RECOVERY"))
        n_closed = len(self._events("POSITION_CLOSED"))
        # ikinci çağrı: pending yok → hiçbir işlem YOK
        self.assertEqual(self._sweep(), [])
        self.assertEqual(self.ex.post_calls, posts)
        self.assertEqual(len(self._events("PROTECTION_CLEANUP_RECOVERY")),
                         n_ev)
        self.assertEqual(len(self._events("POSITION_CLOSED")), n_closed)
        self.assertEqual(self._pstatus(), P_CANCELED)

    # 10) recovery sonrası YENİDEN BAŞLATMADA tamamlanmış cleanup yeniden
    #     İŞLENMEZ (tarama boş, durum kalıcı)
    def test_restart_after_completed_recovery_not_reprocessed(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self.assertEqual(len(self._sweep()), 1)      # ilk restart
        posts = [dict(c) for c in self.ex.post_calls]
        self.assertEqual(self._sweep(), [])          # ikinci restart
        self.assertEqual(self._sweep(), [])          # üçüncü restart
        self.assertEqual(self.ex.post_calls, posts)
        self.assertEqual(self._pstatus(), P_CANCELED)

    # 11) POSITION_CLOSED denetim kaydı commit→event arasında kaybolduysa
    #     pending işaretinden bulunur ve muhasebeden YENİDEN yazılır (bir kez)
    def test_missing_position_closed_event_rewritten_once(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        # event kaybı simülasyonu (commit ile event arası kesinti)
        self.lc._db_execute(
            "DELETE FROM risk_events WHERE kind='POSITION_CLOSED'")
        self.lc.db.commit()
        self.assertEqual(len(self._events("POSITION_CLOSED")), 0)
        self._sweep()
        events = self._events("POSITION_CLOSED")
        self.assertEqual(len(events), 1)
        self.assertIn("(recovered)", events[0][0])
        self.assertIn("pos 1 ETHUSDT", events[0][0])
        # ikinci tarama çift yazmaz
        self._sweep()
        self.assertEqual(len(self._events("POSITION_CLOSED")), 1)


class TestRecoveryGuards(RecoveryBase):

    # 7) ilgisiz pos_id / protection_client_id / symbol → HİÇBİR işlem YOK
    def test_unrelated_posid_and_cid_no_action(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        self._assert_crash_state(pos, prot_cid)
        # var olmayan pozisyon
        self.assertFalse(
            self.lc._cleanup_protection_verified(999, "ETHUSDT", prot_cid))
        # yanlış koruma kimliği (defter prot_cid'si ile uyuşmaz)
        self.assertFalse(
            self.lc._cleanup_protection_verified(1, "ETHUSDT", "C281PXX"))
        # yanlış sembol
        self.assertFalse(
            self.lc._cleanup_protection_verified(1, "BTCUSDT", prot_cid))
        # hiçbir exchange çağrısı yapılmadı, pending KORUNDU
        self.assertEqual(self.ex.post_calls, self.posts_before)
        self.assertEqual(self._pstatus(), P_CLEANUP)
        # doğru kimlikle iş devam eder
        self.assertTrue(
            self.lc._cleanup_protection_verified(1, "ETHUSDT", prot_cid))
        self.assertEqual(self._pstatus(), P_CANCELED)

    # 8) pozisyon OPEN iken recovery cleanup YAPMAZ (tarama da seçmez)
    def test_open_position_not_cleaned(self):
        pos, qty, prot_cid = self._armed()
        self.assertEqual(pos["status"], "OPEN")
        # tutarsız işaret simülasyonu: OPEN pozisyonda P_CLEANUP
        self.lc._update_live_pos(1, protection_status=P_CLEANUP)
        # tarama CLOSED birleştirmesi nedeniyle satırı SEÇMEZ
        self.assertEqual(self._sweep(), [])
        # doğrudan çağrı da CLOSED guard'ında durur
        self.assertFalse(
            self.lc._cleanup_protection_verified(1, "ETHUSDT", prot_cid))
        self.assertEqual(self.ex.post_calls, self.posts_before)
        self.assertEqual(self._pstatus(), P_CLEANUP)   # dokunulmadı

    # 9) iki eşzamanlı recovery çağrısı koruma emrini TUTARSIZ duruma
    #    getirmez (cleanup lock serileştirir; tek iptal, tek event)
    def test_concurrent_recovery_consistent(self):
        pos, qty, prot_cid = self._armed()
        self._crash_finalize(pos)
        barrier = threading.Barrier(2)
        results, errors = [], []

        def worker():
            try:
                barrier.wait(timeout=5)
                results.append(self._sweep())
            except Exception as e:              # pragma: no cover
                errors.append(e)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start(); t2.start(); t1.join(10); t2.join(10)
        self.assertEqual(errors, [])
        # tam olarak BİR çalışan iş; diğeri boş tarama
        work = [r for r in results if r]
        self.assertEqual(len(work), 1)
        self.assertEqual(work[0], [{"pos_id": 1, "cid": prot_cid,
                                    "done": True}])
        # tutarlı nihai durum: TEK iptal, TEK event, terminal durum
        self.assertEqual(self._pstatus(), P_CANCELED)
        self.assertEqual(self._order_status(prot_cid), O_CANCELED)
        cancels = [c for c in self.ex.post_calls
                   if c["method"] == "cancel_algo_order"
                   and c["client_algo_id"] == prot_cid]
        self.assertEqual(len(cancels), 1)
        self.assertEqual(len(self._events("POSITION_CLOSED")), 1)
        self.assertEqual(len(self._events("PROTECTION_CLEANUP_RECOVERY")), 1)


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
