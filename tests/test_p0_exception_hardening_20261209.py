"""GÖREV 2026-12-09 (P0) — Aşama 2 + 3.3 EXCEPTION SAĞLAŞTIRMASI TESTLERİ.

Kapsam (devralınan kanıt: 626 × BinanceApiError(-2015) RISK_TICK_ERROR —
9 Aralık 11:38-12:30 TR; eski ağaçta BinanceApiError yalnızca
ExchangeUnavailable yakalayan zincirlerde YAKALANMIYORDU ve tüm risk_tick'i
patlatıyordu):

A) Exception hiyerarşisi (Aşama 2.1): BinanceApiError, ExchangeUnavailable'ın
   ALT SINIFI DEĞİL — `except ExchangeUnavailable` onu YAKALAMAZ. Üçü de
   ExchangeError kardeşi. BinanceApiError endpoint nitelikleri taşır.
B) -2015 auth geri çekilmesi (Aşama 2.4): GERÇEK BinanceFuturesClient üzerinde
   (FakeSession + FakeClock): ilk -2015 sonrası imzalı GET'ler 60 sn boyunca
   ExchangeUnavailable yükseltir VE ağa ÇIKMAZ; public GET ve mutating emirler
   etkilenmez; pencere dolarak kapanır; -2015 DIŞI kodlar pencere AÇMAZ.
C) risk_tick / startup_reconcile -2015 senaryoları (Aşama 2.2 + 3.3,
   FakeExchange + LiveCanary):
   - imzalı okumalarda -2015: tick PATLAMAZ, aşama etiketli olay, drift
     latch → giriş fail-closed, koruma kilidi (operatör kurtarması) AYRI
   - anahtar düzelince OTOMATIK normale dönüş (drift latch kanıtla çözülür)
   - premium_index kesin reddi: mark feed fail-closed erken dönüş
   - feed kurtarma sonrası mutabakatta -2015: reconcile beklemede kalır
   - startup_reconcile -2015: FAIL_CLOSED (reconciled_ok=0)
   - mutating -2015: giriş kesin ret (körlemesine tekrar YOK); koruma
     reddi → fail-closed çıkış zinciri
   - drift latch DB yazımı SQLite lock: BELLEK yedeği yine de bloke eder

Tüm senaryolar mock/fixture — ağ YOK, canlı DB YOK, gerçek emir YOK.
Giriiş gönderimi kanıtı FakeExchange.post_calls üzerinde ölçülür (R3
sözleşmesi: iç dönüş değeri KANIT SAYILMAZ).
"""
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (make_canary, prime, open_one,  # noqa: E402
                                 FakeClock, FakeExchange, T0)
from canary_live import EntryNotAuthorized  # noqa: E402
from canary_exchange import (BinanceFuturesClient, BinanceApiError,  # noqa: E402
                             ExchangeError, ExchangeUnavailable, UnknownResult,
                             AUTH_ERROR_BACKOFF_MS, CODE_INVALID_KEY_IP_PERMS)

NOW = T0 + 10 * 3600 * 1000
SYM = "ETHUSDT"
E2015 = (-2015, "Invalid API-key, IP, or permissions for action.")


def entry_posts(ex, baseline=0):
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


def event_text(lc, kind):
    return " || ".join(r[0] for r in events(lc, kind))


def try_direct_entry(lc):
    try:
        lc._submit_exchange_order(SYM, "BUY", "MARKET", quantity=0.5)
        return False
    except EntryNotAuthorized:
        return True


def latch_value(lc):
    return lc._get_state("protection_entry_lock")


