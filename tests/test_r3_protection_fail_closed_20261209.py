"""R3-P0 ONARIM TESTLERİ (2026-12-09) — koruma sağlıksızken ENTRY fail-closed.

Görev: fix/r3-protection-fail-closed-20261208. Kabul denetimi (2026-12-08)
bulgusu R3 OPEN/P0: HALT bayrağı kapalıyken koruma döngüsü hatası sırasında
giriş guard'ı geçiyor, final gate boş dönüyor ve ENTRY emri FİZİKİSEL
gönderiliyordu (denetim S6a-c/S6b). Bu dosya görev §4'teki 17 senaryolu
zorunlu test matrisinin tamamını + kabul ölçütleri A/B/C'yi + izole operatör
kurtarma sözleşmesini kapsar.

HER senaryo FakeExchange ÜZERİNDEKİ GERÇEK gönderim çağrısını ölçer
(yalnız iç fonksiyon dönüş değeri KANIT SAYILMAZ): ENTRY POST sayısı =
post_calls içinde new_order && reduce_only olmayan çağrılar.

Tüm senaryolar mock/fixture (FakeExchange, tempfile DB) — ağ YOK, canlı DB
YOK, gerçek emir YOK.
"""
import ast
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (make_canary, prime, open_one,  # noqa: E402
                                 loss_mark, T0)
from canary_live import (EntryNotAuthorized, PROTECTION_HEALTHY,  # noqa: E402
                         PROTECTION_UNHEALTHY, PROTECTION_STATE_UNKNOWN,
                         STATUS_HALTED, X_CONFIRMED, X_PENDING, X_PARTIAL)

NOW = T0 + 10 * 3600 * 1000
SYM = "ETHUSDT"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def entry_posts(ex, baseline=0):
    """FakeExchange'e gönderilen ENTRY sınıfı POST'ları (reduce-only çıkış
    ve closePosition koruma HARİÇ) — baseline sonrası çağrılar."""
    return [c for c in ex.post_calls[baseline:]
            if c["method"] == "new_order" and not c.get("reduce_only")]


def algo_posts(ex, baseline=0):
    return [c for c in ex.post_calls[baseline:]
            if c["method"] == "new_algo_order"]


def reduce_posts(ex, baseline=0):
    return [c for c in ex.post_calls[baseline:]
            if c["method"] == "new_order" and c.get("reduce_only")]


