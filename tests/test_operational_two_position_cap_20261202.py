"""tests/test_operational_two_position_cap_20261202.py — DÜZELTME
2026-12-02: OPERASYONEL POZİSYON LİMİTİ 2 — 8 zorunlu hedef senaryo.

GÖREV 2026-12-01 atomik pozisyon giriş kilidinin 2026-12-02 düzeltmesi:
operatörün açık ve bağlayıcı talimatı MAKSİMUM 2 EŞZAMANLI AÇIK Futures
pozisyonu (ilk değer 1'di — yanlış politikaydı, 2'ye düzeltildi). Bu
dosya tests/test_operational_single_position_cap_20261201.py'nin YERİNE
geçer (cap=1 beklentileri artık yanlış politika).

Kapsam: OPERATIONAL_MAX_OPEN_POSITIONS=2. Risk katmanı
MAX_OPEN_POSITIONS=2 AYRIDIR ve DEĞİŞMEZ (test 11 ikisini birlikte
kanıtlar). Zorunlu senaryolar (düzeltme görevi):
  1) 0 → 1. giriş KABUL
  2) 1 → 2. giriş KABUL (ilk pozisyon doğrulandıktan sonra)
  3) 2 → 3. giriş RED (dolu slot 2 — çift sayım YOK)
  4) aynı Brain cycle içinde farklı iki sembol → İKİSİ DE KABUL
  5) aynı kararın tekrarı → ikinci POST YOK (idempotency)
  6) eşzamanlı üç worker → EN FAZ 2 rezervasyon + 2 POST
  7) UNKNOWN giriş slotu SERBEST BIRAKMIYOR (fail-closed)
  8) pozisyon kapanışı + reconciliation doğrulaması → slot SERBEST

Ek koruma senaryoları: bekleyen giriş durumları (INTENT/SUBMITTED/NEW/
PARTIALLY_FILLED/FILLED-pos_id'siz) slot tüketir; giriş açılışında
OTOMATİK ENTRY_PAUSE YOK (operatör duraklatması ayrı mekanizma).

Slot kuralları (§3, değişmedi): dolu = OPEN/SAFE_EXIT/bilinmeyen
durumdaki pozisyon; kapanışı TAM kanıtlanmamış (X_CONFIRMED değil VEYA
koruma temizliği bitmemiş) CLOSED; INTENT/SUBMITTED/UNKNOWN/NEW/
PARTIALLY_FILLED giriş emri; FILLED ama pos_id'siz giriş. Çift sayım
YOK (pos_id bağı). UNKNOWN ASLA otomatik serbest kalmaz.

Boyutlandırma notu: MAX_TOTAL_NOTIONAL=100 içinde kalınarak
kullanılıyor — ETH 50 + SOL 49 = 99; kapı yarışı ve kapanış
senaryolarında 25/20'lik semboller.

Ortam: FakeExchange + geçici DB (tamamen sentetik — gerçek Binance/canlı
DB erişimi YOK; görev §1/§9).
"""
import tempfile
import threading
import unittest

from canary_exchange import BinanceApiError
from canary_live import (OPERATIONAL_MAX_OPEN_POSITIONS, O_CANCELED,
                         O_FILLED, O_INTENT, O_PARTIAL, O_SUBMITTED,
                         O_UNKNOWN, P_CANCELED, P_VERIFIED, P_TRIGGERED,
                         X_CONFIRMED, set_entry_pause)
from canary_risk import MAX_OPEN_POSITIONS, OrderRejected
from tests.blok28_1_fake import (FakeClock, FakeExchange, T0, loss_mark,
                                 make_canary, prime)

H = 3600_000                    # saat (ms) — bar_ts ofsetleri için


def _entry_posts(ex):
    """Borsaya gönderilen GIRIŞ POST'ları (reduce-only ÇIKIŞ hariç;
    engellenen deneme POST ÜRETMEZ — UnknownResult'lı deneme POST çağrısı
    ÜRETİR, borsa uygulaması ayrı)."""
    return [c for c in ex.post_calls
            if c["method"] == "new_order" and not c.get("reduce_only")]