# ===========================================================================
# A) EXCEPTION HİYERARŞİSİ (Aşama 2.1)
# ===========================================================================
class TestExceptionHierarchy(unittest.TestCase):

    def test_a1_binanceapierror_is_not_exchangeunavailable(self):
        """A1: BinanceApiError, ExchangeUnavailable'ın alt sınıfı DEĞİL —
        `except ExchangeUnavailable` onu yakalayamaz (eski kusurun kökü)."""
        self.assertFalse(issubclass(BinanceApiError, ExchangeUnavailable),
                         "BinanceApiError ExchangeUnavailable'a sınıflanmamalı")
        self.assertFalse(issubclass(ExchangeUnavailable, BinanceApiError))
        # üçü de ortak temel sınıfın kardeşleri
        for cls in (BinanceApiError, ExchangeUnavailable, UnknownResult):
            self.assertTrue(issubclass(cls, ExchangeError))
        # DAVRANIŞSAL kanıt: yalnız-EU yakalama BinanceApiError'ı KAÇIRIR
        raised = False
        try:
            try:
                raise BinanceApiError(*E2015)
            except ExchangeUnavailable:
                raise AssertionError("EU yakalaması BAE yakalamamalı")
        except BinanceApiError:
            raised = True
        self.assertTrue(raised)

    def test_a2_binanceapierror_endpoint_attributes(self):
        """A2: kod/mesaj/method/path taşınır; is_auth_permission_error
        yalnız -2015'te True (hızlı tekrar deneme YOK kararının kaynağı)."""
        e = BinanceApiError(-2015, "Invalid API-key, IP, or permissions.",
                            method="GET", path="/fapi/v2/positionRisk")
        self.assertEqual(e.code, -2015)
        self.assertEqual(e.method, "GET")
        self.assertEqual(e.path, "/fapi/v2/positionRisk")
        self.assertTrue(e.is_auth_permission_error())
        for other in (-1021, -2011, -2021, -4014, -1003):
            self.assertFalse(BinanceApiError(other, "x").is_auth_permission_error())
        self.assertEqual(CODE_INVALID_KEY_IP_PERMS, -2015)

    def test_a3_unknownresult_carries_client_id(self):
        """A3: UnknownResult method/path/client_id taşır — körlemesine
        yeniden POST yasağının çözümleme anahtarıdır."""
        e = UnknownResult("POST", "/fapi/v1/order", "C281E1",
                          RuntimeError("timeout"))
        self.assertEqual((e.method, e.path, e.client_id),
                         ("POST", "/fapi/v1/order", "C281E1"))