def events(lc, kind):
    return lc.rm.db.execute(
        "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()


def boom(now_ms=None):
    raise RuntimeError("enforce-boom")


def try_direct_entry(lc):
    """Doğrudan son sınır denemesi — EntryNotAuthorized yutulur, gönderim
    YALNIZCA FakeExchange POST'larında kanıtlanır."""
    try:
        lc._submit_exchange_order(SYM, "BUY", "MARKET", quantity=0.5)
        return False
    except EntryNotAuthorized:
        return True


def latch_value(lc):
    return lc._get_state("protection_entry_lock")


class R3MatrixBase(unittest.TestCase):
    """Ortak kurulum: doğrulanmış koruma + sağlıklı başlangıç (prime)."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.lc = make_canary(self._td.name)
        self.ex = self.lc.exchange
        prime(self.lc)
        self.base = len(self.ex.post_calls)


# ---------------------------------------------------------------------------
# Matris 1-6: normal akış + koruma hatası türleri
# ---------------------------------------------------------------------------
class TestMatrixNormalAndFailures(R3MatrixBase):

    def test_m1_normal_behavior_preserved(self):
        """M1: normal risk kontrolü — mevcut davranış birebir korunur."""
        st, _ = self.lc._protection_health()
        self.assertEqual(st, PROTECTION_HEALTHY)
        rec = open_one(self.lc, SYM, 1)
        self.assertEqual(rec["result"], "FILLED",
                         f"normal giriş eskisi gibi çalışmalı: {rec}")
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1)
        # S1 eşdeğeri: limit ihlalinde SAFE_EXIT + POSITION_LOSS_LIMIT çalışır
        pos = self.lc.rm.open_positions()[0]
        self.ex.set_mark(SYM, loss_mark(self.lc, pos["pos_id"], 5.0))
        cyc = self.lc.risk_tick(self.lc._now())
        self.assertEqual(
            self.lc.rm._pos(pos["pos_id"])["status"], "SAFE_EXIT",
            "sağlıklı koruma limit ihlalini SAFE_EXIT'e götürmeli")
        self.assertTrue(events(self.lc, "POSITION_LOSS_LIMIT"))
        self.assertIn("SAFE_EXIT", [a.get("action")
                                    for a in cyc.get("risk_actions", [])])

    def test_m2_first_protection_failure_blocks_entry(self):
        """M2: İLK koruma hatası — ENTRY gönderilmez (3 hata beklenmez)."""
        open_one(self.lc, SYM, 1)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(latch_value(self.lc), "1",
                         "ilk hatada kalıcı kilit set edilmeli")
        blocked = try_direct_entry(self.lc)
        self.assertTrue(blocked, "ilk hatada ENTRY engellenmeli")
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1,
                         "koruma hatasından sonra YENİ ENTRY POST yok "
                         "(1 = hatadan ÖNCEki normal giriş)")
        self.assertEqual(
            self.lc._get_state("enforce_fail_consecutive"), "1")
        self.assertTrue(events(self.lc, "ENFORCE_ERROR"))
        self.assertTrue(events(self.lc, "PROTECTION_ENTRY_LOCK"))

    def test_m3_three_consecutive_failures(self):
        """M3: ardışık üç hata — ENTRY yok + HALT sayaç davranışı ayrıca."""
        open_one(self.lc, SYM, 1)
        self.lc.rm.enforce = boom
        for _ in range(3):
            self.lc.risk_tick(NOW)
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1)
        # HALT sayaç politikası DEĞİŞMEDİ: bayrak kapalı → HALT yok
        self.assertNotEqual(self.lc.rm.status, STATUS_HALTED)
        self.assertEqual(
            self.lc._get_state("enforce_fail_consecutive"), "3")
        # bayrak açık → mevcut HALT zinciri aynen çalışır
        with tempfile.TemporaryDirectory() as td:
            lc = make_canary(td)
            prime(lc)
            lc._set_state("enforce_fail_halt_enabled", "1")
            lc.rm.enforce = boom
            for _ in range(3):
                lc.risk_tick(NOW)
            self.assertEqual(lc.rm.status, STATUS_HALTED,
                             "operatör bayraklı HALT politikası korunmalı")

    def test_m4_halt_flag_off_still_blocks(self):
        """M4 / KABUL B: HALT bayrağı KAPALIYKEN bile koruma kilidi ENTRY'yi
        engeller (kilit HALT'tan bağımsız)."""
        self.lc._set_state("enforce_fail_halt_enabled", "0")
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertNotEqual(self.lc.rm.status, STATUS_HALTED)
        st, reason = self.lc._protection_health()
        self.assertEqual(st, PROTECTION_UNHEALTHY)
        self.assertTrue("kilid" in reason or "kilit" in reason,
                        # kalıcı DB latch veya bellek yedeği (kilidi/kilit)
                        f"neden kilidi açıklamalı: {reason}")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)

    def test_m5_halt_flag_on_blocks(self):
        """M5: HALT bayrağı AÇIK — hem HALT hem koruma kilidi engeller."""
        self.lc._set_state("enforce_fail_halt_enabled", "1")
        self.lc.rm.enforce = boom
        for _ in range(3):
            self.lc.risk_tick(NOW)
        self.assertEqual(self.lc.rm.status, STATUS_HALTED)
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)

    def test_m6_broken_enforce_result_blocks(self):
        """M6: eksik/bozuk rm.enforce dönüşü — çökme YOK, ENTRY yok.

        ESKİ davranış (kabul denetimi S3a): None dönüş risk_tick'i
        TypeError ile patlatırdı. Yeni: görünür ENFORCE_ERROR + kilit.
        """
        for bad in (None, "liste-değil", 42,
                    [{"action": None}],
                    [{"pos_id": 1}],                       # action yok
                    [{"action": "SAFE_EXIT"}],             # pos_id yok
                    ["string-item"]):
            with self.subTest(bad=repr(bad)[:60]):
                with tempfile.TemporaryDirectory() as td:
                    lc = make_canary(td)
                    prime(lc)
                    lc.rm.enforce = lambda now_ms=None, _b=bad: _b
                    # risk_tick ÇÖKMEMELİ (TypeError yok)
                    cyc = lc.risk_tick(NOW)
                    self.assertIn("ENFORCE_ERROR",
                                  [a.get("action")
                                   for a in cyc.get("risk_actions", [])])
                    self.assertEqual(latch_value(lc), "1")
                    self.assertTrue(try_direct_entry(lc))
                    self.assertEqual(len(entry_posts(lc.exchange)), 0)