def _entry_rows(lc):
    return lc._db_execute(
        "SELECT client_id, pos_id, status FROM live_orders "
        "WHERE kind='ENTRY' ORDER BY created_ts").fetchall()


def _entry_status_count(lc, status):
    return lc._db_execute(
        "SELECT COUNT(*) FROM live_orders WHERE kind='ENTRY' AND status=?",
        (status,)).fetchone()[0]


def _slot(lc):
    return lc._operational_entry_slots()[0]


class OperationalTwoPositionCapTests(unittest.TestCase):
    """Her test bağımsız: temiz DB + FakeExchange + üretim cap=2."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        # operational_max_positions verilMEZ → üretim varsayılanı
        # OPERATIONAL_MAX_OPEN_POSITIONS = 2
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()

    # ---- yardımcılar -------------------------------------------------------

    def _fresh(self, now):
        """Saati ileri al + markları tazele (risk_tick ÇAĞRILMAZ)."""
        self.clock.t = now
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
            self.lc.rm.update_mark(s, 100.0, now)

    def _try(self, symbol, direction=1, bar_ts=None, now=None, **kw):
        now = now if now is not None else self.clock()
        return self.lc.try_entry(
            symbol, direction, 100.0,
            bar_ts if bar_ts is not None else T0 + 4 * H, now, **kw)[0]

    def _open_verified(self, symbol, notional, bar_ts):
        """Aç + koruma doğrula (risk_tick) — FILLED + PROTECTED döndür."""
        rec = self._try(symbol, 1, bar_ts=bar_ts, notional=notional)
        self.assertEqual(rec["result"], "FILLED")
        self._fresh(self.clock() + 60_000)          # 30s koruma kadansını aş
        self.lc.risk_tick()
        self.assertEqual(self.lc._live_pos_row(rec["pos_id"])
                         ["protection_status"], P_VERIFIED)
        return rec

    def _assert_cap_block(self, rec, occ):
        """§5: ret açık gerekçeli — BLOCKED + OPERATIONAL_POSITION_CAP."""
        self.assertEqual(rec["result"], "BLOCKED")
        joined = " ".join(rec["blockers"])
        self.assertIn("OPERATIONAL_POSITION_CAP", joined)
        self.assertIn(f"dolu slot {occ}", joined)

    # ---- (1) 0 → 1. giriş KABUL --------------------------------------------

    def test_01_empty_slots_first_entry_accepted(self):
        self.assertEqual(_slot(self.lc), 0)
        rec = self._try("ETHUSDT", 1, notional=50)
        self.assertEqual(rec["result"], "FILLED")
        # POST: tam 1 giriş POST'u; rezervasyon zinciri FILLED'a evrildi
        self.assertEqual(len(_entry_posts(self.ex)), 1)
        rows = _entry_rows(self.lc)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2], O_FILLED)
        self.assertIsNotNone(rows[0][1])            # pos_id bağı kuruldu
        self.assertEqual(_slot(self.lc), 1)
        self.assertEqual(len(self.lc.rm.open_positions()), 1)
        self.assertNotEqual(self.ex.positions["ETHUSDT"]["positionAmt"], 0.0)
        self.assertEqual(self.ex.positions["SOLUSDT"]["positionAmt"], 0.0)

    # ---- (2) 1 → 2. giriş KABUL ----------------------------------------------

    def test_02_second_entry_accepted(self):
        rec1 = self._open_verified("ETHUSDT", 50, T0 + 4 * H)
        self.assertEqual(_slot(self.lc), 1)
        # 2. giriş: farklı sembol, cap DOLU DEĞİL (1 < 2) → KABUL
        rec2 = self._try("SOLUSDT", 1, bar_ts=T0 + 5 * H, notional=49)
        self.assertEqual(rec2["result"], "FILLED")
        self.assertEqual(rec2["entry_client_id"], "C281E2")
        # 2 POST, 2 rezervasyon zinciri, 2 defter pozisyonu, slot 2
        self.assertEqual(len(_entry_posts(self.ex)), 2)
        self.assertEqual(len(_entry_rows(self.lc)), 2)
        self.assertEqual(len(self.lc.rm.open_positions()), 2)
        self.assertEqual(_slot(self.lc), 2)
        self.assertNotEqual(self.ex.positions["ETHUSDT"]["positionAmt"], 0.0)
        self.assertNotEqual(self.ex.positions["SOLUSDT"]["positionAmt"], 0.0)
        # toplam notional 50 + 49 = 99 ≤ 100 (risk katmanı da kabul etti)
        self.assertLessEqual(self.lc.rm.total_notional(self.clock()),
                             100.0 + 1e-9)

    # ---- (3) 2 → 3. giriş RED (çift sayım YOK) --------------------------------

    def test_03_third_entry_rejected_slot_exactly_two(self):
        self._open_verified("ETHUSDT", 50, T0 + 4 * H)
        rec2 = self._try("SOLUSDT", 1, bar_ts=T0 + 5 * H, notional=49)
        self.assertEqual(rec2["result"], "FILLED")
        # 2. pozisyonun koruması da doğrulansın (ret YALNIZ cap'ten olsun)
        self._fresh(self.clock() + 60_000)
        self.lc.risk_tick()
        self.assertEqual(self.lc._live_pos_row(rec2["pos_id"])
                         ["protection_status"], P_VERIFIED)
        # ÇİFT SAYIM YOK (madde 9): 2 pozisyon + 2 FILLED+pos_id'li emir →
        # slot TAM 2 (4 DEĞİL)
        self.assertEqual(_slot(self.lc), 2)
        out = self._try("LINKUSDT", 1, bar_ts=T0 + 6 * H, notional=25)
        self._assert_cap_block(out, 2)
        self.assertEqual(out["blockers"], [out["blockers"][0]])  # yalnız cap
        # yeni POST yok, yeni INTENT yok, defter/borsa değişmedi
        self.assertEqual(len(_entry_posts(self.ex)), 2)
        self.assertEqual(len(_entry_rows(self.lc)), 2)
        self.assertEqual(len(self.lc.rm.open_positions()), 2)
        self.assertEqual(self.ex.positions["LINKUSDT"]["positionAmt"], 0.0)

    # ---- (4) aynı Brain cycle: farklı iki sembol → İKİSİ DE KABUL -------------

    def test_04_same_brain_cycle_two_symbols_both_accepted(self):
        # aynı cycle (aynı bar_ts) iki GEÇERLİ aday: cap 2 olduğundan
        # ikinciyi bloklamaz — sıralı işlenir (tek giriş zinciri), ikisi
        # de pozisyon açar
        cyc = T0 + 4 * H
        d1 = "BR1796040000000-1000ETHUSDT"
        d2 = "BR1796040000000-2000SOLUSDT"
        r1 = self._try("ETHUSDT", 1, bar_ts=cyc, notional=50, decision_id=d1)
        self.assertEqual(r1["result"], "FILLED")
        # ilk pozisyon fill+koruma doğrulaması (önceden var olan güvenlik
        # kapısı — cap'ten BAĞIMSIZ; madde 11 kapsamı dışında değil,
        # first_position_verified ile açılır)
        self._fresh(self.clock() + 60_000)
        self.lc.risk_tick()
        r2 = self._try("SOLUSDT", 1, bar_ts=cyc, notional=49, decision_id=d2)
        self.assertEqual(r2["result"], "FILLED")
        # her iki karar da tüketildi; iki pozisyon, iki POST, slot 2
        self.assertTrue(self.lc._brain_sig_consumed(d1))
        self.assertTrue(self.lc._brain_sig_consumed(d2))
        self.assertEqual(len(_entry_posts(self.ex)), 2)
        self.assertEqual(len(self.lc.rm.open_positions()), 2)
        self.assertEqual(_slot(self.lc), 2)

    # ---- (5) aynı kararın tekrarı → ikinci POST YOK ----------------------------

    def test_05_same_decision_replay_no_second_post(self):
        d = "BR1796040000000-1000ETHUSDT"
        r1 = self._try("ETHUSDT", 1, bar_ts=T0 + 4 * H, notional=50,
                       decision_id=d)
        self.assertEqual(r1["result"], "FILLED")
        # aynı karar tekrar oynatılırsa → idempotency: DUPLICATE_BRAIN_DECISION
        r2 = self._try("ETHUSDT", 1, bar_ts=T0 + 4 * H, notional=50,
                       decision_id=d)
        self.assertEqual(r2["result"], "DUPLICATE_BRAIN_DECISION")
        # kanıt: TEK POST, TEK rezervasyon zinciri, TEK pozisyon
        self.assertEqual(len(_entry_posts(self.ex)), 1)
        self.assertEqual(len(_entry_rows(self.lc)), 1)
        self.assertEqual(len(self.lc.rm.open_positions()), 1)

    # ---- (6) eşzamanlı üç worker → EN FAZ 2 rezervasyon + 2 POST ----------------

    def test_06_three_concurrent_workers_max_two_reservations(self):
        # yarış anlamlı olsun: 1 doğrulanmış pozisyon önceden açık (boş
        # DB'den yarışan ilk girişler first-position kapısıyla, cap'le
        # değil bloklanırdı)
        self._open_verified("ETHUSDT", 50, T0 + 4 * H)
        self.assertEqual(_slot(self.lc), 1)
        barrier = threading.Barrier(3)
        results = {}

        def worker(symbol, bar_ts, key):
            barrier.wait()
            results[key] = self._try(symbol, 1, bar_ts=bar_ts,
                                     notional=25 if symbol != "BNBUSDT"
                                     else 20)

        specs = [("SOLUSDT", T0 + 5 * H, "sol"),
                 ("LINKUSDT", T0 + 6 * H, "link"),
                 ("BNBUSDT", T0 + 7 * H, "bnb")]
        threads = [threading.Thread(target=worker, args=s) for s in specs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        for t in threads:
            self.assertFalse(t.is_alive())
        # SON slotu yalnız BİR worker alır: 1 FILLED + 2 BLOCKED (cap)
        filled = [r for r in results.values() if r["result"] == "FILLED"]
        self.assertEqual(len(filled), 1)
        losers = [r for r in results.values() if r["result"] != "FILLED"]
        self.assertEqual(len(losers), 2)
        for r in losers:
            self.assertEqual(r["result"], "BLOCKED")
            self._assert_cap_block(r, 2)
        # EN FAZ 2 rezervasyon (INTENT zinciri) + 2 giriş POST'u: tohum
        # ETH + yarış kazananı; kaybedenler INTENT/POST ÜRETMEDİ
        self.assertEqual(len(_entry_posts(self.ex)), 2)
        self.assertEqual(len(_entry_rows(self.lc)), 2)
        self.assertEqual(len(self.lc.rm.open_positions()), 2)
        self.assertEqual(_slot(self.lc), 2)
        nonzero = [s for s in ("ETHUSDT", "SOLUSDT", "LINKUSDT", "BNBUSDT")
                   if self.ex.positions[s]["positionAmt"] != 0.0]
        self.assertEqual(len(nonzero), 2)
        self.assertIn("ETHUSDT", nonzero)

    # ---- (7) UNKNOWN giriş slotu serbest bırakmıyor ----------------------------

    def test_07_unknown_entry_keeps_slot_fail_closed(self):
        rec1 = self._open_verified("ETHUSDT", 50, T0 + 4 * H)
        self.assertEqual(_slot(self.lc), 1)
        # 2. giriş: POST UYGULANMADI (hiç var olmadı) + UnknownResult →
        # defter UNKNOWN (cid C281E2 — mevcut tek ENTRY satırından sıra)
        self.ex.no_apply_timeouts.add("C281E2")
        r2 = self._try("SOLUSDT", 1, bar_ts=T0 + 5 * H, notional=49)
        self.assertTrue(r2["result"].startswith("ENTRY_UNKNOWN"))
        self.assertEqual(_entry_status_count(self.lc, O_UNKNOWN), 1)
        self.assertEqual(self.ex.positions["SOLUSDT"]["positionAmt"], 0.0)
        # UNKNOWN slotu TÜKETTİ: dolu slot 2 (1 pozisyon + 1 UNKNOWN emir)
        self.assertEqual(_slot(self.lc), 2)
        # 3. giriş RED (tek giriş zinciri + cap ikisi de görünüyor —
        # kanıt: cap etiketi dolu slot 2 ile ret listesinde)
        out = self._try("LINKUSDT", 1, bar_ts=T0 + 6 * H, notional=25)
        self._assert_cap_block(out, 2)
        # yeni POST yok (SOL denemesi 1 POST ÇAĞRISI üretti, uygulanmadı)
        self.assertEqual(len(_entry_posts(self.ex)), 2)
        self.assertEqual(len(self.lc.rm.open_positions()), 1)
        self.assertEqual(self.ex.positions["LINKUSDT"]["positionAmt"], 0.0)
        # iptal denemesi -2011 (emir yok) → defter durumu DEĞİŞMEZ:
        # nihai durum KANITLANAMAZ → UNKNOWN kalır, slot DÜŞMEZ
        with self.assertRaises(BinanceApiError):
            self.ex.cancel_order("SOLUSDT", client_order_id="C281E2")
        self.assertEqual(_entry_status_count(self.lc, O_UNKNOWN), 1)
        self.assertEqual(_slot(self.lc), 2)
        # restart güvenliği: yeni süreç (mutabakat/risk tick ÇALIŞTIRILMADI
        # — çözümleme slotu meşru boşaltırdı) salt-DB okumada AYNI slotu
        # görür: rezervasyon bellekte değil DB'de
        lc2 = make_canary(self.tmp.name, self.ex)
        self.assertEqual(_slot(lc2), 2)

    # ---- (8a) bekleyen giriş durumları slot tüketir -----------------------------

    def test_08a_pending_entry_statuses_consume_slots(self):
        for status, partial in (("INTENT", False), ("SUBMITTED", False),
                                ("NEW", False), ("FILLED_UNLINKED", False),
                                ("PARTIAL", True)):
            with self.subTest(status=status):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                clock = FakeClock()
                ex = FakeExchange(clock_ms=clock)
                lc = make_canary(tmp.name, ex)
                prime(lc)
                # 1 doğrulanmış pozisyon (slot 1)
                r1 = lc.try_entry("ETHUSDT", 1, 100.0, T0 + 4 * H,
                                  clock(), notional=50)[0]
                self.assertEqual(r1["result"], "FILLED")
                clock.t += 60_000
                for s in ex.symbols:
                    ex.set_mark(s, 100.0)
                    lc.rm.update_mark(s, 100.0, clock())
                lc.risk_tick()
                self.assertEqual(_slot(lc), 1)
                posts_before = len(_entry_posts(ex))
                if partial:
                    # GERÇEK kısmi doluş: borsada 0.2 SOL, defterde
                    # pos_id'siz PARTIALLY_FILLED emri
                    ex.partial_fill_qty["C281E2"] = 0.2
                    r2 = lc.try_entry("SOLUSDT", 1, 100.0, T0 + 5 * H,
                                      clock(), notional=49)[0]
                    self.assertTrue(r2["result"].startswith(
                        "entry status PARTIALLY_FILLED"))
                    self.assertEqual(_entry_status_count(lc, O_PARTIAL), 1)
                    self.assertAlmostEqual(
                        ex.positions["SOLUSDT"]["positionAmt"], 0.2,
                        places=9)
                    posts_before += 1                  # kısmi deneme POST'u
                elif status == "FILLED_UNLINKED":
                    # borsa DOLDU, defter bağlamadan süreç öldü (ENA vakası)
                    lc._upsert_order("C281E2", "ENTRY", "SOLUSDT", O_FILLED,
                                     exchange_id="555",
                                     result={"status": "FILLED",
                                             "executedQty": "0.49",
                                             "avgPrice": "100.0"})
                    ex.set_position("SOLUSDT", 0.49)
                else:
                    lc._upsert_order("C281E2", "ENTRY", "SOLUSDT", status,
                                     params={"side": "BUY"})
                # emir durumu bekleyen → slot 2 (fail-closed)
                self.assertEqual(_slot(lc), 2)
                out = lc.try_entry("LINKUSDT", 1, 100.0, T0 + 6 * H,
                                   clock(), notional=25)[0]
                self.assertEqual(out["result"], "BLOCKED")
                joined = " ".join(out["blockers"])
                self.assertIn("OPERATIONAL_POSITION_CAP", joined)
                self.assertIn("dolu slot 2", joined)
                # yeni POST yok
                self.assertEqual(len(_entry_posts(ex)), posts_before)
                self.assertEqual(len(lc.rm.open_positions()), 1)
                self.assertEqual(ex.positions["LINKUSDT"]["positionAmt"], 0.0)

    # ---- (8b) kapanış + reconciliation → slot serbest ----------------------------

    def test_08b_verified_close_frees_slot_for_reuse(self):
        rec1 = self._open_verified("ETHUSDT", 50, T0 + 4 * H)
        rec2 = self._open_verified("SOLUSDT", 49, T0 + 5 * H)
        self.assertEqual(_slot(self.lc), 2)
        # 3. giriş RED (taban çizgisi: cap dolu)
        out = self._try("LINKUSDT", 1, bar_ts=T0 + 6 * H, notional=25)
        self._assert_cap_block(out, 2)
        # SOL'u SAFE_EXIT ile kapat: koruma önce dışarıdan iptal edilir
        # (stop-fire senaryosu değil — reduce-only çıkış yolu izole edilir;
        # algoStatus KANONİK durum alanıdır, bkz. test_blok28_1_protection)
        self.ex.algos[f"C281P{rec2['pos_id']}"]["algoStatus"] = "CANCELED"
        self.ex.algos[f"C281P{rec2['pos_id']}"]["status"] = "CANCELED"
        # net zarar -5.01 (0.49 birimle -5.00 tam hesabı kayan noktada
        # 4.9999...99 çıkıp eşiği kaçırabiliyor — eşik ÜSTÜ güvenli değer)
        self.ex.set_mark("SOLUSDT",
                         loss_mark(self.lc, rec2["pos_id"], 5.01))
        self.lc.rm.update_mark("SOLUSDT",
                               self.ex.mark_px["SOLUSDT"], self.clock())
        cyc = self.lc.risk_tick()
        self.assertIn({"pos_id": rec2["pos_id"], "action": "SAFE_EXIT"},
                      cyc["risk_actions"])
        # kapanış zinciri (flat doğrulama + koruma temizliği) tamamlanana
        # dek tick et
        lp = self.lc._live_pos_row(rec2["pos_id"])
        for _ in range(10):
            if (lp["exit_status"] == X_CONFIRMED
                    and lp["protection_status"] in (P_CANCELED,
                                                    P_TRIGGERED)):
                break
            self.clock.advance(15_000)
            for s in self.ex.symbols:
                self.ex.set_mark(s, 100.0)
                self.lc.rm.update_mark(s, 100.0, self.clock())
            self.lc.risk_tick()
            lp = self.lc._live_pos_row(rec2["pos_id"])
        self.assertEqual(lp["exit_status"], X_CONFIRMED)
        self.assertIn(lp["protection_status"], (P_CANCELED, P_TRIGGERED))
        self.assertEqual(self.ex.positions["SOLUSDT"]["positionAmt"], 0.0)
        # reconciliation DOĞRULANDI → slot serbest (ETH kalır: dolu 1)
        self.assertEqual(_slot(self.lc), 1)
        # 3. giriş artık KABUL (toplam 50 + 25 = 75 ≤ 100)
        rec3 = self._try("LINKUSDT", 1, bar_ts=T0 + 8 * H, notional=25)
        self.assertEqual(rec3["result"], "FILLED")
        self.assertEqual(len(_entry_posts(self.ex)), 3)
        self.assertEqual(len(self.lc.rm.open_positions()), 2)
        self.assertEqual(_slot(self.lc), 2)
        # ETH koruması dokunulmadı
        self.assertEqual(self.lc._live_pos_row(rec1["pos_id"])
                         ["protection_status"], P_VERIFIED)

    # ---- (ek) giriş açılışında OTOMATİK ENTRY_PAUSE YOK -------------------------

    def test_09_no_auto_entry_pause_operator_pause_separate(self):
        # 1. ve 2. giriş açılışı OTOMATİK pause tetiklemez (madde 11):
        # iki-pozisyon bloklaması pause ile KARIŞTIRILMAZ
        r1 = self._try("ETHUSDT", 1, notional=50)
        self.assertEqual(r1["result"], "FILLED")
        self.assertFalse(self.lc.entry_paused)
        self._fresh(self.clock() + 60_000)
        self.lc.risk_tick()
        r2 = self._try("SOLUSDT", 1, bar_ts=T0 + 5 * H, notional=49)
        self.assertEqual(r2["result"], "FILLED")
        self.assertFalse(self.lc.entry_paused)
        # otomatik pause OLAYI da yok (yalnız operatör aracı yazar)
        paused_events = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM risk_events WHERE kind LIKE 'ENTRY_PAUSE%'"
        ).fetchone()[0]
        self.assertEqual(paused_events, 0)
        # operatör duraklatması AYRI mekanizma: cap DOLUYKEN de çalışır
        set_entry_pause(self.lc.db_path, True, "test duraklatma", "pytest")
        self.assertTrue(self.lc.entry_paused)
        out = self._try("LINKUSDT", 1, bar_ts=T0 + 6 * H, notional=25)
        self.assertEqual(out["result"], "BLOCKED")
        joined = " ".join(out["blockers"])
        self.assertIn("ENTRY_PAUSED", joined)
        self.assertIn("OPERATIONAL_POSITION_CAP", joined)   # ikisi bağımsız
        self.assertEqual(len(_entry_posts(self.ex)), 2)
        # pause kalkınca ret YALNIZ cap'ten (pause ≠ iki-pozisyon bloğu)
        set_entry_pause(self.lc.db_path, False, "test devam", "pytest")
        self.assertFalse(self.lc.entry_paused)
        out2 = self._try("LINKUSDT", 1, bar_ts=T0 + 7 * H, notional=25)
        self._assert_cap_block(out2, 2)
        self.assertNotIn("ENTRY_PAUSED", " ".join(out2["blockers"]))

    # ---- (ek) sabitler + risk katmanı DEĞİŞMEDİ ----------------------------------

    def test_10_constants_and_rm_hard_limit_unchanged(self):
        # düzeltme (2026-12-02): operasyonel sınır 2; risk sabiti de 2 ve
        # AYRI katmanda (madde 1-2)
        self.assertEqual(MAX_OPEN_POSITIONS, 2)
        self.assertEqual(OPERATIONAL_MAX_OPEN_POSITIONS, 2)
        self.assertEqual(self.lc.operational_max_positions, 2)
        # rm katmanı 2 pozisyona İZİN VERİR (hard limit değişmedi)
        self.lc.rm.submit_order("ETHUSDT", 1, 50.0, 100.0, self.clock())
        self.lc.rm.submit_order("SOLUSDT", 1, 50.0, 100.0, self.clock())
        self.assertEqual(len(self.lc.rm.open_positions()), 2)
        # rm hard limiti: üçüncü pozisyon RED (2 üst sınırı)
        with self.assertRaises(OrderRejected) as cm:
            self.lc.rm.submit_order("LINKUSDT", 1, 10.0, 100.0,
                                    self.clock())
        self.assertIn("pozisyon sınırı", str(cm.exception))
        self.assertEqual(len(self.lc.rm.open_positions()), 2)


if __name__ == "__main__":
    unittest.main()
