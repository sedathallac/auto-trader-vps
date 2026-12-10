"""GÖREV 2026-12-10 (P0) — FEED RECOVERY TAM MUTABAKAT VE ENTRY YARIŞI
TESTLERİ.

Düzeltilen kusurlar (canary_live.py risk_tick bölüm 1-2):
  A) İlk feed kesintisi tespitinde eski reconciled_ok=1 DOKUNULMUYORDU —
     kesintiden ÖNCE edinilmiş mutabakat kanıtı girişi açmaya DEVAM
     ediyordu. Artık kesinti anında reconciled_ok=0 +
     feed_recovered_pending_reconcile=1 + süreç-içi bellek yedeği
     yazılır (bellek ÖNCE — DB yazımı patlarsa da fail-closed).
  B) Recovery tek başarılı positionRisk okumasını TAM MUTABAKAT sayıyordu
     (karşılaştırma/defter/koruma doğrulaması YOKTU). Artık
     _feed_recovery_reconcile startup_reconcile ile tutarlı 9 kontrol
     çalıştırır.
  C) reconciled_ok=1 + pending=0 yazımları arasında strateji thread'inin
     giriş yapabileceği yarış aralığı VARDI. Artık güvenli yazım sırası
     (reconciled_ok=1 → pending=0 → bellek False) + nihai kapının İKİ
     durumu da okuması → geçiş yarışı YOK.
  D) Recovery API hatasında erken dönüyordu → enforce/SAFE_EXIT/koruma
     o turda atlanıyordu. Artık erken dönüş YOK.

Zorunlu senaryolar (§4; 11 adet + §3.D):
  (1)  kesinti başlar başlamaz önceki reconciled_ok=1 temizlenir + ENTRY
       bloke (kapasite müsait — blok yalnız latch)
  (2)  feed döner ama positionRisk yerel pozisyonu İÇERMEZ → bloke
  (3)  Binance miktarı ↔ defter uyuşmaz (SIZE_MISMATCH) → bloke
  (4)  defterde olmayan sıfır olmayan Binance pozisyonu → bloke
  (5)  açık emir/algo sorgusu başarısız (5a) veya sahipliği belirsiz
       emir (5b) → bloke
  (6)  açık pozisyonun koruması doğrulanamıyor → bloke
  (7)  positionRisk BAŞARILI ama tam mutabakat BAŞARISIZ →
       reconciled_ok 1 OLMAZ
  (8)  tam mutabakat başarılı → pending latch çözülür + giriş mümkün
  (9)  DB/state yazım hatası → eski reconciled_ok=1 üzerinden ENTRY POST
       GERÇEKLEŞMEZ
  (10) eşzamanlılık: recovery kontrollü barrier noktasında bekletilirken
       strateji thread'i ENTRY dener → mutabakat bitene dek fiziksel
       ENTRY POST sayısı KESİNLİKLE SIFIR
  (11) tam mutabakat sonrası AYNI giriş koşulu yeniden denenir → kapasite
       ve giriş yolu çalışır (FILLED)
  §3.D recovery pending iken çıkış akışı ÇALIŞIR (ENTRY bloke ≠
       SAFE_EXIT engelleme)

Kanıt sözleşmesi: try_entry dönüş değeri TEK BAŞINA kanıt SAYILMAZ —
FakeExchange FİZİKSEL POST sayısı (ex.post_calls) esas alınır.
Ortam: FakeExchange + geçici SQLite (ağ YOK, canlı DB YOK, gerçek emir
YOK).
"""
import os
import sqlite3
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_exchange import ExchangeUnavailable
from tests.blok28_1_fake import T0, FakeClock, FakeExchange, make_canary, prime

H = 3600_000                    # saat (ms) — bar_ts ofsetleri için
BAR = 4 * H


def _entry_posts(ex, baseline=0):
    """Borsaya gönderilen GIRIŞ POST'ları (reduce-only ÇIKIŞ ve algo
    koruma hariç) — baseline sonrası. FİZİKSEL kanıt."""
    return [c for c in ex.post_calls[baseline:]
            if c["method"] == "new_order" and not c.get("reduce_only")]


def _exit_posts(ex, baseline=0):
    return [c for c in ex.post_calls[baseline:]
            if c["method"] == "new_order" and c.get("reduce_only")]