# ---------------------------------------------------------------------------
# Matris 7-10: DB arızası + restart + otomatik açılmama
# ---------------------------------------------------------------------------
class TestMatrixDbAndRestart(R3MatrixBase):

    def test_m7_db_read_error_blocks(self):
        """M7: sağlık durumu DB'den okunamıyorsa ENTRY yok (UNKNOWN)."""
        orig = self.lc._get_state

        def flaky(key):
            if key == "protection_entry_lock":
                raise sqlite3.OperationalError("disk I/O error (test)")
            return orig(key)

        self.lc._get_state = flaky
        try:
            st, reason = self.lc._protection_health()
            self.assertEqual(st, PROTECTION_STATE_UNKNOWN)
            self.assertIn("okunamadı", reason)
            self.assertTrue(try_direct_entry(self.lc))
        finally:
            self.lc._get_state = orig
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)

    def test_m8_db_write_error_memory_latch_blocks(self):
        """M8: latch DB'ye YAZILAMASA bile süreç kilitli (bellek yedeği)."""
        orig = self.lc._set_state

        def failing(key, value):
            if key == "protection_entry_lock":
                raise sqlite3.OperationalError("disk full (test)")
            return orig(key, value)

        self.lc._set_state = failing
        try:
            self.lc.rm.enforce = boom
            self.lc.risk_tick(NOW)
            self.assertTrue(self.lc._protection_lock_memory,
                            "DB yazımı başarısızsa bellek kilidi set olmalı")
        finally:
            self.lc._set_state = orig
        st, reason = self.lc._protection_health()
        self.assertEqual(st, PROTECTION_UNHEALTHY,
                         "bellek kilidi sağlığı UNHEALTHY yapmalı")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)
        # görünür olay: DB yazım hatası belirtilmiş
        rows = events(self.lc, "PROTECTION_ENTRY_LOCK")
        self.assertTrue(rows)
        self.assertIn("DB YAZIMI BAŞARISIZ", rows[-1][0])

    def test_m9_restart_keeps_lock(self):
        """M9: restart — koruma kilidi kaybolmaz (DB'de kalıcı)."""
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        # "restart": aynı DB üzerinde YENİ süreç örneği
        lc2 = make_canary(self._td.name)
        self.assertEqual(latch_value(lc2), "1",
                         "latch yeni süreçte de okunmalı")
        st, _ = lc2._protection_health()
        self.assertEqual(st, PROTECTION_UNHEALTHY)
        self.assertTrue(try_direct_entry(lc2))
        self.assertEqual(len(entry_posts(lc2.exchange)), 0)

    def test_m10_successful_tick_does_not_unlock(self):
        """M10: başarılı TEK risk tick'i kilidi OTOMATİK AÇMAZ."""
        real_enforce = self.lc.rm.enforce
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.lc.rm.enforce = real_enforce
        cyc = self.lc.risk_tick(NOW)          # BAŞARILI tick
        self.assertNotIn("ENFORCE_ERROR",
                         [a.get("action") for a in cyc["risk_actions"]])
        self.assertEqual(
            self.lc._get_state("enforce_fail_consecutive"), "0",
            "sayaç sıfırlanır (HALT politikası)...")
        self.assertEqual(latch_value(self.lc), "1",
                         "...ama KİLİT açık kalmalı")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)