# ===========================================================================
# B) -2015 AUTH GERİ ÇEKİLMESİ — GERÇEK BinanceFuturesClient (Aşama 2.4)
# ===========================================================================
class FakeResponse:
    def __init__(self, status_code, body, headers=None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakeSession:
    """requests.Session taklidi — çağrı sayar, kuyruktan yanıt verir."""

    def __init__(self):
        self.calls = []
        self.queue = []

    def request(self, method, url, data=None, params=None, headers=None,
                timeout=None):
        self.calls.append({"method": method, "url": url})
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def resp_api_error(code, msg):
    return FakeResponse(400, {"code": code, "msg": msg})


def resp_ok_list():
    return FakeResponse(200, [])


class TestAuthBackoff(unittest.TestCase):

    def make_client(self):
        self.clock = FakeClock(T0)
        self.sess = FakeSession()
        ex = BinanceFuturesClient("test-key", "test-secret",
                                  session=self.sess, clock_ms=self.clock,
                                  sleep=lambda s: None)
        return ex

    def test_b1_first_2015_raises_and_opens_window(self):
        """B1: ilk imzalı GET -2015 → BinanceApiError (kod + uç etiketli);
        geri çekilme penceresi açılır."""
        ex = self.make_client()
        self.sess.queue = [resp_api_error(*E2015)]
        with self.assertRaises(BinanceApiError) as cm:
            ex.position_risk()
        self.assertEqual(cm.exception.code, -2015)
        self.assertTrue(cm.exception.is_auth_permission_error())
        self.assertEqual(cm.exception.method, "GET")
        self.assertEqual(cm.exception.path, "/fapi/v2/positionRisk")
        self.assertGreater(ex._auth_error_until_ms, self.clock(),
                           "pencere açılmalı")

    def test_b2_window_blocks_signed_gets_without_network(self):
        """B2: pencere içinde ikinci imzalı GET → ExchangeUnavailable
        ('auth-error backoff') VE ağa ÇIKILMAZ (API dövülmez)."""
        ex = self.make_client()
        self.sess.queue = [resp_api_error(*E2015)]
        with self.assertRaises(BinanceApiError):
            ex.position_risk()
        self.sess.calls.clear()
        with self.assertRaises(ExchangeUnavailable) as cm:
            ex.position_risk()
        self.assertIn("auth-error backoff", str(cm.exception))
        self.assertEqual(len(self.sess.calls), 0,
                         "pencere içinde imzalı GET ağa ÇIKMAMALI")

    def test_b3_public_get_not_blocked(self):
        """B3: public GET (premium_index) anahtar KULLANMAZ — pencere
        public uçları etkilemez."""
        ex = self.make_client()
        self.sess.queue = [resp_api_error(*E2015)]
        with self.assertRaises(BinanceApiError):
            ex.position_risk()
        self.sess.queue = [resp_ok_list()]
        self.sess.calls.clear()
        rows = ex.premium_index()          # pencere içinde — ÇALIŞMALI
        self.assertEqual(rows, [])
        self.assertEqual(len(self.sess.calls), 1)

    def test_b4_mutating_post_bypasses_backoff(self):
        """B4: mutating emir pencereyi BYPASS eder (idempotent intent +
        client id sözleşmesi; istemci-tarafı emir bloğu YOK)."""
        ex = self.make_client()
        self.sess.queue = [resp_api_error(*E2015)]
        with self.assertRaises(BinanceApiError):
            ex.position_risk()
        self.sess.queue = [resp_ok_list()]
        self.sess.calls.clear()
        resp = ex.new_order(SYM, "BUY", "MARKET", quantity="1")
        self.assertEqual(resp, [])         # kuyruktaki OK yanıt döndü
        self.assertEqual(len(self.sess.calls), 1,
                         "mutating emir pencere içinde bile gönderilmeli")

    def test_b5_window_expires(self):
        """B5: pencere dolduktan sonra imzalı GET yeniden ağa çıkar
        (kalıcı kilitleme YOK — kimlik düzeltmesi yeniden denenir)."""
        ex = self.make_client()
        self.sess.queue = [resp_api_error(*E2015)]
        with self.assertRaises(BinanceApiError):
            ex.position_risk()
        self.clock.advance(AUTH_ERROR_BACKOFF_MS + 1)
        self.sess.queue = [resp_ok_list()]
        self.sess.calls.clear()
        rows = ex.position_risk()
        self.assertEqual(rows, [])
        self.assertEqual(len(self.sess.calls), 1)

    def test_b6_signed_mutating_2015_opens_window(self):
        """B6: imzalı MUTATING -2015 de pencereyi açar (okuma yolları
        kısılır); emir kendisi UnknownResult DEĞİL kesin rettir."""
        ex = self.make_client()
        self.sess.queue = [resp_api_error(*E2015)]
        with self.assertRaises(BinanceApiError) as cm:
            ex.new_order(SYM, "BUY", "MARKET", quantity="1")
        self.assertEqual(cm.exception.code, -2015)
        self.sess.calls.clear()
        self.sess.queue = [resp_ok_list()]
        with self.assertRaises(ExchangeUnavailable):
            ex.position_risk()             # pencere artık açık
        self.assertEqual(len(self.sess.calls), 0)

    def test_b7_non_auth_error_opens_no_window(self):
        """B7: -2015 DIŞI kesin ret (ör. -4164 filtre) pencere AÇMAZ —
        sonraki imzalı GET normal şekilde ağa çıkar."""
        ex = self.make_client()
        self.sess.queue = [resp_api_error(-4164, "minNotional")]
        with self.assertRaises(BinanceApiError):
            ex.position_risk()
        self.assertEqual(ex._auth_error_until_ms, 0)
        self.sess.queue = [resp_ok_list()]
        self.sess.calls.clear()
        rows = ex.position_risk()
        self.assertEqual(rows, [])
        self.assertEqual(len(self.sess.calls), 1)


# ===========================================================================
# C) risk_tick / startup_reconcile -2015 SENARYOLARI (Aşama 2.2 + 3.3)
# ===========================================================================
class TickBase(unittest.TestCase):
    """Ortak kurulum: FakeClock'lı deterministik canary + prime."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.clock = FakeClock(T0)
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self._td.name, ex=self.ex, t0=T0)
        prime(self.lc)
        self.base = len(self.ex.post_calls)

    def tick_61s(self):
        """Saati 61 sn ileri al + açık-pozisyon mark'ını tazele (30 sn
        tazelik eşiği ve 60 sn tarama periyotları aşılır)."""
        self.clock.advance(61_000)
        self.ex.set_mark(SYM, 100.0)
        return self.lc.risk_tick(self.lc._now())


class TestRiskTick2015(TickBase):

    def test_c1_signed_2015_tick_survives_and_blocks_entry(self):
        """C1: imzalı okumalarda -2015 → tick PATLAMAZ; aşama etiketli
        olaylar; drift latch → giriş fail-closed; koruma kilidi AYRI
        (operatör kurtarması GEREKMEZ — kimlik hatası)."""
        open_one(self.lc, SYM, 1)
        base2 = len(self.ex.post_calls)    # open_one'ın kendi POST'u sonrası
        self.ex.api_error = E2015
        cyc = self.tick_61s()              # istisna YOK — patlama kanıtı
        self.assertIsInstance(cyc, dict)
        self.assertTrue(cyc.get("drift_unverifiable"))
        # teşhis: aşama + kod olayda görünür
        drift_txt = event_text(self.lc, "DRIFT_API_ERROR")
        self.assertIn("code=-2015", drift_txt)
        self.assertIn("stage=risk_tick.drift_check", drift_txt)
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "1",
            "koruma doğrulaması da fail-closed latch almalı")
        # latch + giriş blokajı (NİHAİ kapı dahil — fiziksel POST kanıtı)
        self.assertEqual(self.lc._get_state("drift_unverifiable"), "1")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, base2)), 0)
        blockers = " | ".join(self.lc._entry_blockers(
            SYM, 1, T0 + 4 * 3600_000, self.lc._now()))
        self.assertIn("mutabakat", blockers)
        # tick patlamadı: yerel risk değerlendirmesi (enforce) SÜRDÜ
        self.assertEqual(
            self.lc._get_state("enforce_fail_consecutive"), "0")
        self.assertIn(self.lc._get_state("risk_tick_fail_consecutive"),
                      (None, "0"))
        # koruma kilidi (operatör kurtarmalı) ENGELLENMEDİ — drift latch
        # kimlik hatasına özgeldir, -2015 düzelince otomatik çözülür
        self.assertIn(latch_value(self.lc), (None, "0"))

    def test_c2_recovery_after_key_restored(self):
        """C2: anahtar düzelince (api_error temizlenince) drift latch
        BAŞARILI okumayla çözülür ve giriş OTOMATIK açılır — operatör
        kurtarması gerekmez (protection kilidinden FARKLI sözleşme)."""
        open_one(self.lc, SYM, 1)
        base2 = len(self.ex.post_calls)
        self.ex.api_error = E2015
        self.tick_61s()
        self.assertEqual(self.lc._get_state("drift_unverifiable"), "1")
        # --- kimlik düzeltildi ---
        self.ex.api_error = None
        cyc = self.tick_61s()
        self.assertNotIn("drift_unverifiable", cyc)
        self.assertEqual(self.lc._get_state("drift_unverifiable"), "0")
        self.assertFalse(self.lc._drift_unverifiable_memory)
        self.assertEqual(self.lc._get_state("protection_unverifiable"),
                         "0", "koruma doğrulaması da kanıtla çözülmeli")
        # giriş yeniden mümkün (cap 2 → ikinci pozisyon serbest)
        self.assertFalse(try_direct_entry(self.lc),
                         "kimlik düzeldikten sonra giriş açılmalı")
        self.assertEqual(len(entry_posts(self.ex, base2)), 1)

    def test_c3_premium_index_api_error_feed_fail_closed(self):
        """C3: premium_index kesin reddi (public uç — kod ayırt edilmez)
        → MARK_FEED_API_ERROR + feed_down erken dönüş (hesap yok, iptal
        yok); imzalı okumalara ULAŞILMAZ."""
        self.ex.public_api_error = E2015
        cyc = self.tick_61s()
        self.assertIsInstance(cyc, dict)
        self.assertTrue(cyc.get("feed_down"))
        self.assertNotIn("marks_n", cyc, "erken dönüş — mark işlenmemeli")
        feed_txt = event_text(self.lc, "MARK_FEED_API_ERROR")
        self.assertIn("code=-2015", feed_txt)
        self.assertIn("stage=risk_tick.mark", feed_txt)
        self.assertTrue(self.lc._get_state("feed_down_ts"))
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)
        self.assertFalse(events(self.lc, "DRIFT_API_ERROR"),
                         "feed kesintisinde imzalı okumalara ulaşılmamalı")

    def test_c4_feed_reconcile_2015_stays_pending(self):
        """C4: feed geri döndü ama mutabakat okuması -2015 →
        RECONCILE_API_ERROR; reconcile BEKLEMEDE kalır (normalleşme YOK),
        erken dönüş fail-closed."""
        self.ex.public_api_error = E2015
        self.tick_61s()                    # feed down
        self.ex.public_api_error = None    # feed geri döndü...
        self.ex.api_error = E2015          # ...ama kimlik hâlâ bozuk
        cyc = self.tick_61s()
        self.assertTrue(cyc.get("reconcile_pending"))
        rec_txt = event_text(self.lc, "RECONCILE_API_ERROR")
        self.assertIn("code=-2015", rec_txt)
        self.assertIn("stage=risk_tick.feed_reconcile", rec_txt)
        self.assertEqual(
            self.lc._get_state("feed_recovered_pending_reconcile"), "1",
            "mutabakat tamamlanmadan bayrak çözülmemeli")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)

    def test_c5_startup_reconcile_2015_fail_closed(self):
        """C5: açılış mutabakatında -2015 → FAIL_CLOSED (reconciled_ok=0,
        görünür olay, istisna YOK — eski davranış run()'ı öldürürdü)."""
        self.ex.api_error = E2015
        rec = self.lc.startup_reconcile()
        self.assertEqual(rec.get("result"), "FAIL_CLOSED")
        self.assertEqual(self.lc._get_state("reconciled_ok"), "0")
        self.assertTrue(events(self.lc, "RECONCILE_FAILED"))
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 0)

    def test_c6_mutating_2015_entry_rejected_once(self):
        """C6: giriş emri -2015 ile kesin reddedilir → O_REJECTED kalıcı
        ret; körlemesine tekrar POST YOK; pozisyon AÇILMAZ."""
        self.ex.order_api_error = E2015
        rec = open_one(self.lc, SYM, 1)
        self.assertTrue(rec["result"].startswith("REJECTED"),
                        f"giriş kesin ret olmalı: {rec['result']}")
        self.assertIn("-2015", rec["result"])
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1,
                         "tek POST — yeniden deneme YOK")
        self.assertEqual(len(algo_posts(self.ex, self.base)), 0,
                         "emir reddedildiyse koruma denenmemeli")
        self.assertEqual(self.lc.rm.open_positions(), [])
        row = self.lc.rm.db.execute(
            "SELECT status, result FROM live_orders WHERE kind='ENTRY'"
        ).fetchone()
        self.assertEqual(row[0], "REJECTED")
        self.assertIn("-2015", str(row[1]))

    def test_c7_mutating_2015_protection_rejected_fail_closed_exit(self):
        """C7: koruma emri -2015 ile reddedilir → P_FAILED + anında
        fail-closed ÇIKIŞ zinciri (korumasız pozisyon tutulmaz); koruma
        körlemesine tekrar DENENMEZ."""
        self.ex.algo_api_error = E2015
        rec = open_one(self.lc, SYM, 1)    # giriş FILLED, koruma RED
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(len(algo_posts(self.ex, self.base)), 1,
                         "tek koruma POST'u — yeniden deneme YOK")
        self.assertTrue(events(self.lc, "EXIT_INTENT"),
                        "korumasız pozisyon anında çıkışa gitmeli")
        # -2015 kanıtı KALICI olay günlüğündedir (çıkış nedeni olarak);
        # emir satırının result alanı pozisyon kapanışı sonrası temizlik
        # taramasıyla (-2011 not-on-exchange) ezilebilir
        self.assertIn("PROTECTION_-2015",
                      event_text(self.lc, "EXIT_INTENT"),
                      "çıkış nedeni koruma reddi -2015 olmalı")
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1,
                         "tek çıkış POST'u")
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertNotEqual(pos["status"], "OPEN",
                            "pozisyon kapatılmış/kapanıyor olmalı")

    def test_c8_drift_latch_db_write_failure_memory_blocks(self):
        """C8: drift latch DB yazımı SQLite lock ile başarısız olsa bile
        BELLEK yedeği girişi bloke eder (sıralama onarımının drift
        uygulaması — latch yazımı patlamaz, eksiklik görünür olayla
        kayda geçer)."""
        open_one(self.lc, SYM, 1)
        base2 = len(self.ex.post_calls)
        orig_set = self.lc._set_state

        def locked_set(key, value):
            if key == "drift_unverifiable" and str(value) == "1":
                raise sqlite3.OperationalError("database is locked")
            return orig_set(key, value)
        self.lc._set_state = locked_set
        self.ex.api_error = E2015
        cyc = self.tick_61s()              # istisna YOK — latch yazımı patlamaz
        self.assertIsInstance(cyc, dict)
        self.assertTrue(self.lc._drift_unverifiable_memory,
                        "bellek yedeği atılmalı")
        self.assertTrue(events(self.lc, "DRIFT_LATCH_WRITE_ERROR"),
                        "DB yazım hatası görünür olay olmalı")
        self.assertTrue(try_direct_entry(self.lc),
                        "bellek yedeği girişi bloke etmeli")
        self.assertEqual(len(entry_posts(self.ex, base2)), 0)


if __name__ == "__main__":
    unittest.main()
