"""GÖREV 2026-12-02 §2 (P0): beyin aday İŞLENİŞ SIRASI — alfabetik
önceliğin kaldırılmasının kabul kanıtları.

Kök neden (~/canary-brain-root-cause-audit-20261202.md P0-1): adaylar
sorted(key=decision_id) ile ALFABETİK işleniyordu; slot kapısı bağlıyken
sembol ADI yürütme hakkı kazandırıyordu (1000SHIBUSDT/AAVEUSDT).

Yeni sözleşme (_brain_candidate_order_key):
  (1) eksik metrik (expected_net_return_pct / signal_score) → SONA
      düşer + BRAIN_ORDER_DEMOTE kaydı (sessiz terfi YOK);
  (2) expected_net_return_pct azalan; (3) signal_score azalan;
  (4) decision_id artan (deterministik tie-break).

DEĞİŞMEYENLER (kabul koşulları):
  - decision_id = idempotency anahtarı (brainsig:) — sıralama anahtarı
    kimlikle KARIŞTIRILMAZ; tüketim/kalıcılık mekanizması aynı;
  - OPERATIONAL_MAX_OPEN_POSITIONS=2 + entry-gate atomikliği;
  - sıralama bir TAHMİN GÜCÜ iddiası DEĞİLDİR (§3: IC CI'ları sıfırı
    kapsıyor) — yalnızca keyfi alfabetik öncelik kaldırıldı.

AŞAMA 6 GÜNCELLEMESİ (2026-12-10, kalan-işler talimatı §5): karar
döngüsü başına YENİ giriş bütçesi 1'dir (MAX_NEW_ENTRIES_PER_CYCLE) —
EN İYİ aday gönderildiğinde aynı döngünün kalan adayları
CYCLE_ENTRY_BUDGET_SPENT ile sonraki döngüye ertelenir (atılmaz;
brainsig yazılmaz → taze döngüde yeniden değerlendirilir). Eski "aynı
döngüde iki geçerli aday dolar" sözleşmesi bilinçli DEĞİŞTİRİLDİ.

Tüm testler sentetik FakeExchange + geçici dizinlerde (ağ/gerçek emir YOK).
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import FakeClock, FakeExchange, make_canary, prime, T0
from tests.test_brain_primary import (NOW, brain_record, make_brain_db)
import canary_quality as cq
from canary_live import LiveCanary, set_direction_enabled
from canary_brain_adapter import (BrainDecisionSource, SIGNAL_SOURCE_BRAIN,
                                  decision_id_for,
                                  decision_bar_open_ts_for)
from canary_brain import MODEL_VERSION

BAR = 4 * 3600 * 1000
# aday semboller: ALFABETİK sıra kasıtlı olarak KALİTE sırasının TERSİ
AAA = "AAAUSDT"      # alfabetik 1. — EN DÜŞÜK kalite (exp_net 0.010)
MMM = "MMMUSDT"      # alfabetik 2. — EN YÜKSEK kalite (exp_net 0.050)
ZZZ = "ZZZUSDT"      # alfabetik 3. — orta kalite (exp_net 0.030)
SYMS = [AAA, MMM, ZZZ]


class OrderingBase(unittest.TestCase):
    """FakeExchange + sentetik BRAIN_DB + BRAIN_PRIMARY (RISK_ONLY)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.ex.symbols = list(SYMS)
        base = FakeExchange()
        self.ex.filters = dict(base.filters)
        novi = {"tickSize": "0.010", "stepSize": "0.01", "minQty": "0.01",
                "minNotional": "5", "quantityPrecision": 2,
                "pricePrecision": 4}
        for s in SYMS:
            self.ex.filters.setdefault(s, dict(novi))
            self.ex.brackets_raw.append({
                "symbol": s, "brackets": [
                    {"bracket": 1, "initialLeverage": 50,
                     "notionalFloor": 0, "notionalCap": 50_000,
                     "maintMarginRatio": 0.004, "cum": 0.0}]})
            self.ex.margin_modes[s] = "cross"
            self.ex.leverages[s] = 10
            self.ex.mark_px.setdefault(s, 100.0)
            self.ex.mark_ts.setdefault(s, self.clock())
            self.ex.positions.setdefault(
                s, {"positionAmt": 0.0, "entryPrice": 0.0})
        self.brain_path = os.path.join(self.tmp.name, "brain.db")
        self.brain = BrainDecisionSource(
            db_path=self.brain_path, expected_model_version=MODEL_VERSION)
        self.lc = self._make()
        prime(self.lc)
        self.lc._set_state("brain_exit_policy", "RISK_ONLY")
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")

    def _make(self, **kw):
        return make_canary(self.tmp.name, self.ex, entry_policy=(
            cq.ENTRY_POLICY_QUALITY), symbols=SYMS,
            signal_source=SIGNAL_SOURCE_BRAIN, brain_source=self.brain,
            **kw)

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    # ---- yardımcılar -------------------------------------------------------
    def _write_brain(self, records):
        make_brain_db(self.brain_path, records)

    def _tick(self):
        """Beyin tıkı — AŞAMA 5.5 (R8) saat uyumu (test_brain_primary
        `_brain_tick` deseni, commit 28327af; bu dosya o güncellemede
        atlanmıştı — C1 teşhis #1-#4 kök nedeni).

        Beyin kayıtları ts=NOW ile yazılır; karar saati NOW'a dek
        ilerletilir (idempotent — gelecek-dated kayıt BA_CLOCK_FUTURE
        RED, fail-closed; üretim davranışı DEĞİŞMEDİ). FakeExchange
        piyasa damgaları atlamayla birlikte tazelenir (mark >30s
        blocker tetiklenmesin) ve risk döngüsü premium_index'ten
        doldurulur."""
        if self.clock() < NOW:
            self.clock.advance(NOW - self.clock())
        for s in list(self.ex.mark_ts):
            self.ex.mark_ts[s] = self.clock()
        self.ex.book_ticker_time = {}
        for r in self.ex.premium_index():
            self.lc.rm.update_mark(r["symbol"], float(r["markPrice"]),
                                   int(r["time"]))
        return self.lc.strategy_tick(now_ms=self.clock())

    def _orders_log(self):
        p = os.path.join(self.tmp.name, "live_orders.jsonl")
        if not os.path.exists(p):
            return []
        return [json.loads(x) for x in open(p) if x.strip()]

    def _open_syms(self):
        return sorted(p["symbol"] for p in self.lc.rm.open_positions())

    def _entry_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_order" and not c.get("reduce_only")]

    def _tick_log(self):
        ticks = [r for r in self._orders_log() if r.get("kind") == "BRAIN_TICK"]
        return ticks[-1] if ticks else None


