"""CANARY MASTER AŞAMA 3 (P1) 2026-11-28 — BEYİN KARAR KİMLİĞİ, T0 VE
DEDUP YAŞAM DÖNGÜSÜ testleri.

Yalnızca BU aşamanın YENİ senaryoları (önceki paketler TEKRAR
ÇALIŞTIRILMAZ — Aşama 10 tam suite istisnası):

S3-1 — karar kimliği CYCLE değil KARAR BARI açılışına bağlı:
  decision_id = BR{decision_bar_open_ts}:{symbol}:{direction}. Beyin
  servisi aynı bar penceresinde restart edip son kapanmış barı YENİDEN
  tararsa (yeni cycle_id) aynı ekonomik karar AYNI kimliği üretir →
  mükerrer emir koruması cycle değişiminde DELİNMEZ. Yeni bar → yeni
  kimlik.

S3-2 — T0 kapısı beyin yolunda karar barının AÇILIŞI üzerinden kurulur
  (eski kod dec.ts = değerlendirme anını geçiriyordu → kapı fiilen bir
  bar gevşekti: T0'dan önce kapanmış barın sinyali geçebiliyordu).

S3-3 — dedup yaşam döngüsü: brainsig:{decision_id} değeri artık durum
  taşır — NEW / RETRYABLE_BLOCK@ts / RESERVED-INTENT / SUBMITTED /
  UNKNOWN / FILLED / PERMANENT_REJECT. Geri alınabilir engeller
  (pause/yön kilidi/T0/HALT/gate meşgul/fiyat geçici yok) kararı
  TÜKETMEZ; tazelik penceresi içinde (throttle: 5 dk) yeniden denene
  bilir. INTENT/POST/kesin ret noktaları kalıcı tüketim yazar.
  Eski biçim değer (yalnız yön) tüketilmiş sayılır (fail-closed).

Düzenek: BrainPrimaryBase harness'i (sentetik BRAIN_DB + FakeExchange +
BRAIN_PRIMARY canary, izole TemporaryDirectory). Gerçek Binance YOK;
emir YOK (FakeExchange); canlı DB YOK. Ağ izolasyonu koşu katmanında:
unshare -Urn (bkz. aşama raporu).
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import FakeClock, T0, prime
from tests.test_brain_primary import (
    BrainPrimaryBase, brain_record, brain_fixture_db, make_brain_db,
    expected_did, SYM, NOW)
from canary_brain_adapter import decision_bar_open_ts_for
from canary_live import (
    BD_RETRYABLE_BLOCK, BD_RESERVED_INTENT, BD_SUBMITTED, BD_UNKNOWN,
    BD_FILLED, BD_PERMANENT_REJECT, BRAIN_DECISION_RETRY_MS)
from canary_brain import MODEL_VERSION

BAR = 4 * 3600 * 1000
BAR_OPEN = decision_bar_open_ts_for(NOW)     # NOW = T0 + 100*BAR


def make_brain_db_cycle8(path, records, *, cycle_ts=NOW):
    """Aynı kayıtlar YENİ döngüde (cycle_id 8) — restart simülasyonu."""
    return brain_fixture_db(path, [{
        "cycle_id": 8, "ts": cycle_ts, "decision": "CANDIDATE",
        "model_version": MODEL_VERSION, "universe_eligible": 519,
        "market_data_covered": 519, "liquid": 152, "history_warm": 152,
        "scored": 152, "records": records}])


# ---------------------------------------------------------------------------
# S3-1 — karar kimliği bar bazlı
# ---------------------------------------------------------------------------

class TestDecisionBarIdentity(unittest.TestCase):

    # 1) aynı bar, YENİ cycle → AYNI kimlik (mükerrer koruma delinmez)
    def test_same_bar_new_cycle_same_identity(self):
        p7 = os.path.join("/tmp", "does-not-exist")     # yalnız yer tutucu
        from tests.test_brain_primary import make_brain_db
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            from canary_brain_adapter import BrainDecisionSource
            make_brain_db(os.path.join(tmp, "c7.db"), [brain_record(SYM, 1)])
            make_brain_db_cycle8(os.path.join(tmp, "c8.db"),
                                 [brain_record(SYM, 1)])
            s7 = BrainDecisionSource(os.path.join(tmp, "c7.db"),
                                     expected_model_version=MODEL_VERSION,
                                     now_ms=lambda: NOW)
            s8 = BrainDecisionSource(os.path.join(tmp, "c8.db"),
                                     expected_model_version=MODEL_VERSION,
                                     now_ms=lambda: NOW)
            d7 = s7.fresh_candidates(NOW)["candidates"][0]
            d8 = s8.fresh_candidates(NOW)["candidates"][0]
            self.assertEqual(d7.decision_id, d8.decision_id)
            self.assertEqual(d7.decision_id, expected_did(SYM, 1))
            # cycle alanı provenance için ayrı korunur
            self.assertEqual(d7.cycle_id, 7)
            self.assertEqual(d8.cycle_id, 8)

    # 2) yeni bar → yeni kimlik (yeni karar)
    def test_new_bar_new_identity(self):
        self.assertNotEqual(
            decision_bar_open_ts_for(NOW), decision_bar_open_ts_for(NOW + BAR))
        self.assertNotEqual(expected_did(SYM, 1),
                            expected_did(SYM, 1, ts=NOW + BAR))

    # 3) bar açılışı türetimi: değerlendirme anı bar kapanış+payı içinde
    #    → türetilen açılış aynı bar penceresine düşer; bozuk ts → 0
    def test_bar_open_derivation_unit(self):
        close = BAR * 120600                       # bar hizalı kapanış
        self.assertEqual(decision_bar_open_ts_for(close + 60_000),
                         close - BAR)               # bir önceki barın açılışı
        self.assertEqual(decision_bar_open_ts_for(close + 3_600_000),
                         close - BAR)               # aynı pencere (gecikme)
        self.assertEqual(decision_bar_open_ts_for(0), 0)
        self.assertEqual(decision_bar_open_ts_for(None), 0)
        self.assertEqual(decision_bar_open_ts_for(-5), 0)

    # 4) BrainDecision ayrı alan taşıyor (decision_bar_open_ts)
    def test_decision_carries_bar_open_field(self):
        import tempfile
        from tests.test_brain_primary import make_brain_db
        from canary_brain_adapter import BrainDecisionSource
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "b.db")
            make_brain_db(p, [brain_record(SYM, 1)])
            d = BrainDecisionSource(p, expected_model_version=MODEL_VERSION,
                                    now_ms=lambda: NOW
                                    ).fresh_candidates(NOW)["candidates"][0]
            self.assertEqual(d.decision_bar_open_ts, BAR_OPEN)
            self.assertEqual(d.ts, NOW)             # değerlendirme anı ayrı


# ---------------------------------------------------------------------------
# S3-2 — T0 kapısı karar barı açılışı üzerinden
# ---------------------------------------------------------------------------

class TestT0GateBarOpen(BrainPrimaryBase):

    # 1) karar barı T0'DA/ÖNCESİNDE KAPANMIŞ → sinyal T0-BLOKLU
    #    (eski kod dec.ts geçiriyordu → bu senaryo geçiyordu — kusur)
    def test_bar_closed_before_t0_blocked(self):
        make_brain_db(self.brain_path, [brain_record(SYM, 1, ts=NOW)])
        lc = self._make(t0=NOW)          # karar barı NOW'da kapandı
        prime(lc)                        # reconciled_ok miras alınmaz (§569)
        out = self._brain_tick(lc)  # AŞAMA 5.5 (R8): saat NOW'a uyum
        attempts = [r for r in out if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["result"], "BLOCKED")
        self.assertIn("T0 öncesi/eski sinyal",
                      " ".join(attempts[0]["blockers"]))
        # kardeş kayıt: BRAIN_DECISION bar açılışını ayrı alanla taşır
        dec = [r for r in out if r.get("kind") == "BRAIN_DECISION"][0]
        self.assertEqual(dec["decision_bar_open_ts"], BAR_OPEN)

    # 2) kontrol — bar T0'dan önce açılıp T0'dan SONRA kapanıyorsa
    #    (BLOK31 sözleşmesi) T0 kapısı GEÇER
    def test_bar_straddling_t0_allowed(self):
        from canary_live import set_direction_enabled
        make_brain_db(self.brain_path, [brain_record(SYM, 1, ts=NOW)])
        lc = self._make(t0=BAR_OPEN + BAR // 2)     # bar ortası
        prime(lc)                        # reconciled_ok miras alınmaz (§569)
        set_direction_enabled(lc.db_path, 1, True, "t", "test")
        out = self._brain_tick(lc)  # AŞAMA 5.5 (R8): saat NOW'a uyum
        attempts = [r for r in out if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertEqual(len(attempts), 1)
        self.assertNotIn("T0 öncesi/eski sinyal",
                         " ".join(attempts[0].get("blockers") or []))
        #FakeExchange anında doldurur → pozisyon açıldı (T0 dışında engel yok)
        self.assertEqual(len(lc.rm.open_positions()), 1)


# ---------------------------------------------------------------------------
# S3-3 — dedup yaşam döngüsü
# ---------------------------------------------------------------------------

class TestDedupLifecycle(BrainPrimaryBase):

    def _single(self, **kw):
        make_brain_db(self.brain_path, [brain_record(SYM, 1, **kw)])
        return expected_did(SYM, 1)

    def _tick(self):
        # AŞAMA 5.5 (R8): beyin kayıtları ts=NOW — _brain_tick saat uyumunu
        # ve taze mark modelini sağlar (gelecek-dated kayıt RED olurdu)
        return self._brain_tick()

    def _refresh_marks(self):
        """Saat ilerletildikten sonra mark tazeliğini koru (üretim
        döngüsünde risk_tick premium_index'i düzenli çeker; saat
        atlaması test artefaktı — set_mark + risk_tick aynı akışı
        taklit eder, test_brain_primary 451-453/536-537 kalıbı)."""
        for s in self.syms:
            self.ex.set_mark(s, self.ex.mark_px.get(s, 100.0))
        self.lc.risk_tick(now_ms=self.clock())

    def _state(self, did):
        return self.lc._get_state(f"brainsig:{did}")

    # 1) geri alınabilir engel (yön kilidi) kararı TÜKETMEZ — throttle
    #    dolduğunda yeniden değerlendirilir
    def test_retryable_block_not_consumed(self):
        did = self._single()
        out1 = self._tick()
        self.assertIn("DIRECTION_DISABLED", " ".join(
            out1[0].get("blockers") or []))
        self.assertTrue(str(self._state(did)).startswith(
            BD_RETRYABLE_BLOCK + "@"))
        # throttle doldu → yeniden değerlendirme (DUPLICATE DEĞİL)
        self.clock.advance(BRAIN_DECISION_RETRY_MS + 1_000)
        self._refresh_marks()
        out2 = self._tick()
        results = [r.get("result") for r in out2]
        self.assertNotIn("DUPLICATE_BRAIN_DECISION", results)
        attempts = [r for r in out2 if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertEqual(len(attempts), 1)          # zincire GİRDİ
        self.assertEqual(attempts[0]["result"], "BLOCKED")

    # 2) throttle aralığı içinde → hafif bekleme, zincire GİRMEZ
    def test_retry_throttle_within_interval(self):
        self._single()
        self._tick()
        self.clock.advance(60_000)                  # < 5 dk
        out2 = self._tick()
        self.assertTrue(all(r.get("result") == "BRAIN_DECISION_RETRY_WAIT"
                            for r in out2))
        self.assertFalse(any(r.get("kind") == "LIVE_ENTRY_ATTEMPT"
                             for r in out2))

    # 3) engel kalkınca karar akar (pause/yön kilidi operatör kararı)
    def test_retryable_block_flows_after_unblock(self):
        from canary_live import set_direction_enabled
        did = self._single()
        self._tick()                                 # yön kilidi → BLOCKED
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        self.clock.advance(BRAIN_DECISION_RETRY_MS + 1_000)
        self._refresh_marks()
        out2 = self._tick()
        self.assertEqual(len(self.lc.rm.open_positions()), 1)
        self.assertEqual(self._state(did), BD_FILLED)  # anında dolum

    # 4) INTENT ayrıldıktan sonra POST anında durum RESERVED-INTENT,
    #    dolumla FILLED (terminal)
    def test_reserved_intent_then_filled(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        did = self._single()
        seen = {}
        orig = self.ex.new_order

        def wrapped(*a, **kw):
            seen["at_post"] = self._state(did)
            return orig(*a, **kw)
        self.ex.new_order = wrapped
        self._tick()
        self.assertEqual(seen["at_post"], BD_RESERVED_INTENT)
        self.assertEqual(self._state(did), BD_FILLED)

    # 5) tüketilmiş karar (FILLED) ikinci kez emir ÜRETEMEZ
    def test_filled_decision_duplicate_no_second_order(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        did = self._single()
        self._tick()
        posts_after_first = len(self.ex.post_calls)
        self.clock.advance(60_000)
        out2 = self._tick()
        self.assertTrue(any(r.get("result") == "DUPLICATE_BRAIN_DECISION"
                            for r in out2))
        self.assertEqual(len(self.ex.post_calls), posts_after_first)
        self.assertEqual(len(self.lc.rm.open_positions()), 1)

    # 6) belirsiz POST (UnknownResult) → UNKNOWN; yeniden POST YOK;
    #    ikinci tick DUPLICATE
    def test_unknown_post_consumed_no_repost(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        did = self._single()
        self.ex.no_apply_timeouts.add("C281E1")
        out1 = self._tick()
        self.assertIn("ENTRY_UNKNOWN",
                      [r.get("result") for r in out1
                       if r.get("kind") == "LIVE_ENTRY_ATTEMPT"][0])
        self.assertEqual(self._state(did), BD_UNKNOWN)
        posts_after_first = len(self.ex.post_calls)
        self.clock.advance(BRAIN_DECISION_RETRY_MS + 1_000)
        out2 = self._tick()
        self.assertTrue(any(r.get("result") == "DUPLICATE_BRAIN_DECISION"
                            for r in out2))
        self.assertEqual(len(self.ex.post_calls), posts_after_first)

    # 7) kalıcı ret — fiyat sapması (eski sinyal oynatılmaz)
    def test_stale_price_permanent_reject(self):
        did = self._single()
        self.ex.set_mark(SYM, 110.0)
        self.ex.mark_px[SYM] = 110.0
        out1 = self._tick()
        self.assertIn("BRAIN_SIGNAL_STALE",
                      [r.get("result") for r in out1])
        self.assertEqual(self._state(did), BD_PERMANENT_REJECT)
        self.clock.advance(BRAIN_DECISION_RETRY_MS + 1_000)
        out2 = self._tick()
        self.assertTrue(any(r.get("result") == "DUPLICATE_BRAIN_DECISION"
                            for r in out2))

    # 8) kalıcı ret — beyin kaydının ret nedenleri (kayıt sabiti; yeni
    #    davranış: her tick yeniden değerlendirilmez)
    def test_brain_rejection_reasons_permanent(self):
        did = self._single(reasons=["BR_SPREAD_TOO_WIDE:x"])
        out1 = self._tick()
        self.assertEqual(
            [r.get("result") for r in out1
             if r.get("kind") == "BRAIN_DECISION"][0], "BLOCKED")
        self.assertEqual(self._state(did), BD_PERMANENT_REJECT)
        self.clock.advance(BRAIN_DECISION_RETRY_MS + 1_000)
        out2 = self._tick()
        self.assertTrue(any(r.get("result") == "DUPLICATE_BRAIN_DECISION"
                            for r in out2))

    # 9) ESKİ biçim değer (yalnız yön sayısı) tüketilmiş sayılır —
    #    geriye dönük uyum fail-closed
    def test_legacy_state_value_consumed(self):
        did = self._single()
        self.lc._set_state(f"brainsig:{did}", "1")   # eski biçim
        out = self._tick()
        self.assertTrue(any(r.get("result") == "DUPLICATE_BRAIN_DECISION"
                            for r in out))
        self.assertFalse(any(r.get("kind") == "LIVE_ENTRY_ATTEMPT"
                             for r in out))

    # 10) H1 yolu DEĞİŞMEDİ — anında tüketim (kanonik davranış)
    def test_h1_path_immediate_consume_unchanged(self):
        bar = T0 + 400 * BAR
        r1 = self.lc.try_entry(SYM, 1, 100.0, bar, self.clock())
        self.assertEqual(r1[0]["result"], "BLOCKED")   # yön kilidi
        r2 = self.lc.try_entry(SYM, 1, 100.0, bar, self.clock())
        self.assertEqual(r2[0]["result"], "DUPLICATE_SIGNAL")

    # 11) yapısal yarış: aynı karar için eşzamanlı iki try_entry →
    #     TEK emir POST (entry kilidi altındaki son kontrol)
    def test_concurrent_same_decision_single_order(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        did = self._single()
        bar = BAR_OPEN
        results = []
        barrier = threading.Barrier(2)

        def worker():
            barrier.wait()
            results.append(self.lc.try_entry(
                SYM, 1, 100.0, bar, self.clock(), signal_px=100.0,
                decision_id=did, notional=80.0))
        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        posts = [c for c in self.ex.post_calls if c["method"] == "new_order"]
        self.assertEqual(len(posts), 1)              # TEK POST
        dup = [r[0]["result"] for r in results
               if r[0].get("result") == "DUPLICATE_BRAIN_DECISION"]
        self.assertEqual(len(dup), 1)                # diğeri DUPLICATE
        self.assertEqual(len(self.lc.rm.open_positions()), 1)


class TestBrainSigParsing(BrainPrimaryBase):
    """`_brain_sig` değer çözümleme birim testleri (direkt çağrı)."""

    def test_brain_sig_value_parsing(self):
        did = "TESTDID"
        key = f"brainsig:{did}"
        # NEW
        self.assertEqual(self.lc._brain_sig(did), (None, None))
        self.assertFalse(self.lc._brain_sig_consumed(did))
        # RETRYABLE_BLOCK@ts — tüketilmez; throttle zamanla açılır
        self.lc._set_state(key, f"{BD_RETRYABLE_BLOCK}@1000")
        self.assertEqual(self.lc._brain_sig(did),
                         (BD_RETRYABLE_BLOCK, 1000))
        self.assertFalse(self.lc._brain_sig_consumed(did))
        self.assertFalse(self.lc._brain_retry_due(
            did, 1000 + BRAIN_DECISION_RETRY_MS - 1))
        self.assertTrue(self.lc._brain_retry_due(
            did, 1000 + BRAIN_DECISION_RETRY_MS))
        # ts okunamıyorsa due (yalnız throttle gevşer)
        self.lc._set_state(key, BD_RETRYABLE_BLOCK + "@bozuk")
        self.assertTrue(self.lc._brain_retry_due(did, 999))
        # terminal / tanınmayan / eski biçim → tüketilmiş (fail-closed)
        for v in (BD_SUBMITTED, BD_UNKNOWN, BD_FILLED,
                  BD_PERMANENT_REJECT, BD_RESERVED_INTENT,
                  "1", "-1", "garbage"):
            self.lc._set_state(key, v)
            self.assertTrue(self.lc._brain_sig_consumed(did), v)
        # _brain_sig_write: RETRYABLE zaman damgası yazar, terminal düz
        self.lc._brain_sig_write(did, BD_RETRYABLE_BLOCK, now_ms=5000)
        self.assertEqual(self.lc._brain_sig(did),
                         (BD_RETRYABLE_BLOCK, 5000))
        self.lc._brain_sig_write(did, BD_PERMANENT_REJECT)
        self.assertEqual(self.lc._brain_sig(did),
                         (BD_PERMANENT_REJECT, None))


class TestBrainRetryableBlockRace(BrainPrimaryBase):
    """2026-12-11 yarış kapanışı: _brain_retryable_block — kilitsiz
    bölgeden RETRYABLE_BLOCK yazımı, kazananın terminal rezervasyonunu
    EZEMEMELİ (test_concurrent_same_decision_single_order flaky'sinin
    kök nedeni: kaybeden thread bloker listesinde kazananın INTENT
    satırını görüp RETRYABLE yazıyordu)."""

    def test_writes_retryable_when_not_consumed(self):
        """Karar NEW → RETRYABLE_BLOCK@ts yazar, True döner."""
        did = "RACEHELPER:ETHUSDT:1"
        ok = self.lc._brain_retryable_block(did, 12345)
        self.assertTrue(ok)
        self.assertEqual(self.lc._brain_sig(did),
                         (BD_RETRYABLE_BLOCK, 12345))

    def test_does_not_downgrade_terminal_state(self):
        """Karar tüketilmişse (RESERVED_INTENT vb.) yazMAZ, False döner —
        kazananın rezervasyonu korunur (§2: aynı karar ikinci emir
        ÜRETEMEZ)."""
        did = "RACEHELPER:ETHUSDT:1"
        self.lc._brain_sig_write(did, BD_RESERVED_INTENT)
        ok = self.lc._brain_retryable_block(did, 99999)
        self.assertFalse(ok)
        # durum değişmedi — düşürme YOK
        self.assertEqual(self.lc._brain_sig(did),
                         (BD_RESERVED_INTENT, None))

    def test_h1_path_no_decision_id_no_write(self):
        """decision_id yoksa (H1 yolu) dokunmaz, True döner."""
        self.assertTrue(self.lc._brain_retryable_block(None, 1))
        self.assertTrue(self.lc._brain_retryable_block("", 1))

    def test_busy_gate_writes_nothing(self):
        """Entry-gate flock meşgulken (kilidi tutan süreç aynı kararın
        ilerlemesini yazıyor olabilir) durum DEĞİŞMEZ — fail-closed."""
        from canary_live import entry_gate
        did = "RACEHELPER:ETHUSDT:1"
        with entry_gate(self.lc.db_path, timeout_s=5.0):
            ok = self.lc._brain_retryable_block(did, 7777, timeout_s=0.5)
        self.assertTrue(ok)          # çağıran BLOCKED etiketiyle devam eder
        self.assertIsNone(self.lc._brain_sig(did)[0])   # yazılmadı


if __name__ == "__main__":
    unittest.main()
