"""TALİMAT (kalan işler) §5 — AŞAMA 6: TAM EVREN / KALİTE SEÇİMİ testleri.

Kapsam (talimat §5 zorunlu kabul koşulları):
  S6-1  döngü başına MAKSİMUM 1 YENİ coin girişi (MAX_NEW_ENTRIES_PER_CYCLE)
  S6-2  RED/BLOKE olan aday bütçe TÜKETMEZ — en iyi YÜRÜTÜLEBİLİR aday
        seçilir (aynı döngüde sonraki aday dolar)
  S6-3  ENTRY_UNKNOWN (POST zaman aşımı) bütçeyi TÜKETİR — ikinci aday
        aynı döngüde POST EDEMEZ (mükerrer giriş riski yok)
  S6-4  beşli (5m/15m/1h/4h/1d) konsensüs ÖN FİLTRESİ: REQUIRED modda TF
        kapısını geçmeyen
        aday emir zincirine ALINMAZ (brainsig YAZILMAZ → kalıcı ret değil)
  S6-5  ön filtrelenen aday YENİDEN DEĞERLENDİRİLEBİLİR: yeni döngüde
        geçerli kanıtla dolar (retryable sözleşme)
  S6-6  2 pozisyon cap'i bağımsız korunur (OPERATIONAL_POSITION_CAP)
  S6-7  sabit sözleşme pin'leri: MAX_NEW_ENTRIES_PER_CYCLE=1,
        OPERATIONAL_MAX_OPEN_POSITIONS=2

Kanıt sözleşmesi: ENTRY yalnız FakeExchange.post_calls üzerinde kanıt
(gerçek borsa çağrısı YOK; ağ YOK; geçici dizinler).
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import FakeClock, FakeExchange, make_canary, prime, T0
from tests.test_brain_primary import brain_record, make_brain_db
from tests.test_tf_provider_20261210 import write_manifest, make_rows, \
    TEST_PARAMS
import canary_quality as cq
from canary_live import LiveCanary, set_direction_enabled, \
    MAX_NEW_ENTRIES_PER_CYCLE, OPERATIONAL_MAX_OPEN_POSITIONS
from canary_brain_adapter import (BrainDecisionSource, SIGNAL_SOURCE_BRAIN,
                                  decision_id_for,
                                  decision_bar_open_ts_for)
from canary_brain import MODEL_VERSION
from canary_tf_gate import (TF_GATE_REQUIRED, INTERVAL_MS, TF_4H,
                            TF_INTERVALS)
from canary_tf_provider import TfEvidenceProvider

BAR = 4 * 3600 * 1000
# aday semboller: alfabetik sıra ≠ kalite sırası (ordering testiyle aynı
# desen — Stage 6 seçimi kalite sırasıyla çalışır)
AAA = "AAAUSDT"      # en düşük kalite
MMM = "MMMUSDT"      # en yüksek kalite
ZZZ = "ZZZUSDT"      # orta kalite
SYMS = [AAA, MMM, ZZZ]
# 4h hizalı ortak mum sınırı: karar anı B+30s, kesit B+30s
B = T0 + 60 * INTERVAL_MS[TF_4H]
NOW = B + 30_000


def _records_three():
    return [
        brain_record(AAA, 1, ts=NOW, notional=25.0,
                     expected_net_return_pct=0.010, signal_score=70.0),
        brain_record(MMM, 1, ts=NOW, notional=50.0,
                     expected_net_return_pct=0.050, signal_score=75.0),
        brain_record(ZZZ, 1, ts=NOW, notional=49.0,
                     expected_net_return_pct=0.030, signal_score=72.0),
    ]


class Stage6Base(unittest.TestCase):
    """FakeExchange + sentetik BRAIN_DB + BRAIN_PRIMARY; tf_gate isteğe
    bağlı (REQUIRED + gerçek TfEvidenceProvider)."""

    def setUp(self, tf_gate_mode=None, with_provider=False):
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
        self.manifest = write_manifest(self.tmp.name)
        self.brain_path = os.path.join(self.tmp.name, "brain.db")
        self.brain = BrainDecisionSource(
            db_path=self.brain_path, expected_model_version=MODEL_VERSION)
        kw = {}
        if tf_gate_mode is not None:
            kw["tf_gate_mode"] = tf_gate_mode
        self.lc = make_canary(
            self.tmp.name, self.ex, entry_policy=cq.ENTRY_POLICY_QUALITY,
            symbols=SYMS, signal_source=SIGNAL_SOURCE_BRAIN,
            brain_source=self.brain, **kw)
        prime(self.lc)
        self.lc._set_state("brain_exit_policy", "RISK_ONLY")
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        if with_provider:
            self.provider = TfEvidenceProvider(
                self.ex.klines, self.manifest, extra_bars=2)
            self.lc.tf_evidence_provider = self.provider

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    # ---- yardımcılar -------------------------------------------------------

    def _load_tf_rows(self, drift_by_sym=None):
        """Beş TF kline verisi (son mum B'de kapanır)."""
        for s in SYMS:
            drift = (drift_by_sym or {}).get(s, 0.5)
            for tf in TF_INTERVALS:
                n = TEST_PARAMS[tf]["min_bars"] + 6
                self.ex.kline_data_tf[(s, tf)] = make_rows(
                    INTERVAL_MS[tf], n, boundary=B, drift=drift)

    def _tick(self, now=NOW):
        """Karar döngüsü: saat 'now'a, market verisi tazelenir."""
        if self.clock() < now:
            self.clock.advance(now - self.clock())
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

    def _tick_log(self):
        ticks = [r for r in self._orders_log()
                 if r.get("kind") == "BRAIN_TICK"]
        return ticks[-1] if ticks else None

    def _entry_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_order" and not c.get("reduce_only")]

    def _open_syms(self):
        return sorted(p["symbol"] for p in self.lc.rm.open_positions())


class TestCycleEntryBudget(Stage6Base):

    def test_s6_1_max_one_new_entry_per_cycle(self):
        """İKİ geçerli aday aynı döngüde → YALNIZ en iyisi (MMM) POST
        eder; ZZZ CYCLE_ENTRY_BUDGET_SPENT (ertelendi, atılmadı)."""
        make_brain_db(self.brain_path, _records_three(), cycle_ts=NOW)
        self._tick()
        self.assertEqual(self._open_syms(), [MMM])
        self.assertEqual(len(self._entry_posts()), 1)
        tl = self._tick_log()
        zzz = [e for e in tl["evaluated"] if e["symbol"] == ZZZ][0]
        self.assertEqual(zzz["result"], "CYCLE_ENTRY_BUDGET_SPENT")
        self.assertEqual(tl["entry_budget"], 1)
        self.assertEqual(tl["entry_spent_by"],
                         [e["decision_id"] for e in tl["evaluated"]
                          if e["symbol"] == MMM][0])

    def test_s6_2_blocked_candidate_does_not_consume_budget(self):
        """EN İYİ aday RED edilirse (boyutlama geçersiz) bütçe tükenMEZ —
        sıradaki YÜRÜTÜLEBİLİR aday aynı döngüde dolar."""
        recs = _records_three()
        for r in recs:
            if r["symbol"] == MMM:
                r["sizing"] = {"ok": False,
                               "reasons": ["SR_NO_RISK_BUDGET"]}
        make_brain_db(self.brain_path, recs, cycle_ts=NOW)
        self._tick()
        # MMM BLOCKED (boyutlama geçersiz — bütçe TÜKENMEDİ) → ZZZ aynı
        # döngüde doldu
        self.assertEqual(self._open_syms(), [ZZZ])
        self.assertEqual(len(self._entry_posts()), 1)
        tl = self._tick_log()
        mmm = [e for e in tl["evaluated"] if e["symbol"] == MMM][0]
        self.assertEqual(mmm["result"], "BLOCKED")
        self.assertIn("BRAIN_SIZING_NOT_OK", " ".join(mmm["blockers"] or []))
        # bütçeyi TÜKETEN MMM'nin RED'İ DEĞİL, ZZZ'nin DOLMASIdır
        self.assertEqual(tl["entry_spent_by"],
                         decision_id_for(decision_bar_open_ts_for(NOW),
                                         ZZZ, 1))

    def test_s6_3_unknown_consumes_budget(self):
        """ENTRY_UNKNOWN (POST zaman aşımı) bütçeyi TÜKETİR — emir var
        olabilir; ikinci aday aynı döngüde POST EDEMEZ."""
        self.ex.timeout_client_ids.add("C281E1")   # ilk ENTRY POST
        make_brain_db(self.brain_path, _records_three(), cycle_ts=NOW)
        self._tick()
        tl = self._tick_log()
        mmm = [e for e in tl["evaluated"] if e["symbol"] == MMM][0]
        self.assertIn("UNKNOWN", str(mmm["result"]))
        zzz = [e for e in tl["evaluated"] if e["symbol"] == ZZZ][0]
        self.assertEqual(zzz["result"], "CYCLE_ENTRY_BUDGET_SPENT")
        self.assertEqual(len(self._entry_posts()), 1,
                         "UNKNOWN sonrası ikinci POST ÇIKMAZ")

    def test_s6_6_cap_two_preserved_across_cycles(self):
        """2 pozisyon cap'i döngü bütçesinden BAĞIMSIZ korunur: üçüncü
        aday (AAA) slot 2/2'de OPERATIONAL_POSITION_CAP ile reddedilir."""
        make_brain_db(self.brain_path, _records_three(), cycle_ts=NOW)
        self._tick()                     # döngü-1: MMM
        self.clock.advance(60_000)
        self._tick()                     # döngü-2: ZZZ
        self.clock.advance(60_000)
        self._tick()                     # döngü-3: AAA → cap RED
        tl = self._tick_log()
        aaa = [e for e in tl["evaluated"] if e["symbol"] == AAA][0]
        self.assertEqual(aaa["result"], "BLOCKED")
        self.assertIn("OPERATIONAL_POSITION_CAP",
                      " ".join(aaa["blockers"] or []))
        self.assertEqual(self._open_syms(), [MMM, ZZZ])
        self.assertEqual(len(self._entry_posts()), 2)


class TestTfPrefilter(Stage6Base):

    def setUp(self):
        super().setUp(tf_gate_mode=TF_GATE_REQUIRED, with_provider=True)

    def test_s6_4_tf_prefilter_blocks_nonconsensus(self):
        """REQUIRED: TF kapısını geçmeyen aday (MMM serisi DÜŞÜYOR ama
        LONG adayı) emir zincirine ALINMAZ — brainsig YAZILMAZ (kalıcı
        ret DEĞİL), POST yok; geçen aday (ZZZ) aynı döngüde dolar."""
        self._load_tf_rows(drift_by_sym={MMM: -0.5, ZZZ: 0.5, AAA: 0.5})
        make_brain_db(self.brain_path, _records_three(), cycle_ts=NOW)
        self._tick()
        tl = self._tick_log()
        # MMM ön filtrelendi (yön uyumsuz — SHORT kanıtı LONG adayı)
        pre = [p for p in tl["tf_prefiltered"] if p["symbol"] == MMM]
        self.assertEqual(len(pre), 1)
        self.assertIn("yon_uyusmazligi", " ".join(pre[0]["reasons"]))
        # MMM değerlendirilMEDİ (evaluated listesinde YOK)
        self.assertNotIn(MMM, [e["symbol"] for e in tl["evaluated"]])
        # brainsig YAZILMADI → kalıcı ret değil (retryable sözleşme)
        did = decision_id_for(decision_bar_open_ts_for(NOW), MMM, 1)
        self.assertFalse(self.lc._brain_sig_consumed(did))
        # ZZZ (geçen aday) doldu — POST kanıtı
        self.assertEqual(self._open_syms(), [ZZZ])
        self.assertEqual(len(self._entry_posts()), 1)

    def test_s6_5_prefiltered_candidate_retryable_next_cycle(self):
        """Ön filtrelenen aday YENİ döngüde geçerli kanıtla DOLAR —
        ön filtre kalıcı tüketim DEĞİLDİR (brainsig yazılmadı)."""
        self._load_tf_rows(drift_by_sym={MMM: -0.5, ZZZ: 0.5, AAA: 0.5})
        make_brain_db(self.brain_path, _records_three(), cycle_ts=NOW)
        self._tick()                     # döngü-1: MMM ön filtrelendi
        self.assertEqual(self._open_syms(), [ZZZ])
        # döngü-2: MMM serisi ARTAN (yeni kanıt — taşıma yok) ama cap 2/2
        # dolmadan önce ZZZ tüketildi; MMM artık cap'e takılır mı?
        # ZZZ açık (1/2) → MMM ikinci döngüde DEĞERLENDİRİLİR ve dolar
        self._load_tf_rows(drift_by_sym={MMM: 0.5, ZZZ: 0.5, AAA: 0.5})
        self.clock.advance(60_000)
        self._tick()                     # döngü-2: MMM kanıt geçerli
        tl = self._tick_log()
        self.assertIn(MMM, [e["symbol"] for e in tl["evaluated"]],
                      "ön filtrelenen aday yeni döngüde işlenmeli")
        self.assertEqual(self._open_syms(), [MMM, ZZZ])
        self.assertEqual(len(self._entry_posts()), 2)


class TestContractPins(unittest.TestCase):

    def test_s6_7_operational_constants_pinned(self):
        """Sabit sözleşme: döngü başına 1 yeni giriş; eşzamanlı 2 açık
        pozisyon (operatör limiti) — bilinçli değişiklik olmadan sabit."""
        self.assertEqual(MAX_NEW_ENTRIES_PER_CYCLE, 1)
        self.assertEqual(OPERATIONAL_MAX_OPEN_POSITIONS, 2)

    def test_s6_7b_prefilter_only_in_required_mode(self):
        """OFF modda (yalnız test fabrikası) ön filtre ÇALIŞMAZ —
        kanıtsız aday try_entry'de TF kapısına düşer (eski davranış)."""
        with tempfile.TemporaryDirectory() as d:
            try:
                lc = make_canary(d, FakeExchange())
                self.assertFalse(lc._tf_gate_required())
            finally:
                lc.stop()


if __name__ == "__main__":
    unittest.main()