class TestCandidateOrdering(OrderingBase):

    def _records_three(self):
        # notional'lar üretim cap'lerinin altında: 50+49=99 ≤ 100 (toplam
        # notional risk kapısı 3. adayı zaten notional'dan DEĞİL yalnız
        # pozisyon cap'inden ret etsin)
        return [
            brain_record(AAA, 1, notional=25.0,
                         expected_net_return_pct=0.010,
                         signal_score=70.0),
            brain_record(MMM, 1, notional=50.0,
                         expected_net_return_pct=0.050,
                         signal_score=75.0),
            brain_record(ZZZ, 1, notional=49.0,
                         expected_net_return_pct=0.030,
                         signal_score=72.0),
        ]

    def test_01_alphabetical_priority_ends(self):
        """Kabul 1: alfabetik sıra yürütme hakkı KAZANDIRMAZ. 3 geçerli
        aday: işleniş sırası [MMM, ZZZ, AAA] — kalite sırası. AŞAMA 6:
        döngü başına 1 yeni giriş — EN İYİ aday (MMM) dolar; kalanlar
        CYCLE_ENTRY_BUDGET_SPENT (sonraki döngüye ertelenir, ATILMAZ)."""
        self._write_brain(self._records_three())
        self._tick()
        tl = self._tick_log()
        self.assertEqual([e["symbol"] for e in tl["evaluated"]],
                         [MMM, ZZZ, AAA])          # kalite sırası
        self.assertEqual(self._open_syms(), [MMM])
        zzz = [e for e in tl["evaluated"] if e["symbol"] == ZZZ][0]
        self.assertEqual(zzz["result"], "CYCLE_ENTRY_BUDGET_SPENT")
        self.assertEqual(len(self._entry_posts()), 1)
        self.assertNotIn(AAA, self._open_syms())   # alfabetik ilk ARTIK yok

    def _advance_and_tick(self):
        self.clock.advance(60_000)
        for s in SYMS:
            self.ex.set_mark(s, 100.0)
        return self._tick()

    def test_02_best_per_cycle_then_cap_blocks_third(self):
        """AŞAMA 6 kabul 2+3: döngü-1 EN İYİ adayı doldurur (MMM);
        döngü-2 ikinciyi (ZZZ); ÜÇÜNCÜ aday (AAA) slot 2/2 cap'iyle
        engellenir (ret gerekçeli, POST yok)."""
        self._write_brain(self._records_three())
        self._tick()                              # döngü-1 → MMM
        self.assertEqual(self._open_syms(), [MMM])
        self._advance_and_tick()                  # döngü-2 → ZZZ
        self.assertEqual(self._open_syms(), [MMM, ZZZ])
        self._advance_and_tick()                  # döngü-3 → AAA cap'te RED
        tl = self._tick_log()
        aaa = [e for e in tl["evaluated"] if e["symbol"] == AAA][0]
        self.assertEqual(aaa["result"], "BLOCKED")
        self.assertIn("OPERATIONAL_POSITION_CAP",
                      " ".join(aaa["blockers"] or []))
        self.assertEqual(len(self._entry_posts()), 2)     # 3. POST yok
        self.assertEqual(len(self.lc.rm.open_positions()), 2)

    def test_03_idempotency_preserved(self):
        """Kabul 4: sıralama idempotency'yi DEĞİŞTİRMEDİ — tüketilen
        karar tekrar oynatılamaz; decision_id biçimi aynı kalır."""
        self._write_brain(self._records_three())
        self._tick()                       # döngü-1 → MMM doldu
        self._advance_and_tick()           # döngü-2 → ZZZ doldu
        for s in (MMM, ZZZ):
            did = decision_id_for(decision_bar_open_ts_for(NOW), s, 1)
            self.assertTrue(self.lc._brain_sig_consumed(did))
        self._advance_and_tick()           # döngü-3 → aynı kararlar tekrar
        tl = self._tick_log()
        for s in (MMM, ZZZ):
            e = [x for x in tl["evaluated"] if x["symbol"] == s][0]
            self.assertEqual(e["result"], "DUPLICATE_BRAIN_DECISION")
        self.assertEqual(self._open_syms(), [MMM, ZZZ])   # yeni pozisyon yok
        self.assertEqual(len(self._entry_posts()), 2)
        # kimlik alanı sıralamadan etkilenmedi: brainsig anahtarı hâlâ
        # decision_id üzerinden (karakter dizisi birebir korunur)
        did = decision_id_for(decision_bar_open_ts_for(NOW), MMM, 1)
        self.assertEqual(
            did, "BR%d:%s:%d" % (decision_bar_open_ts_for(NOW), MMM, 1))

    def test_04_missing_metrics_demoted_not_silent(self):
        """Kabul 5: eksik metrikli aday SESSİZCE öne çıkmaz — sona
        düşer, BRAIN_ORDER_DEMOTE kaydı düşer. AŞAMA 6: ilk döngüde
        bütçe metrik-TAM adaya gider; eksik metrikli aday ATILMAZ —
        sonraki döngüde değerlendirilir ve dolar."""
        self._write_brain([
            brain_record(AAA, 1, notional=50.0,
                         expected_net_return_pct=None,
                         signal_score=70.0),          # eksik exp_net
            brain_record(ZZZ, 1, notional=49.0,
                         expected_net_return_pct=0.020,
                         signal_score=65.0),
        ])
        self._tick()
        tl = self._tick_log()
        # alfabetik ilk (AAA) değil, METRİK TAM olan ZZZ ÖNCE işlendi
        self.assertEqual([e["symbol"] for e in tl["evaluated"]], [ZZZ, AAA])
        # AŞAMA 6: ZZZ bütçeyi tüketti — AAA bu döngüde işlenmedi
        # (ERTALENDİ; atılmadı)
        self.assertEqual(self._open_syms(), [ZZZ])
        aaa_e = [e for e in tl["evaluated"] if e["symbol"] == AAA][0]
        self.assertEqual(aaa_e["result"], "CYCLE_ENTRY_BUDGET_SPENT")
        demotes = [r for r in self._orders_log()
                   if r.get("kind") == "BRAIN_ORDER_DEMOTE"]
        self.assertEqual(len(demotes), 1)
        aaa_did = decision_id_for(decision_bar_open_ts_for(NOW), AAA, 1)
        self.assertIn(aaa_did, demotes[0]["demoted_decision_ids"])
        # sonraki döngü: eksik metrikli aday DEĞERLENDİRİLİR ve dolar
        self._advance_and_tick()
        self.assertEqual(self._open_syms(), [AAA, ZZZ])


