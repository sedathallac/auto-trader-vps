"""GÖREV F-c (2026-12-10) — GLOBAL PROTECTION LATCH KURALI TESTLERİ.

Düzeltilen kusur: protection_unverifiable latch'i, TEK bir pozisyonun
BAŞARILI open_algo_orders sorgusuyla anında 0 yapılıyordu. İki açık
pozisyonlu makinede: (1) pozisyon A'nın sorgusu hata verir (latch 1),
(2) pozisyon B'nin sorgusu başarılı olur (latch 0) → A doğrulanmamış
olmasına rağmen ENTRY kilidi AÇILIYORDU — sıralamaya bağlı güvenlik
deliği. Ayrıca sorgu başarılı ama beklenen koruma emri listede YOK
iken de latch temizleniyordu (koruma kaybolmuşken giriş açılıyordu).

Yeni sözleşme (F-c):
  - Latch yalnız AYNI doğrulama turunda TÜM açık pozisyonların beklenen
    aktif Binance koruma emirleri doğrulandığında temizlenir.
  - Herhangi bir pozisyon başarısız/eksik/UNKNOWN/PENDING → latch 1
    (fail-closed; pozisyon sıralamasından BAĞIMSIZ).
  - rm.enforce başarısı Binance koruma doğrulamasının yerine GEÇMEZ.
  - ENTRY nihai kapısı, latch 1 iken fiziksel ENTRY POST'u engeller.

Zorunlu senaryolar (görev talimatı):
  1) ilk pozisyon sorgusu hata + ikinci başarılı → latch 1
  2) ilk başarılı + ikinci hata → latch 1
  3) sorgu başarılı ama beklenen koruma listede yok → latch 1
  4) tüm açık pozisyonlar doğrulanınca → latch 0
  5) her iki pozisyon sıralaması (ETH→SOL ve SOL→ETH açılışları)
  6) giriş denemesinde FakeExchange fiziksel POST sayısı SIFIR
  7) giriş kapasitesinin müsait olduğu kanıtlanır (blok yalnız latch)

Ortam: FakeExchange + geçici DB (tamamen sentetik — ağ YOK, canlı DB
YOK, gerçek emir YOK). Fiziksel POST kanıtı ex.post_calls üzerindedir
(iç dönüş değeri KANIT SAYILMAZ).
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (FakeClock, FakeExchange, T0,  # noqa: E402
                                 make_canary, prime, stop_trigger)
from tests.blok28_1_stopfire import (arm_triggered_stop,  # noqa: E402
                                     enrich_user_trades)
from canary_exchange import ExchangeUnavailable  # noqa: E402
from canary_live import EntryNotAuthorized, P_VERIFIED  # noqa: E402

H = 3600_000                    # saat (ms) — bar_ts ofsetleri için
LATCH = "protection_unverifiable"


def _entry_posts(ex, baseline=0):
    """Borsaya gönderilen GIRIŞ POST'ları (reduce-only ÇIKIŞ ve algo
    koruma hariç) — baseline sonrası."""
    return [c for c in ex.post_calls[baseline:]
            if c["method"] == "new_order" and not c.get("reduce_only")]


def _algo_posts(ex, baseline=0):
    return [c for c in ex.post_calls[baseline:]
            if c["method"] == "new_algo_order"]


class GlobalProtectionLatchTests(unittest.TestCase):
    """Her senaryo bağımsız: temiz DB + FakeExchange + üretim cap=2."""

    def setUp(self):
        self._tmps = []
        tmp, self.clock, self.ex, self.lc = self._new_instance()
        self._tmps.append(tmp)          # setUp örneği tearDown'da temizlenir

    def tearDown(self):
        for t in self._tmps:
            t.cleanup()

    # ---- yardımcılar -------------------------------------------------------

    def _new_instance(self):
        """Taze fixture (subTest kombinasyonları için — durum birikmez)."""
        tmp = tempfile.TemporaryDirectory()
        self._tmps.append(tmp)
        clock = FakeClock()
        ex = FakeExchange(clock_ms=clock)
        lc = make_canary(tmp.name, ex)
        prime(lc)
        return tmp, clock, ex, lc

    def _fresh_tick(self, clock, ex, lc):
        """Saati 61 sn ileri al + markları tazele + risk_tick (30 sn
        koruma kadansını aşar; latch kararı bu tick'te verilir)."""
        clock.advance(61_000)
        for s in ex.symbols:
            ex.set_mark(s, 100.0)
            lc.rm.update_mark(s, 100.0, clock())
        return lc.risk_tick(clock())

    def _open_verified(self, lc, clock, symbol, notional, bar_ts):
        """Aç + korumayı risk_tick ile doğrula — FILLED + PROTECTED."""
        rec = lc.try_entry(symbol, 1, 100.0, bar_ts, clock(),
                           notional=notional)[0]
        self.assertEqual(rec["result"], "FILLED")
        return rec

    def _open_two_verified(self, lc, clock, ex, order):
        """İki doğrulanmış pozisyon (notional 50+49 ≤ 100; cap 2 dolu).
        Başlangıç sözleşmesi: TÜMÜ doğrulanmış → latch 0."""
        rec1 = self._open_verified(lc, clock, order[0], 50, T0 + 4 * H)
        rec2 = self._open_verified(lc, clock, order[1], 49, T0 + 5 * H)
        self._fresh_tick(clock, ex, lc)
        for rec in (rec1, rec2):
            self.assertEqual(lc._live_pos_row(rec["pos_id"])
                             ["protection_status"], P_VERIFIED)
        self.assertEqual(lc._get_state(LATCH), "0",
                         "tüm pozisyonlar doğrulanmış → latch temiz olmalı")
        return rec1, rec2

    def _break_algo_feed(self, ex, failing_symbol):
        """open_algo_orders'u YALNIZ failing_symbol için hata verir yap
        (diğer sembolün sorgusu BAŞARILI kalır — kısmi hata senaryosu)."""
        orig = ex.open_algo_orders

        def broken(symbol=None):
            if symbol == failing_symbol:
                raise ExchangeUnavailable(
                    "algo feed down (F-c test enjeksiyonu)")
            return orig(symbol)
        ex.open_algo_orders = broken
        return orig

    # ---- (1)(2)(5) kısmi sorgu hatası — her iki sıralamada -------------------

    def test_partial_query_failure_keeps_latch_both_orderings(self):
        """Zorunlu 1+2+5: bir pozisyonun sorgusu hata, diğeri başarılı →
        latch 1 KALIR. Açılış sırası (yineleme sırası) ve hatanın ilk/
        ikinci pozisyonda olması ÇÖZÜMÜ DEĞİŞTİRMEZ — 4 kombinasyon."""
        for order in (("ETHUSDT", "SOLUSDT"), ("SOLUSDT", "ETHUSDT")):
            for fail_idx in (0, 1):
                with self.subTest(order=order, fail_idx=fail_idx):
                    tmp, clock, ex, lc = self._new_instance()
                    rec1, rec2 = self._open_two_verified(lc, clock, ex,
                                                         order)
                    failing, ok = \
                        (rec1, rec2) if fail_idx == 0 else (rec2, rec1)
                    self._break_algo_feed(ex, failing["symbol"])
                    self._fresh_tick(clock, ex, lc)
                    self.assertEqual(
                        lc._get_state(LATCH), "1",
                        f"pos {failing['pos_id']} sorgusu hatalıyken "
                        "latch 1 KALMALI (başarılı tek sorgu temizlemez)")
                    # izolasyon kanıtı: başarılı pozisyon hâlâ PROTECTED
                    self.assertEqual(
                        lc._live_pos_row(ok["pos_id"])
                        ["protection_status"], P_VERIFIED)
                    # hataya rağmen döngü DEVAM etti (görünür olay)
                    ev = lc.rm.db.execute(
                        "SELECT COUNT(*) FROM risk_events WHERE "
                        "kind='PROTECTION_VERIFY_ERROR'").fetchone()[0]
                    self.assertGreaterEqual(ev, 1)

    # ---- (3) sorgu başarılı ama beklenen koruma listede yok ------------------

    def test_query_ok_missing_order_keeps_latch(self):
        """Zorunlu 3: open_algo_orders BAŞARILI döner ama beklenen koruma
        emri listede YOK → latch 1 kalmalı (koruma kaybolmuşken giriş
        açılamaz). Yeniden yerleşim olur; latch ancak SONRAKİ tam turla
        çözülür. Her iki sıralamada."""
        for order in (("ETHUSDT", "SOLUSDT"), ("SOLUSDT", "ETHUSDT")):
            for miss_idx in (0, 1):
                with self.subTest(order=order, miss_idx=miss_idx):
                    tmp, clock, ex, lc = self._new_instance()
                    rec1, rec2 = self._open_two_verified(lc, clock, ex,
                                                         order)
                    missing = rec1 if miss_idx == 0 else rec2
                    base = len(ex.post_calls)
                    # sorgu HATA VERMEZ — emir yalnız listede yok.
                    # P1 2026-12-17: yerleşim öncesi imzalı GET koruması
                    # kaydın TAMAMINI okur — gerçek Binance Query Algo
                    # Order yanıtı algoStatus/status'ü her zaman TUTARLI
                    # taşır; yalnız-status mutasyonu gerçekte olmayan
                    # çelişkili kayıt üretiyordu (algoStatus=NEW kalıyordu
                    # → mükerrer-stop koruması yerleşimi atlıyordu).
                    # AŞAMA 10 fixture onarımıyla aynı desen.
                    ex.algos[f"C281P{missing['pos_id']}"]["status"] = \
                        "CANCELED"
                    ex.algos[f"C281P{missing['pos_id']}"]["algoStatus"] = \
                        "CANCELED"
                    self._fresh_tick(clock, ex, lc)
                    self.assertEqual(
                        lc._get_state(LATCH), "1",
                        "sorgu başarılı + beklenen koruma listede yok → "
                        "latch 1 KALMALI (fail-closed)")
                    # sorgunun gerçekten ÇALIŞTIĞI kanıtı: yeniden yerleşim
                    # POST'u üretildi (hata yolu DEĞİL — ayrım önemli)
                    self.assertGreaterEqual(len(_algo_posts(ex, base)), 1)
                    # yeniden yerleşim sonrası tur: TÜMÜ doğrulanınca çözülür
                    self._fresh_tick(clock, ex, lc)
                    self.assertEqual(
                        lc._live_pos_row(missing["pos_id"])
                        ["protection_status"], P_VERIFIED)
                    self.assertEqual(lc._get_state(LATCH), "0")

    # ---- (4) tüm pozisyonlar doğrulanınca latch çözülür ----------------------

    def test_all_verified_clears_and_recovery_roundtrip(self):
        """Zorunlu 4: iki pozisyonun KORUMASI da doğrulanınca latch 0
        olabilir. Kırılma → 1; düzelme → tam tur → yeniden 0 (takılı
        kilit DEĞİL). Tek pozisyonla kapanış sonrası da kalıcı kilit
        YOK (boş evren = doğrulanmış)."""
        tmp, clock, ex, lc = self._new_instance()
        rec1, rec2 = self._open_two_verified(lc, clock, ex,
                                             ("ETHUSDT", "SOLUSDT"))
        # kısmi hata → 1
        orig = self._break_algo_feed(ex, "ETHUSDT")
        self._fresh_tick(clock, ex, lc)
        self.assertEqual(lc._get_state(LATCH), "1")
        # düzelme + tam tur → 0
        ex.open_algo_orders = orig
        self._fresh_tick(clock, ex, lc)
        self.assertEqual(lc._get_state(LATCH), "0")
        for rec in (rec1, rec2):
            self.assertEqual(lc._live_pos_row(rec["pos_id"])
                             ["protection_status"], P_VERIFIED)

    # ---- (6)(7) giriş bloğu: fiziksel POST SIFIR + kapasite müsait ----------

    def test_entry_blocked_zero_physical_posts_capacity_free(self):
        """Zorunlu 6+7: bir pozisyonun koruması doğrulanmamışken ENTRY
        denemesi → FakeExchange fiziksel POST sayısı SIFIR; giriş
        KAPASİTESİ müsaittir (slot boş + notional yerinde — blok YALNIZ
        latch). rm.enforce sağlığı BOZUK DEĞİLDİR (koruma kilidi
        gerektirmez) — yine de giriş bloke kalır: enforce başarısı
        Binance doğrulamasının yerine GEÇMEZ."""
        self._open_verified(self.lc, self.clock, "ETHUSDT", 50, T0 + 4 * H)
        rec2 = self._open_verified(self.lc, self.clock, "SOLUSDT", 49,
                                   T0 + 5 * H)
        self._fresh_tick(self.clock, self.ex, self.lc)
        self.assertEqual(self.lc._get_state(LATCH), "0")
        # kısmi hata: ETH (ilk sırada) sorgusu hata, SOL başarılı
        orig = self._break_algo_feed(self.ex, "ETHUSDT")
        self._fresh_tick(self.clock, self.ex, self.lc)
        self.assertEqual(self.lc._get_state(LATCH), "1")
        # requirement 4 kanıtı: rm.enforce/koruma-kilit sağlığı İYİ
        # (operatör kurtarması GEREKMEZ) ama latch AYRI ve bloke
        self.assertIn(self.lc._get_state("protection_entry_lock"),
                      (None, "0"))
        self.assertIn(self.lc._get_state("enforce_fail_consecutive"),
                      (None, "0"))
        # doğrulanmış SOL'u borsa stop'uyla kapat → slot SERBEST bırak
        trig = stop_trigger(self.ex, rec2["pos_id"])
        self.clock.advance(61_000)             # 30 sn kadansını aş
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
            self.lc.rm.update_mark(s, 100.0, self.clock())
        self.ex.set_mark("SOLUSDT", trig - 0.05)
        self.lc.rm.update_mark("SOLUSDT", trig - 0.05, self.clock())
        enrich_user_trades(self.ex)
        arm_triggered_stop(self.ex, f"C281P{rec2['pos_id']}")
        self.lc.risk_tick(self.clock())
        self.assertEqual(self.ex.positions["SOLUSDT"]["positionAmt"], 0.0)
        self.assertEqual(len(self.lc.rm.open_positions()), 1)
        # KAPASİTE MÜSAİT: slot 1/2, notional 50 → LINK 25 sığar (75 ≤ 100)
        self.assertEqual(self.lc._operational_entry_slots()[0], 1)
        # GLOBAL latch: kapanan pozisyon hayatta kalanın durumunu İYİLEŞTİRMEZ
        self.assertEqual(self.lc._get_state(LATCH), "1",
                         "kalan açık pozisyon (ETH) doğrulanmamış → latch 1")
        # --- ENTRY denemesi: fiziksel POST SIFIR ---
        base = len(self.ex.post_calls)
        out = self.lc.try_entry("LINKUSDT", 1, 100.0, T0 + 6 * H,
                                self.clock(), notional=25)[0]
        self.assertEqual(out["result"], "BLOCKED")
        blockers = " | ".join(out["blockers"])
        self.assertIn("koruma emri doğrulanamıyor", blockers)
        self.assertNotIn("OPERATIONAL_POSITION_CAP", blockers,
                         "kapasite müsait — blok cap'ten OLMAMALI")
        self.assertNotIn("notional", blockers.lower(),
                         "notional müsait — blok notional'dan OLMAMALI")
        self.assertEqual(len(_entry_posts(self.ex, base)), 0,
                         "fiziksel ENTRY POST sayısı SIFIR olmalı")
        # NİHAİ kapı da ayrıca kanıt: doğrudan gönderim denemesi ret
        with self.assertRaises(EntryNotAuthorized) as cm:
            self.lc._submit_exchange_order("LINKUSDT", "BUY", "MARKET",
                                           quantity=0.25)
        self.assertIn("koruma emri doğrulanamıyor", str(cm.exception))
        self.assertEqual(len(_entry_posts(self.ex, base)), 0)
        # --- KAPASİTE KANITI: latch çözülünce AYNI giriş gider ---
        self.ex.open_algo_orders = orig
        self._fresh_tick(self.clock, self.ex, self.lc)
        self.assertEqual(self.lc._get_state(LATCH), "0")
        out2 = self.lc.try_entry("LINKUSDT", 1, 100.0, T0 + 7 * H,
                                 self.clock(), notional=25)[0]
        self.assertEqual(out2["result"], "FILLED",
                         "kapasite müsaitti — blok yalnız latch'ti")
        self.assertEqual(len(_entry_posts(self.ex, base)), 1)


if __name__ == "__main__":
    unittest.main()