class FeedRecoveryReconcileTests(unittest.TestCase):
    """Her senaryo bağımsız: temiz DB + FakeExchange + cap=2 (üretim)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()

    # ---- yardımcılar -------------------------------------------------------

    def _open(self, notional=50, bar_ts=None, symbol="ETHUSDT"):
        """Doğrulanmış tek pozisyon (FILLED + koruma). Notional 50 →
        engellenen senaryolarda LINK 25 kapasiteye SİĞAR (75 ≤ 100): blok
        cap/notional'dan DEĞİL, yalnız recovery latch'ten gelmelidir."""
        rec = self.lc.try_entry(symbol, 1, 100.0,
                                bar_ts if bar_ts is not None else T0 + 4 * H,
                                self.clock(), notional=notional)[0]
        self.assertEqual(rec["result"], "FILLED")
        return rec

    def _outage_tick(self):
        """Feed kesintisi: İLK tespit anı (§3.A) — bir tick kesinti."""
        self.ex.outage = True
        self.clock.advance(60_000)
        cyc = self.lc.risk_tick(self.clock())
        self.assertTrue(cyc["feed_down"])
        self.ex.outage = False
        self.clock.advance(10_000)
        for s in self.ex.symbols:                    # feed normalleşti
            self.ex.set_mark(s, 100.0)
        return cyc

    def _recovery_tick(self):
        return self.lc.risk_tick(self.clock())

    def _try_entry(self, bar_ofs=3, notional=25, symbol="LINKUSDT"):
        return self.lc.try_entry(symbol, 1, 100.0, T0 + bar_ofs * BAR,
                                 self.clock(), notional=notional)[0]

    def _assert_blocked(self, base, expect_reason=None):
        """ENTRY BLOCKED + FİZİKSEL POST SIFIR + kapasite müsait kanıtı."""
        out = self._try_entry()
        self.assertEqual(out["result"], "BLOCKED")
        blockers = " | ".join(out["blockers"])
        # mutabakat/pending latch her senaryoda aktif olmalı
        self.assertIn("mutabakat bekleniyor", blockers,
                      f"blokerler: {blockers}")
        if expect_reason:
            self.assertIn(expect_reason, blockers)
        # kapasite/notional/filtre YANLIŞLIKLA bloke etmemeli
        self.assertNotIn("OPERATIONAL_POSITION_CAP", blockers,
                         "kapasite müsait — blok cap'ten OLMAMALI")
        self.assertNotIn("notional", blockers.lower(),
                         "notional müsait — blok notional'dan OLMAMALI")
        # FİZİKSEL kanıt: sıfır ENTRY POST'u
        self.assertEqual(len(_entry_posts(self.ex, base)), 0,
                         "fiziksel ENTRY POST sayısı SIFIR olmalı")
        return out

    def _events(self, kind):
        return self.lc.rm.db.execute(
            "SELECT detail FROM risk_events WHERE kind=?", (kind,)
        ).fetchall()

    # ---- (1) kesinti anında reconciled_ok temizlenir + ENTRY bloke ---------

    def test_s1_outage_clears_stale_reconciled_ok_and_blocks(self):
        self._open()
        # başlangıç sözleşmesi: mutabakat kanıtlanmış (eski değer 1)
        self.assertEqual(self.lc._get_state("reconciled_ok"), "1")
        self.assertEqual(self.lc._get_state(
            "feed_recovered_pending_reconcile"), "0")
        base = len(self.ex.post_calls)
        self._outage_tick()
        # §3.A: İLK kesinti tespitinde eski reconciled_ok=1 GEÇERSİZ
        self.assertEqual(self.lc._get_state("reconciled_ok"), "0",
                         "kesinti anında reconciled_ok temizlenmeli")
        self.assertEqual(self.lc._get_state(
            "feed_recovered_pending_reconcile"), "1")
        self.assertTrue(self.lc._feed_pending_reconcile_memory,
                        "süreç-içi bellek yedeği set edilmeli")
        self.assertTrue(self.lc._get_state("feed_down_ts"))
        # kesinti devam ederken giriş (önceki reconciled_ok=1'e rağmen)
        self._assert_blocked(base, expect_reason="kesintide")
        # kilit feed geri döndü ama mutabakat KANITSIZ → kendiliğinden
        # açılmaz (§3.A son cümle): pending latch hâlâ set
        self.assertEqual(self.lc._get_state(
            "feed_recovered_pending_reconcile"), "1")

    # ---- (2) positionRisk yerel pozisyonu içermiyor -------------------------

    def test_s2_positionrisk_missing_local_position_blocks(self):
        self._open()
        self._outage_tick()
        # kısmi iyileşme: mark feed döndü ama positionRisk yerel pozisyonu
        # İÇERMIYOR (eksik okuma)
        orig = self.ex.position_risk

        def empty_position_risk():
            return []                    # yerel pozisyon YOK (eksik okuma)
        self.ex.position_risk = empty_position_risk
        base = len(self.ex.post_calls)
        cyc = self._recovery_tick()
        self.assertTrue(cyc.get("reconcile_pending"),
                        "eksik positionRisk → recovery tamamlanmamış")
        self.assertEqual(self.lc._get_state(
            "feed_recovered_pending_reconcile"), "1")
        self.assertEqual(self.lc._get_state("position_state_unknown"), "1")
        self._assert_blocked(base)
        self.ex.position_risk = orig

    # ---- (3)+(7) SIZE_MISMATCH: okuma BAŞARILI, mutabakat BAŞARISIZ --------

    def test_s3_size_mismatch_blocks_and_reconciled_ok_not_set(self):
        rec = self._open()
        pos = self.lc.rm._pos(rec["pos_id"])
        self._outage_tick()
        # borsa miktarı defterle UYUŞMUYOR (okuma kendisi BAŞARILI)
        self.ex.set_position("ETHUSDT", pos["units"] * 0.5, pos["entry_px"])
        base = len(self.ex.post_calls)
        cyc = self._recovery_tick()
        self.assertTrue(cyc.get("reconcile_pending"))
        # startup `ok`'ı SIZE_MISMATCH'i KAPSAMAZ (result OK döner) —
        # tam mutabakat kontrol 9'da drift latch'i yakalar
        self.assertIn("unowned_position_seen",
                      str(cyc.get("feed_reconcile", "")))
        # §4 senaryo 7: positionRisk BAŞARILI ama tam mutabakat BAŞARISIZ
        # → reconciled_ok 1 OLMAZ
        self.assertEqual(self.lc._get_state("reconciled_ok"), "0",
                         "başarılı positionRisk tek başına reconciled_ok "
                         "YAZMAMALI (senaryo 7)")
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "1")
        self._assert_blocked(base)
        self.assertEqual(self.lc._get_state(
            "feed_recovered_pending_reconcile"), "1")

    # ---- (4) defterde olmayan Binance pozisyonu ------------------------------

    def test_s4_unowned_exchange_position_blocks(self):
        self._open()
        self._outage_tick()
        # 'başka biri' açmış pozisyon (defterde YOK)
        self.ex.set_position("BTCUSDT", 0.01, 100.0)
        base = len(self.ex.post_calls)
        cyc = self._recovery_tick()
        self.assertTrue(cyc.get("reconcile_pending"))
        self.assertIn("unowned_pos=True",
                      str(cyc.get("feed_reconcile", "")))
        self.assertEqual(self.lc._get_state("reconciled_ok"), "0")
        self._assert_blocked(base)

    # ---- (5) emir/algo sorgusu başarısız veya sahipliği belirsiz ------------

    def test_s5a_algo_orders_unreadable_blocks(self):
        self._open()
        self._outage_tick()
        # algo koruma emirleri OKUNAMIYOR (kanıt YOK → fail-closed)
        def broken(symbol=None):
            raise ExchangeUnavailable("algo feed down (test enjeksiyonu)")
        self.ex.open_algo_orders = broken
        base = len(self.ex.post_calls)
        cyc = self._recovery_tick()
        self.assertTrue(cyc.get("reconcile_pending"))
        self.assertEqual(self.lc._get_state("unowned_order_seen"), "1",
                         "okunamayan algo → sahiplik kanıtsız latch")
        self._assert_blocked(base)

    def test_s5b_foreign_open_order_blocks(self):
        self._open()
        self._outage_tick()
        # C281 öneksiz yabancı açık EMİR (sahiplik belirsiz)
        self.ex.orders["FOREIGNORD1"] = {
            "orderId": 990001, "symbol": "ETHUSDT", "side": "BUY",
            "type": "LIMIT", "status": "NEW",
            "clientOrderId": "FOREIGNORD1", "positionSide": "BOTH",
            "executedQty": "0", "avgPrice": "0"}
        base = len(self.ex.post_calls)
        cyc = self._recovery_tick()
        self.assertTrue(cyc.get("reconcile_pending"))
        # startup `ok`'ı yabancı EMİRİ kapsamaz (latch yolu) — kontrol 9
        # yakalar
        self.assertIn("unowned_order_seen",
                      str(cyc.get("feed_reconcile", "")))
        self.assertEqual(self.lc._get_state("unowned_order_seen"), "1")
        self._assert_blocked(base)

    # ---- (6) açık pozisyonun koruması doğrulanamıyor -------------------------

    def test_s6_protection_unverifiable_blocks(self):
        self._open()
        self._outage_tick()
        # yalnız BU sembolün algo sorgusu hata verir (F-c enjeksiyon
        # deseni): toplu okuma başarılı, pozisyon bazlı doğrulama değil
        orig = self.ex.open_algo_orders

        def broken(symbol=None):
            if symbol == "ETHUSDT":
                raise ExchangeUnavailable(
                    "algo feed down (test enjeksiyonu)")
            return orig(symbol)
        self.ex.open_algo_orders = broken
        base = len(self.ex.post_calls)
        cyc = self._recovery_tick()
        self.assertTrue(cyc.get("reconcile_pending"))
        self.assertIn("protection_unverifiable",
                      str(cyc.get("feed_reconcile", "")),
                      "zorla koruma doğrulaması (kontrol 8) latch'i "
                      "görmeli — bayat kanıt YOK")
        self.assertEqual(self.lc._get_state("protection_unverifiable"), "1")
        self._assert_blocked(base, expect_reason="koruma emri doğrulanamıyor")

    # ---- (8) tam mutabakat başarılı → latch çözülür + giriş mümkün ----------

    def test_s8_full_reconcile_success_releases_latch_and_entry(self):
        self._open()
        self._outage_tick()
        base = len(self.ex.post_calls)
        cyc = self._recovery_tick()
        self.assertEqual(cyc.get("feed_reconcile"), "OK")
        self.assertFalse(cyc.get("reconcile_pending"))
        self.assertEqual(self.lc._get_state(
            "feed_recovered_pending_reconcile"), "0")
        self.assertEqual(self.lc._get_state("reconciled_ok"), "1")
        self.assertFalse(self.lc._feed_pending_reconcile_memory)
        self.assertGreaterEqual(len(self._events("FEED_RECONCILED")), 1)
        # kapasite kanıtı + giriş yolu çalışır (aynı anda senaryo 11)
        self.assertLess(self.lc._operational_entry_slots()[0], 2)
        out = self._try_entry()
        self.assertEqual(out["result"], "FILLED",
                         "tam mutabakat sonrası giriş mümkün olmalı")
        self.assertEqual(len(_entry_posts(self.ex, base)), 1)

    # ---- (9) DB yazım hatası → eski reconciled_ok=1 girişi AÇMAZ ------------

    def test_s9_db_write_error_no_entry_via_stale_reconciled_ok(self):
        self._open()
        self.assertEqual(self.lc._get_state("reconciled_ok"), "1")
        # latch anahtarlarının DB yazımını KIR (sqlite yerinde arıza)
        orig_set = self.lc._set_state

        def broken_set(key, value):
            if key in ("reconciled_ok",
                       "feed_recovered_pending_reconcile"):
                raise sqlite3.OperationalError(
                    "disk I/O error (test enjeksiyonu)")
            return orig_set(key, value)
        self.lc._set_state = broken_set
        base = len(self.ex.post_calls)
        self._outage_tick()
        # latch yazımı PATLADI — DB'de ESKİ reconciled_ok=1 duruyor...
        self.assertEqual(self.lc._get_state("reconciled_ok"), "1")
        # ...ama süreç belleği fail-closed tuttu
        self.assertTrue(self.lc._feed_pending_reconcile_memory)
        self.assertGreaterEqual(
            len(self._events("FEED_OUTAGE_LATCH_WRITE_ERROR")), 1,
            "latch yazım hatası görünür olay üretmeli")
        # §4 senaryo 9: eski reconciled_ok=1 üzerinden ENTRY POST YOK
        self._assert_blocked(base)
        # --- DB düzeldi: recovery tamamlanır, giriş açılır ---
        self.lc._set_state = orig_set
        cyc = self._recovery_tick()
        self.assertEqual(cyc.get("feed_reconcile"), "OK")
        out = self._try_entry(bar_ofs=4)
        self.assertEqual(out["result"], "FILLED")
        self.assertEqual(len(_entry_posts(self.ex, base)), 1)

    # ---- (9b) son state yazımı hatası → başarı raporlanamaz ---------------

    def test_s9b_pending_clear_write_failure_is_not_reported_success(self):
        """reconciled_ok=1 yazımı başarılı fakat pending=0 yazımı başarısız:
        recovered False kalmalı; ENTRY fiziksel POST sıfır olmalı."""
        self._open()
        self._outage_tick()

        orig_set = self.lc._set_state
        reconciled_one_written = False
        pending_clear_failed = False

        def broken_set(key, value):
            nonlocal reconciled_one_written, pending_clear_failed

            if key == "reconciled_ok" and str(value) == "1":
                result = orig_set(key, value)
                reconciled_one_written = True
                return result

            if key == "feed_recovered_pending_reconcile" and str(value) == "0":
                self.assertTrue(
                    reconciled_one_written,
                    "pending temizlenmeden önce reconciled_ok=1 yazılmış olmalı")
                pending_clear_failed = True
                raise sqlite3.OperationalError(
                    "disk I/O error: pending clear injection")

            return orig_set(key, value)

        self.lc._set_state = broken_set
        base = len(self.ex.post_calls)

        cyc = self._recovery_tick()

        self.assertTrue(reconciled_one_written)
        self.assertTrue(pending_clear_failed)

        self.assertEqual(cyc.get("feed_reconcile"), "latch_write_error")
        self.assertTrue(cyc.get("reconcile_pending"))
        self.assertEqual(self.lc._get_state("reconciled_ok"), "0")
        self.assertEqual(
            self.lc._get_state("feed_recovered_pending_reconcile"), "1")
        self.assertTrue(self.lc._feed_pending_reconcile_memory)

        self.assertEqual(len(self._events(
            "FEED_RECONCILE_LATCH_WRITE_ERROR")) >= 1, True)

        # Kapasite müsait olsa da fiziksel ENTRY POST kesinlikle sıfır.
        self._assert_blocked(base)

        # DB yazımı düzeldi: sonraki tam recovery başarılı olmalı.
        self.lc._set_state = orig_set
        cyc2 = self._recovery_tick()

        self.assertEqual(cyc2.get("feed_reconcile"), "OK")
        self.assertFalse(cyc2.get("reconcile_pending"))
        self.assertEqual(
            self.lc._get_state("feed_recovered_pending_reconcile"), "0")
        self.assertEqual(self.lc._get_state("reconciled_ok"), "1")
        self.assertFalse(self.lc._feed_pending_reconcile_memory)

        out = self._try_entry(bar_ofs=4)
        self.assertEqual(out["result"], "FILLED")
        self.assertEqual(len(_entry_posts(self.ex, base)), 1)

    # ---- (10)+(11) eşzamanlılık: barrier'da beklerken fiziksel POST SIFIR ---

    def test_s10_concurrent_entry_during_recovery_zero_physical_posts(self):
        """Recovery kontrollü bir barrier noktasında bekletilirken strateji
        thread'i (üretimde canary-strategy; burada ana thread) ENTRY dener:
        mutabakat tamamlanana dek FakeExchange fiziksel ENTRY POST sayısı
        KESİNLİKLE sıfır. Sonra AYNI koşul yeniden denenir → FILLED
        (senaryo 11: kapasite + giriş yolu sağlam)."""
        self._open()
        self._outage_tick()
        # barrier'lı startup_reconcile: recovery (kontrol 1-6 gövdesi)
        # kontrollü noktada bekletilir
        entered = threading.Event()
        release = threading.Event()
        orig_startup = self.lc.startup_reconcile

        def slow_startup(emit_event=True):
            entered.set()
            self.assertTrue(release.wait(timeout=10),
                            "barrier serbest bırakılmalı")
            return orig_startup(emit_event=emit_event)
        self.lc.startup_reconcile = slow_startup
        base = len(self.ex.post_calls)
        errors = []

        def risk_loop():
            try:
                self.lc.risk_tick(self.clock())
            except Exception as e:  # pragma: no cover  # noqa: BLE001
                errors.append(e)
        t = threading.Thread(target=risk_loop)
        t.start()
        self.assertTrue(entered.wait(timeout=5),
                        "risk thread recovery'e ulaşmalı")
        # --- mutabakat BARRIER'DA: strateji thread'i ENTRY dener ---
        out = self._try_entry()
        self.assertEqual(out["result"], "BLOCKED")
        blockers = " | ".join(out["blockers"])
        self.assertIn("mutabakat bekleniyor", blockers)
        self.assertNotIn("OPERATIONAL_POSITION_CAP", blockers,
                         "kapasite müsait — blok cap'ten OLMAMALI")
        self.assertNotIn("notional", blockers.lower(),
                         "notional müsait — blok notional'dan OLMAMALI")
        # FİZİKSEL kanıt: mutabakat bitene kadar ENTRY POST sayısı SIFIR
        self.assertEqual(len(_entry_posts(self.ex, base)), 0,
                         "recovery barrier'ında beklerken fiziksel ENTRY "
                         "POST'u KESİNLİKLE sıfır olmalı")
        # --- mutabakatı tamamla ---
        release.set()
        t.join(timeout=10)
        self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(self.lc._get_state(
            "feed_recovered_pending_reconcile"), "0")
        self.assertFalse(self.lc._feed_pending_reconcile_memory)
        # --- senaryo 11: AYNI giriş koşulu yeniden denenir (bar ilerletildi:
        #     sinyal özdeşliği dedup'ı ayrı kapıdır, burada giriş YOLU
        #     test edilir) ---
        out2 = self._try_entry(bar_ofs=4)
        self.assertEqual(out2["result"], "FILLED",
                         "tam mutabakat sonrası AYNI koşul girmeli")
        self.assertEqual(len(_entry_posts(self.ex, base)), 1)

    # ---- §3.D: recovery pending iken çıkış akışı ÇALIŞIR --------------------

    def test_s3d_pending_recovery_does_not_stop_safe_exit(self):
        """ENTRY bloke ≠ REDUCE/PROTECT/SAFE_EXIT engelleme. Recovery
        beklemedeyken risk çıkışı gönderilir ve SONRAKİ tick'te
        doğrulanır (eski kod recovery hatasında erken dönüyordu →
        _progress_exit o turda ATLANIYORDU)."""
        rec = self._open()
        self._outage_tick()
        # recovery'yi sürekli beklemede tutan kusur: yabancı pozisyon
        self.ex.set_position("BTCUSDT", 0.01, 100.0)
        base = len(self.ex.post_calls)
        cyc = self._recovery_tick()
        self.assertTrue(cyc.get("reconcile_pending"))
        # giriş bloke (fiziksel kanıt)
        self._assert_blocked(base)
        # --- risk yönetimi DEVAM EDER: güvenli çıkış başlat ---
        # çıkış POST'u UYGULANIR ama borsa yanıtı timeout → EXIT_UNKNOWN:
        # çözüm SONRAKİ tick'in _progress_exit'ine kalır (eski kod
        # recovery hatasında erken dönüp bu turu ATLIYORDU)
        self.ex.timeout_client_ids.add("C281X1n1")
        r = self.lc.initiate_risk_exit(rec["pos_id"], "POSITION_LOSS_LIMIT")
        self.assertEqual(r.get("status"), "EXIT_UNKNOWN")
        self.assertEqual(len(_exit_posts(self.ex, base)), 1,
                         "pending recovery EXIT POST'unu engellemez")
        # doğrudan çağrılan çıkış pozisyonu OPEN bırakır (SAFE_EXIT
        # işareti enforce işidir); çözüm sonraki tick'te
        self.assertEqual(self.lc._live_pos_row(rec["pos_id"])
                         ["exit_status"], "EXIT_UNKNOWN")
        # --- sonraki tick: hâlâ pending AMA çıkış SORGU ile çözülür ---
        self.clock.advance(61_000)
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
        cyc2 = self._recovery_tick()
        self.assertTrue(cyc2.get("reconcile_pending"),
                        "yabancı pozisyon dururken recovery beklemede")
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertEqual(pos["status"], "CLOSED",
                         "çıkış akışı pending recovery'den BAĞIMSIZ "
                         "ilerlemeli (§3.D — erken dönüş YOK)")
        self.assertEqual(self.lc._live_pos_row(rec["pos_id"])
                         ["exit_status"], "EXIT_CONFIRMED")
        # körlemesine yeniden POST EDİLMEDİ (tek exit POST'u)
        self.assertEqual(len(_exit_posts(self.ex, base)), 1)
        # giriş hâlâ bloke + fiziksel ENTRY POST hâlâ SIFIR
        self.assertEqual(len(_entry_posts(self.ex, base)), 0)
        out = self._try_entry(bar_ofs=4)
        self.assertEqual(out["result"], "BLOCKED")


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