class TestOrderKeyUnit(unittest.TestCase):
    """_brain_candidate_order_key birim kanıtları (deterministik tie-break
    + eksik metrik demotion + kimlik dokunulmazlığı)."""

    @staticmethod
    def _dec(symbol, exp, score, did=None):
        record = {"signal_score": score} if score is not None else {}
        return type("D", (), {
            "decision_id": did or f"BR0:{symbol}:1",
            "symbol": symbol, "direction": 1,
            "expected_net_return_pct": exp, "record": record})()

    def test_missing_exp_demoted(self):
        k_ok = LiveCanary._brain_candidate_order_key(self._dec("A", 0.01, 50))
        k_no = LiveCanary._brain_candidate_order_key(self._dec("B", None, 50))
        self.assertEqual(k_ok[0], 0)
        self.assertEqual(k_no[0], 1)              # grup 1 = sonda

    def test_missing_score_demoted(self):
        k_no = LiveCanary._brain_candidate_order_key(self._dec("B", 0.01, None))
        self.assertEqual(k_no[0], 1)

    def test_record_not_dict_demoted(self):
        d = self._dec("B", 0.01, 50)
        d.record = None
        self.assertEqual(LiveCanary._brain_candidate_order_key(d)[0], 1)

    def test_higher_exp_first(self):
        ks = LiveCanary._brain_candidate_order_key
        self.assertLess(ks(self._dec("Z", 0.05, 10)),
                        ks(self._dec("A", 0.01, 99)))

    def test_equal_exp_higher_score_first(self):
        ks = LiveCanary._brain_candidate_order_key
        self.assertLess(ks(self._dec("Z", 0.02, 80)),
                        ks(self._dec("A", 0.02, 70)))

    def test_full_tie_decision_id_ascending(self):
        """Deterministik tie-break: eşit metriklerde decision_id artan —
        sıralama sonucu her koşumda aynı."""
        ks = LiveCanary._brain_candidate_order_key
        a = self._dec("X", 0.02, 70, did="BR100:BETAUSDT:1")
        b = self._dec("Y", 0.02, 70, did="BR200:ALPHAUSDT:1")
        self.assertLess(ks(a), ks(b))             # BR100 < BR200

    def test_decision_id_untouched(self):
        """Sıralama anahtarı idempotency anahtarıyla KARIŞMAZ: key yalnız
        sıralama üretir; decision_id DEĞİŞTİRİLMEZ (aynı nesne geri
        okunur)."""
        d = self._dec("X", 0.02, 70, did="BR777:XUSDT:1")
        LiveCanary._brain_candidate_order_key(d)
        self.assertEqual(d.decision_id, "BR777:XUSDT:1")


if __name__ == "__main__":
    unittest.main()