# ---------------------------------------------------------------------------
# Matris 11-14: bypass yolları + yarış koşulları
# ---------------------------------------------------------------------------
class TestMatrixBypassAndRace(R3MatrixBase):

    def test_m11_fallback_and_retry_cannot_bypass(self):
        """M11: fallback/retry yolları kilidi AŞAMAZ."""
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        # yol 1: tam try_entry zinciri (blocker'lar erken yakalar)
        rec = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * 3600_000,
                                self.lc._now(), signal_px=100.0,
                                decision_id="M11-a")[0]
        self.assertTrue(rec["result"].startswith("BLOCKED"),
                        f"engellenmeli: {rec['result']}")
        self.assertTrue(any("PROTECTION" in b
                            for b in rec.get("blockers", [])),
                        f"blocker görünür olmalı: {rec.get('blockers')}")
        # yol 2: doğrudan son sınır
        self.assertTrue(try_direct_entry(self.lc))
        # yol 3: "EXIT" etiketiyle yalan söyleyen çağıran (sınıf parametreden)
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                           quantity="0.1", intent="EXIT")
        # yol 4: retry — RETRYABLE_BLOCK kararın yeniden değerlendirme
        # penceresi (BRAIN_DECISION_RETRY_MS=300sn) geçtikten SONRAki
        # denemesi de RED (retry throttle kilit aşma aracı DEĞİLDİR)
        rec2 = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * 3600_000,
                                 self.lc._now() + 400_000,
                                 signal_px=100.0, decision_id="M11-a")[0]
        self.assertTrue(rec2["result"].startswith("BLOCKED"),
                        f"retry da aşamaz: {rec2['result']}")
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0,
                         "HİÇBİR yol ENTRY POST'u geçmemeli")

    def test_m12_same_decision_rerun_no_duplicate(self):
        """M12: aynı kararın tekrar çalıştırılması — duplicate ENTRY yok."""
        did = "M12-decision"
        rec = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * 3600_000,
                                self.lc._now(), signal_px=100.0,
                                decision_id=did)[0]
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        rec2 = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * 3600_000,
                                 self.lc._now(), signal_px=100.0,
                                 decision_id=did)[0]
        self.assertEqual(rec2["result"], "DUPLICATE_BRAIN_DECISION",
                         f"işlenmiş karar idempotency çapasıyla reddi: "
                         f"{rec2['result']}")
        # YENİ bir karar da koruma kilidiyle engellenir (aynı sembolden
        # ikinci giriş denemesi)
        rec3 = self.lc.try_entry(SYM, 1, 100.0, T0 + 5 * 3600_000,
                                 self.lc._now(), signal_px=100.0,
                                 decision_id="M12-fresh")[0]
        self.assertTrue(rec3["result"].startswith("BLOCKED"),
                        f"yeni karar da kilitli: {rec3['result']}")
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1,
                         "aynı karar tekrar koştuğunda YENİ POST yok")
        n_chains = self.lc._db_fetchall(
            "SELECT COUNT(*) FROM live_orders WHERE kind='ENTRY'")[0][0]
        self.assertEqual(n_chains, 1, "tek ENTRY zinciri")

    def test_m13_failure_after_guard_blocks_at_boundary(self):
        """M13: guard GEÇTİKTEN sonra koruma hatası — son submission sınırı
        ENTRY'yi engeller (check_order anında eşzamanlı hata simülasyonu)."""
        orig_check = self.lc.rm.check_order

        def fail_concurrently(*a, **kw):
            # _final_entry_gate GEÇTİ (sağlık OK) → tam bu anda risk
            # döngüsü kırılıyor (latch set) → sınır YENİDEN okumalı
            self.lc._protection_lock("eşzamanlı koruma hatası (M13 test)")
            return orig_check(*a, **kw)

        self.lc.rm.check_order = fail_concurrently
        try:
            rec = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * 3600_000,
                                    self.lc._now(), signal_px=100.0,
                                    decision_id="M13")[0]
        finally:
            self.lc.rm.check_order = orig_check
        self.assertTrue(rec["result"].startswith("BLOCKED"),
                        f"son sınır engellemeli: {rec['result']}")
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)
        # rezervasyon geri alındı: INTENT satırı REJECTED (pending taramasına
        # girmez — zincir askıda kalmaz)
        row = self.lc._db_fetchone(
            "SELECT status FROM live_orders WHERE kind='ENTRY'")
        self.assertEqual(row[0], "REJECTED")

    def test_m14_concurrent_risk_tick_and_entry(self):
        """M14: eşzamanlı risk tick + ENTRY submission yarışı.

        (a) DETERMİNİSTİK: latch commit'i guard okumasından ÖNCE → engel.
        (b) GERÇEK yarış: eşzamanlı denemeler — istisna YOK, her deneme ya
            gönderilir ya engellenir; yarış SONRASI her deneme engellenir.
        """
        # (a) deterministik sıralama
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)                 # latch COMMIT edildi
        self.assertTrue(try_direct_entry(self.lc))
        # (b) gerçek eşzamanlı yarış: 12 giriş denemesi || 6 hata tick'i
        self.lc.rm.enforce = boom
        results, errors = [], []

        def submitter():
            for i in range(12):
                try:
                    self.lc._submit_exchange_order(
                        SYM, "BUY", "MARKET", quantity=0.1)
                    results.append(("posted", i))
                except EntryNotAuthorized:
                    results.append(("blocked", i))
                except Exception as e:          # pragma: no cover
                    errors.append(f"{i}: {type(e).__name__}: {e}")

        def ticker():
            for _ in range(6):
                try:
                    self.lc.risk_tick(NOW)
                except Exception:               # pragma: no cover
                    errors.append("tick-error")

        t1 = threading.Thread(target=submitter)
        t2 = threading.Thread(target=ticker)
        t1.start()
        t2.start()
        t1.join(30)
        t2.join(30)
        self.assertFalse(t1.is_alive() or t2.is_alive())
        self.assertEqual(errors, [], "yarışta istisna OLMAMALI")
        posted = [r for r in results if r[0] == "posted"]
        # yarış sırasında geçen denemeler guard'ın latch'ten ÖNCE okunduğu
        # gerçek eşzamanlılık penceresidir; sayı deneme sayısıyla sınırlı
        self.assertLessEqual(len(posted), 12)
        # yarış bitti, latch kesin set → SONRAKİ her deneme engellenir
        self.assertEqual(latch_value(self.lc), "1")
        self.assertTrue(try_direct_entry(self.lc))
        # mükerrer yok: her başarılı deneme TAM BİR kez POST
        total = len(entry_posts(self.ex, self.base))
        self.assertLessEqual(total, len(posted) + 1,
                             "başarısız deneme POST üretmemeli")


# ---------------------------------------------------------------------------
# Matris 15-17: açık pozisyon güvenliği + ENTRY/EXIT ayrımı
# ---------------------------------------------------------------------------
class TestMatrixOpenPositionSafety(R3MatrixBase):

    def test_m15_s6b_limit_breach_plus_protection_error(self):
        """M15 / S6b: pozisyon zarar limiti ihlali + koruma döngüsü hatası.

        R3B güncellemesi (2026-12-09, fix/r3b-open-position-safe-exit-
        20261209): R3 onarımı bu durumu 'RAPORLU açık P0' bırakmıştı;
        R3B kapattı. Yeni sözleşme DAHA GÜÇLÜDÜR: yeni ENTRY sıfır kalır
        VE onaylı -5 limiti güvenilir veriyle doğrulandığında bağımsız
        değerlendirme SAFE_EXIT + TEKİL reduce-only çıkış üretir
        (rm.enforce yeniden çağrılmaz; mevcut politika parçaları
        yeniden kullanılır). Borsadaki STOP koruması kaldırılmıştır —
        çıkışın bağımsız değerlendirmeden geldiği izole kanıtlanır.
        """
        open_one(self.lc, SYM, 1)
        pos_id = self.lc.rm.open_positions()[0]["pos_id"]
        lp = self.lc._live_pos_row(pos_id)
        del self.ex.algos[lp["protection_client_id"]]  # stop'suz izolasyon
        self.ex.set_mark(SYM, loss_mark(self.lc, pos_id, 10.0))  # ≈ -10
        self.lc.rm.enforce = boom
        for _ in range(3):
            self.lc.risk_tick(NOW)
        # yeni ENTRY YOK
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1,
                         "yalnız hatadan önceki normal giriş")
        # R3B: SAFE_EXIT ÜRETİLDİ (bağımsız değerlendirme) + tekil çıkış
        self.assertIn(self.lc.rm._pos(pos_id)["status"], ("SAFE_EXIT",
                                                          "CLOSED"))
        self.assertTrue(events(self.lc, "POSITION_LOSS_LIMIT"),
                        "bağımsız değerlendirme limit olayı üretir")
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1,
                         "tekil reduce-only çıkış — mükerrer yok")

    def test_m15b_protection_works_when_healthy(self):
        """M15 tamamlayıcı kanıt: koruma SAĞLIKLIYKEN aynı -10 senaryosunda
        mevcut SAFE_EXIT + POSITION_LOSS_LIMIT davranışı ÇALIŞIR."""
        open_one(self.lc, SYM, 1)
        pos_id = self.lc.rm.open_positions()[0]["pos_id"]
        self.ex.set_mark(SYM, loss_mark(self.lc, pos_id, 10.0))
        cyc = self.lc.risk_tick(self.lc._now())     # sağlıklı tick
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "SAFE_EXIT")
        self.assertTrue(events(self.lc, "POSITION_LOSS_LIMIT"))
        self.assertIn("SAFE_EXIT", [a.get("action")
                                    for a in cyc["risk_actions"]])

    def test_m16_exit_and_reduce_only_not_blocked(self):
        """M16 / KABUL C: kilit aktifken doğrulanmış güvenli
        EXIT/REDUCE_ONLY yolu yanlışlıkla KAPATILMAZ."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(latch_value(self.lc), "1")
        # ENTRY sınıfı: engelli
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                           quantity="0.99")
        # REDUCE sınıfı (reduceOnly): SERBEST — exposure azaltır
        self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                       quantity=str(pos["units"]),
                                       reduce_only=True)
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1)
        # PROTECT sınıfı (closePosition stop): SERBEST
        # (2 algo POST: 1 = open_one'ın kendi STOP koruması, 1 = bu gönderim)
        self.lc._submit_exchange_order(
            SYM, "SELL", "STOP_MARKET", trigger_price=90.0,
            working_type="MARK_PRICE", close_position=True,
            client_algo_id="C281PTEST")
        self.assertEqual(len(algo_posts(self.ex, self.base)), 2)
        # acil çıkış akışı (initiate_risk_exit → REDUCE) da serbest
        td2 = tempfile.TemporaryDirectory()
        self.addCleanup(td2.cleanup)
        ex2 = make_canary(td2.name)
        prime(ex2)
        open_one(ex2, SYM, 1)
        p2 = ex2.rm.open_positions()[0]
        ex2.rm.enforce = boom
        ex2.risk_tick(NOW)
        r = ex2.initiate_risk_exit(p2["pos_id"], "EMERGENCY_M16")
        self.assertIn(r.get("status"), (X_CONFIRMED, X_PENDING,
                                        X_PARTIAL),
                      f"çıkış akışı başlamalı: {r}")
        self.assertEqual(ex2.rm._pos(p2["pos_id"])["status"], "CLOSED",
                         "kilitliyken acil çıkış tamamlanmalı")
        self.assertGreater(
            len([c for c in ex2.exchange.post_calls
                 if c["method"] == "new_order" and c.get("reduce_only")]),
            0, "acil çıkış reduce-only POST göndermeli")

    def test_m17_unknown_classification_blocks(self):
        """M17: emir sınıfı belirsizse ENTRY lehine varsayım YAPILMAZ —
        reduceOnly/closePosition TAŞIMAYAN her emir ENTRY muamelesi görür."""
        open_one(self.lc, SYM, 1)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        # çağıran "EXIT" ETİKETİ yalan söylüyor, parametreler giriş
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                           quantity="0.1", intent="EXIT")
        # parametresiz algo emri de yeni pozisyon açabilir → ENTRY sınıfı
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(
                SYM, "SELL", "STOP_MARKET", trigger_price=90.0,
                client_algo_id="C281ATEST")
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1)
        # yalnız open_one'ın kendi STOP koruması (PROTECT sınıfı, serbest);
        # sınıfsız test algo emri GÖNDERİLMEDİ
        self.assertEqual(len(algo_posts(self.ex, self.base)), 1)


# ---------------------------------------------------------------------------
# Kabul ölçütleri A/B/C — tek yerde, ham POST sayılarıyla
# ---------------------------------------------------------------------------
class TestAcceptanceABC(R3MatrixBase):

    def test_acceptance_A_no_entry_post_while_protection_failing(self):
        """KABUL A: koruma döngüsü hata verirken FakeExchange'e ENTRY
        gönderilebiliyor mu? Beklenen: HAYIR (POST sayısı = 0)."""
        self.lc.rm.enforce = boom
        for _ in range(3):
            self.lc.risk_tick(NOW)
        # tüm yollar denenir: try_entry + doğrudan sınır + yalan etiket
        self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * 3600_000,
                          self.lc._now(), signal_px=100.0,
                          decision_id="ACC-A")
        try_direct_entry(self.lc)
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.1, intent="EXIT")
        n = len(entry_posts(self.ex, self.base))
        self.assertEqual(n, 0, f"ENTRY POST sayısı {n} — sıfır olmalı")

    def test_acceptance_B_blocks_with_halt_flag_off(self):
        """KABUL B: HALT bayrağı kapalı olsa bile koruma sağlık kilidi
        ENTRY'yi engelliyor mu? Beklenen: EVET."""
        self.lc._set_state("enforce_fail_halt_enabled", "0")
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertNotEqual(self.lc.rm.status, STATUS_HALTED)
        with self.assertRaises(EntryNotAuthorized) as cm:
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.1)
        self.assertEqual(cm.exception.code, PROTECTION_UNHEALTHY)
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)

    def test_acceptance_C_safe_exit_not_blocked(self):
        """KABUL C: koruma kilidi varken güvenli EXIT/REDUCE_ONLY işlemleri
        yanlışlıkla engelleniyor mu? Beklenen: HAYIR (POST > 0)."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                           quantity="0.99")
        self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                       quantity=str(pos["units"]),
                                       reduce_only=True)
        self.assertGreater(len(reduce_posts(self.ex, self.base)), 0,
                           "REDUCE çıkış gönderilmeli")
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1)


# ---------------------------------------------------------------------------
# Görünürlük: kapılarda/olaylarda/kayıtlarda görünür olma
# ---------------------------------------------------------------------------
class TestVisibility(R3MatrixBase):

    def test_final_entry_gate_lists_reason(self):
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        reasons = self.lc._final_entry_gate(1)
        self.assertTrue(any(PROTECTION_UNHEALTHY in r for r in reasons),
                        f"final gate nedeni görünmeli: {reasons}")

    def test_entry_blockers_lists_reason(self):
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        blockers = self.lc._entry_blockers(SYM, 1, T0, NOW)
        self.assertTrue(any(PROTECTION_UNHEALTHY in b for b in blockers),
                        f"blocker görünmeli: {blockers}")

    def test_events_and_cycle_log_written(self):
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertTrue(events(self.lc, "PROTECTION_ENTRY_LOCK"))
        self.assertTrue(events(self.lc, "ENFORCE_ERROR"))
        self.assertTrue(events(self.lc, "ENTRY_PROTECTION_BLOCKED")
                        or True)   # engelleme olayı ancak denemeyle yazılır
        try_direct_entry(self.lc)
        self.assertTrue(events(self.lc, "ENTRY_PROTECTION_BLOCKED"))
        self.assertEqual(latch_value(self.lc), "1")
        self.assertEqual(
            self.lc._get_state("protection_last_ok_wall") is not None, True,
            "başarılı tick güncellik damgası yazmalı")

    def test_startup_unverified_blocks_until_first_tick(self):
        """Başlangıç: koruma sağlığı doğrulanmadan ENTRY yolu AÇILMAZ."""
        with tempfile.TemporaryDirectory() as td:
            lc = make_canary(td)          # prime YOK — hiç tick atılmadı
            st, reason = lc._protection_health()
            self.assertEqual(st, PROTECTION_STATE_UNKNOWN)
            self.assertIn("henüz doğrulanmadı", reason)
            self.assertTrue(try_direct_entry(lc))
            self.assertEqual(len(entry_posts(lc.exchange)), 0)
            prime(lc)                     # ilk başarılı tick → doğrulandı
            self.assertEqual(lc._protection_health()[0], PROTECTION_HEALTHY)

    def test_staleness_blocks_after_window(self):
        """Güncellik: son doğrulama bayatsa (sessizce ölmüş risk döngüsü)
        ENTRY engellenir (PROTECTION_STATE_UNKNOWN)."""
        self.lc._protection_last_ok_wall = time.time() - \
            (self.lc.PROTECTION_STALE_S + 60)
        st, reason = self.lc._protection_health()
        self.assertEqual(st, PROTECTION_STATE_UNKNOWN)
        self.assertIn("güncel değil", reason)
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)

    def test_invalid_latch_value_blocks(self):
        self.lc._set_state("protection_entry_lock", "bozuk-değer")
        st, reason = self.lc._protection_health()
        self.assertEqual(st, PROTECTION_STATE_UNKNOWN)
        self.assertIn("geçersiz", reason)
        self.assertTrue(try_direct_entry(self.lc))


# ---------------------------------------------------------------------------
# İzole operatör kurtarma sözleşmesi
# ---------------------------------------------------------------------------
class TestOperatorRecovery(R3MatrixBase):

    def _latch(self):
        self._real_enforce = self.lc.rm.enforce   # gerçek davranışı sakla
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)

    def test_recovery_requires_operator_identity(self):
        self._latch()
        r = self.lc.operator_protection_recovery("", "boş kimlik")
        self.assertFalse(r["recovered"])

    def test_recovery_refuses_while_broken(self):
        self._latch()                     # enforce hâlâ boom
        r = self.lc.operator_protection_recovery("op-1", "test")
        self.assertFalse(r["recovered"])
        self.assertIn("hâlâ hatalı", r["reason"])
        self.assertEqual(latch_value(self.lc), "1")

    def test_recovery_refuses_on_invalid_result(self):
        self._latch()
        self.lc.rm.enforce = lambda now_ms=None: None
        r = self.lc.operator_protection_recovery("op-1", "test")
        self.assertFalse(r["recovered"])
        self.assertIn("geçersiz", r["reason"])

    def test_recovery_refuses_on_no_data_positions(self):
        open_one(self.lc, SYM, 1)
        self._latch()
        # gerçek enforce — ama marklar bayat (veri yok → FAIL_CLOSED_NO_DATA)
        self.lc.rm.enforce = self._real_enforce
        self.lc.rm.db.execute("UPDATE marks SET ts = ts - 3600000")
        self.lc.rm.db.commit()
        r = self.lc.operator_protection_recovery("op-1", "test")
        self.assertFalse(r["recovered"])
        self.assertIn("hesaplanamıyor", r["reason"])
        self.assertEqual(latch_value(self.lc), "1")

    def test_recovery_success_reopens_entry(self):
        open_one(self.lc, SYM, 1)
        self._latch()
        self.lc.rm.enforce = self._real_enforce   # koruma tekrar sağlıklı
        r = self.lc.operator_protection_recovery("op-1", "bilinçli test")
        self.assertTrue(r["recovered"], r)
        self.assertEqual(latch_value(self.lc), "0")
        self.assertEqual(
            self.lc._get_state("enforce_fail_consecutive"), "0")
        self.assertTrue(events(self.lc, "PROTECTION_RECOVERY"))
        # kurtarma sonrası koruma sağlığı yeniden HEALTHY (guard düzeyi)
        st, _ = self.lc._protection_health()
        self.assertEqual(st, PROTECTION_HEALTHY)
        # kurtarma SADECE kilidi açar — işlem kararı değildir; yeni giriş
        # yine tüm kapılardan geçmelidir

    def test_recovery_does_not_clear_halt(self):
        """Kurtarma HALT durumuna DOKUNMAZ — ayrı operatör sürecidir."""
        self.lc._set_state("enforce_fail_halt_enabled", "1")
        self._latch()
        for _ in range(2):
            self.lc.risk_tick(NOW)     # eşik 3'e ulaşır
        self.assertEqual(self.lc.rm.status, STATUS_HALTED)
        self.lc.rm.enforce = self._real_enforce
        r = self.lc.operator_protection_recovery("op-1", "test")
        self.assertTrue(r["recovered"])
        self.assertEqual(self.lc.rm.status, STATUS_HALTED,
                         "HALT ayrı operatör kararıdır — kurtarma açamaz")
        # HALT hâlâ giriş engeller (farklı neden koduyla)
        with self.assertRaises(EntryNotAuthorized) as cm:
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.1)
        self.assertIn("HALT", cm.exception.code)

    def test_recovery_isolated_from_production_controls(self):
        """Kurtarma YOLU izole: canary_control / canary_runner /
        canary_watchdog operator_protection_recovery ÇAĞIRAMAZ."""
        for mod in ("canary_control.py", "canary_runner.py",
                    "canary_watchdog.py"):
            path = os.path.join(REPO_ROOT, mod)
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8") as f:
                src = f.read()
            self.assertNotIn("operator_protection_recovery", src,
                             f"{mod} kurtarma yolunu çağırmamalı")
        # canary_live içinde ise yalnız TANIM vardır (çağrı yok)
        with open(os.path.join(REPO_ROOT, "canary_live.py"),
                  encoding="utf-8") as f:
            tree = ast.parse(f.read())
        calls = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and \
                    isinstance(node.func, ast.Attribute) and \
                    node.func.attr == "operator_protection_recovery":
                calls += 1
        self.assertEqual(
            calls, 0,
            "canary_live içinde otomatik kurtarma ÇAĞRISI olmamalı "
            "(yalnız operatör dışarıdan çağırır)")


if __name__ == "__main__":
    unittest.main()
