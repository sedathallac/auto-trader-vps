"""OPERATÖR TALİMATI 2026-12-15 §1-§6 — V2 AĞIRLIKSIZ DENEYSEL CANLI
İŞLEM hedefli kabul testleri.

Kapsam (YALNIZ kritik kabul davranışları — geniş/tekrarlı paket YOK,
talimat §6: gereksiz araştırma ve geniş test döngüsü YOK):
  M1 oy kuralı (adapter) — üretim manifestinden 27 yönlü faktör (F3
     expected_sign=0 → oy VERMEZ); her faktöre eşit oy; LONG/SHORT için
     yarısından fazlası aynı yön; eşitlik → yön 0 (NO_TRADE); eksik/
     non-finite faktör → None (fail-closed).
  M2 mod env'i — CANARY_V2_MODE varsayılan weighted; bilinmeyen değer
     → ValueError (sessiz varsayılan dönüş YOK).
  M3 beyin deneysel arm — karar = çoğunluk oyu; oy dağılımı (v2_votes)
     + mod etiketi (v2_mode) kayda geçer; eksik faktör → V2U_FACTOR_
     MISSING; çoğunluk yok → V2U_NO_MAJORITY; weighted sözleşme
     (load_weights) deneysel yönde ÇAĞRILMAZ (donmuş davranış).
  M4 canlı kaynak guard'ı — mod etiketi uyuşmayan aday REDdedilir
     (V2_SOURCE_MISMATCH; emir YOK — iki süreç farklı modda çalışamaz);
     uyuşan deneysel aday emir zincirine girer (denetim alanlarıyla).
  M5 kurulum doğrulaması — bilinmeyen v2_mode / legacy arm + deneysel
     mod → ValueError (beyin VE canary_live iki tarafta da).

Test izolasyonu: FakeExchange + sentetik BRAIN_DB + sentetik 4h barlar;
ağ YOK, gerçek Binance emri YOK (FakeExchange bellek içi).
"""
import json
import os
import random
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ARŞİV (2026-12-23, operatör kararı): V2 arşive kaldırıldı — bu suit
# tarihsel referanstır. Canlı koddan v2 arm'i kaldırıldığı için yeni
# kodla ÇALIŞMAZ; canlı suite'te toplanmaz (bkz. archive/v2/README.md).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))          # repo kökü (archive/v2 altından)
raise unittest.SkipTest(
    "V2 arsive kaldirildi (2026-12-23) — tarihsel referans; canli koddan "
    "v2 arm'i kaldirildi, bu suit yeni kodla calismaz "
    "(archive/v2/README.md)")

from tests.blok28_1_fake import (FakeExchange, FakeClock, make_canary,  # noqa: E402
                                 prime, T0)
import canary_quality as cq  # noqa: E402
from canary_live import set_direction_enabled  # noqa: E402
from canary_brain import MODEL_VERSION  # noqa: E402
from canary_brain_adapter import (BrainDecisionSource,  # noqa: E402
                                  brain_fixture_db, SIGNAL_SOURCE_BRAIN)
from canary_brain_runner import BrainRunner  # noqa: E402
import canary_brain_runner as cbr  # noqa: E402
from canary_v2_adapter import (  # noqa: E402
    ENTRY_SOURCE_V2, V2_MODEL_VERSION, V2_MODE_WEIGHTED,
    V2_MODE_UNWEIGHTED_EXPERIMENTAL, V2_EXPERIMENTAL_TAG,
    load_v2_mode, experimental_voters, experimental_vote)
from canary_v2_engine import compute_factors  # noqa: E402
from h1_adapter import H1SignalEngine  # noqa: E402

BAR = 4 * 3600 * 1000
FUND = 8 * 3600 * 1000


# --------------------------------------------------------------- M1
class TestM1VoteRule(unittest.TestCase):
    """Eşit-oy karar kuralı (talimat §1) — adapter sözleşmesi."""

    def test_voters_27_directional_f3_excluded(self):
        voters = experimental_voters()
        # üretim manifesti (donmuş FACTORS) 28 faktör; F3 yönsüz → 27 oyuncu
        self.assertEqual(len(voters), 27)
        self.assertNotIn("F3", [c for c, _s in voters])
        for col, sign in voters:
            self.assertIn(abs(sign), (1,))   # her oyuncu YÖNLÜ

    def test_majority_long_and_short(self):
        voters = experimental_voters()
        # 20 LONG / 7 SHORT → LONG (20×2 > 27). LONG oyu isteyen faktöre
        # değeri beklenen işaret YÖNÜNDE ver (vote = sign×expected_sign).
        vals = {c: (float(s) if i < 20 else -float(s))
                for i, (c, s) in enumerate(voters)}
        v = experimental_vote(vals, voters)
        self.assertEqual(v["direction"], 1)
        self.assertEqual(v["votes_long"], 20)
        self.assertEqual(v["votes_short"], 7)
        self.assertAlmostEqual(v["margin_long"], 13 / 27)
        # aynada: 20 SHORT / 7 LONG → SHORT
        vals2 = {c: -x for c, x in vals.items()}
        v2 = experimental_vote(vals2, voters)
        self.assertEqual(v2["direction"], -1)
        self.assertAlmostEqual(v2["margin_long"], -13 / 27)

    def test_sign_correction_respected(self):
        voters = experimental_voters()
        # beklenen işaret −1 olan faktörde NEGATİF değer → LONG oyu
        neg = [c for c, s in voters if s == -1][:1]
        pos = [c for c, s in voters if s == +1][:1]
        vals = {c: 0.0 for c, _s in voters}
        for c in neg:
            vals[c] = -1.0        # sign(−1)×(−1) = +1 LONG
        for c in pos:
            vals[c] = -1.0        # sign(−1)×(+1) = −1 SHORT
        v = experimental_vote(vals, voters)
        self.assertEqual(v["votes_long"], len(neg))
        self.assertEqual(v["votes_short"], len(pos))

    def test_tie_no_majority(self):
        voters = experimental_voters()
        # 13 LONG / 13 SHORT / 1 çekimser → 13×2=26 > 27 DEĞİL → yön 0
        vals = {}
        for i, (c, s) in enumerate(voters):
            vals[c] = (float(s) if i < 13
                       else (-float(s) if i < 26 else 0.0))
        v = experimental_vote(vals, voters)
        self.assertEqual(v["direction"], 0)
        self.assertEqual(v["votes_long"], 13)
        self.assertEqual(v["votes_short"], 13)

    def test_missing_or_non_finite_factor_no_vote(self):
        voters = experimental_voters()
        base = {c: 1.0 for c, _s in voters}
        self.assertIsNone(experimental_vote(
            {**base, "A1": None}, voters))
        self.assertIsNone(experimental_vote(
            {**base, "A1": float("nan")}, voters))
        self.assertIsNone(experimental_vote(
            {**base, "A1": float("inf")}, voters))
        self.assertIsNone(experimental_vote({}, voters))


# --------------------------------------------------------------- M2
class TestM2ModeEnv(unittest.TestCase):

    def test_default_weighted(self):
        self.assertEqual(load_v2_mode({}), V2_MODE_WEIGHTED)
        self.assertEqual(load_v2_mode({"CANARY_V2_MODE": ""}),
                         V2_MODE_WEIGHTED)

    def test_experimental_value(self):
        self.assertEqual(
            load_v2_mode({"CANARY_V2_MODE": "unweighted_experimental"}),
            V2_MODE_UNWEIGHTED_EXPERIMENTAL)

    def test_unknown_value_raises(self):
        with self.assertRaises(ValueError):
            load_v2_mode({"CANARY_V2_MODE": "bogus"})


# --------------------------------------------------------------- M3
def synth_bars(n, seed, start_ts, p0=100.0):
    """Sentetik deliksiz 4h OHLCV barları (ts, o, h, l, c, qv)."""
    rnd = random.Random(seed)
    bars, p = [], p0
    for i in range(n):
        ts = start_ts + i * BAR
        o = p
        c = p * (1.0 + rnd.uniform(-0.02, 0.02))
        h = max(o, c) * (1.0 + rnd.uniform(0.0, 0.01))
        low = min(o, c) * (1.0 - rnd.uniform(0.0, 0.01))
        qv = 1e7 * (1.0 + rnd.random())
        bars.append((ts, o, h, low, c, qv))
        p = c
    return bars


def synth_funding(bars):
    """Bar aralğını kapsayan yerleşmiş funding [(ts, rate)]."""
    t0, t1 = bars[0][0], bars[-1][0]
    return [(t, 0.0001 if (i % 2) else -0.0001)
            for i, t in enumerate(range(t0, t1 + 1, FUND))]


def synth_gate(price=100.0):
    return SimpleNamespace(
        price=price, spread_pct=0.02, quote_volume_24h=9e7,
        market_data_age_ms=1000, last_funding_rate=0.0001,
        eligible=True, reasons=())


class TestM3BrainUnweighted(unittest.TestCase):
    """Beyin deneysel arm'i — sentetik veriyle tam karar sözleşmesi."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.syms = ["AAAUSDT", "BBBUSDT"]
        self.now_ms = T0 + 220 * BAR
        self.bars = {s: synth_bars(220, 100 + i, T0)
                     for i, s in enumerate(self.syms)}
        self.funding = synth_funding(self.bars[self.syms[0]])
        self.btc = synth_bars(220, 900, T0, p0=50000.0)
        self.engine = H1SignalEngine(symbols=self.syms)
        self.bar_ts = {}
        for s in self.syms:
            self.bar_ts[s] = []
            for b in self.bars[s]:
                self.engine.end_bar(s, b[0], b[4])
                self.bar_ts[s].append(b[0])
        self.gates = {s: synth_gate() for s in self.syms}
        self.runner = BrainRunner(
            db_path=os.path.join(self.tmp.name, "brain.db"),
            log_dir=os.path.join(self.tmp.name, "log"),
            entry_source=ENTRY_SOURCE_V2,
            v2_mode=V2_MODE_UNWEIGHTED_EXPERIMENTAL,
            now_ms=lambda: self.now_ms)
        # ağ katmanı yalıtımı: harici girdiler sentetikten gelir
        self.runner._funding_history = lambda s: self.funding
        self.runner._klines_closed_ohlc = lambda s, now: self.btc
        self.runner._size_direction = (
            lambda s, d, gates, closes, sigma_bar, bar_ts_s, held_risk,
            held_series, account, budget_per, budget_total_consumed:
            {"ok": True, "reasons": [], "warnings": [], "capped_by": [],
             "stop_distance_pct": 2.0, "notional": 50.0, "qty": 0.5,
             "risk_usdt": 1.0})

    def tearDown(self):
        self.runner.db.close()
        self.tmp.cleanup()

    def _run(self):
        return self.runner._v2_records(
            self.now_ms, self.now_ms, self.gates, {}, self.syms,
            self.bars, self.engine, {}, {}, self.bar_ts,
            None, {}, 0.0)

    def test_records_match_direct_recomputation(self):
        records, candidates, v2_info = self._run()
        voters = experimental_voters()
        cols = [c for c, _s in voters]
        # her sembol+yön için kayıt var (2×2=4)
        self.assertEqual(len(records), 4)
        self.assertEqual(v2_info["v2_mode"], V2_EXPERIMENTAL_TAG)
        self.assertEqual(v2_info["n_voters"], 27)
        self.assertEqual(v2_info["entry_source"], ENTRY_SOURCE_V2)
        self.assertIsNone(v2_info["weights_ready"])
        self.assertNotIn("F3", v2_info["voters"])
        n_voted = n_missing = 0
        for s in self.syms:
            btc_pairs = [(b[0], b[4]) for b in self.btc]
            values, _miss = compute_factors(
                self.bars[s], funding=self.funding, btc_bars=btc_pairs,
                market_cs=None, cols=cols)
            vote = experimental_vote(values, voters)
            for d in (1, -1):
                rec = next(r for r in records
                           if r.symbol == s and r.direction == d)
                self.assertEqual(rec.source, ENTRY_SOURCE_V2)
                self.assertEqual(rec.v2_model_version, V2_MODEL_VERSION)
                self.assertEqual(rec.v2_mode, V2_EXPERIMENTAL_TAG)
                self.assertEqual(rec.regime, "V2")
                if vote is None:
                    n_missing += 1
                    self.assertEqual(rec.decision, "REJECTED")
                    self.assertTrue(any(
                        r.startswith("V2U_FACTOR_MISSING")
                        for r in rec.rejection_reasons))
                    self.assertIsNone(rec.v2_votes)
                    self.assertIsNone(rec.v2_composite_z)
                else:
                    if vote["direction"] == d:
                        # çoğunluk yönü → boyutlama patched-ok → ADAY
                        self.assertEqual(rec.decision, "CANDIDATE")
                        self.assertEqual(rec.sizing["notional"], 50.0)
                    else:
                        self.assertEqual(rec.decision, "REJECTED")
                        self.assertTrue(any(
                            r.startswith("V2U_NO_MAJORITY")
                            for r in rec.rejection_reasons))
                    self.assertEqual(rec.v2_votes, vote["votes"])
                    self.assertEqual(
                        rec.v2_composite_z,
                        round(vote["margin_long"] if d > 0
                              else -vote["margin_long"], 6))
            if vote is not None:
                n_voted += 1
        self.assertEqual(v2_info["voted_symbols"], n_voted)
        self.assertEqual(v2_info["factor_missing_symbols"], 2 - n_voted)
        self.assertEqual(
            v2_info["majority_long_symbols"] +
            v2_info["majority_short_symbols"] +
            v2_info["no_majority_symbols"], n_voted)
        # adaylar yalnız çoğunluk yönünde
        for c in candidates:
            self.assertIsNotNone(c.v2_votes)

    def test_candidate_wiring_with_fixed_vote(self):
        # sabit LONG çoğunluk oyu → LONG kayıt ADAY, SHORT kayıt RED;
        # v2_mode/v2_votes/v2_composite_z denetim alanları kayda geçer
        fixed = {"n_voters": 27, "votes_long": 20, "votes_short": 7,
                 "margin_long": 13 / 27, "direction": 1,
                 "votes": {c: (1 if i < 20 else -1)
                           for i, (c, _s) in enumerate(
                               experimental_voters())}}
        with mock.patch.object(cbr, "experimental_vote",
                               return_value=fixed):
            records, candidates, v2_info = self._run()
        self.assertEqual(len(candidates), 2)      # sembol başına 1 LONG
        for c in candidates:
            self.assertEqual(c.direction, 1)
            self.assertEqual(c.v2_mode, V2_EXPERIMENTAL_TAG)
            self.assertEqual(c.v2_votes, fixed["votes"])
            self.assertEqual(c.v2_composite_z, round(13 / 27, 6))
        for r in records:
            if r.direction == -1:
                self.assertEqual(r.decision, "REJECTED")
                self.assertTrue(any(
                    rr.startswith("V2U_NO_MAJORITY")
                    for rr in r.rejection_reasons))
        self.assertEqual(v2_info["majority_long_symbols"], 2)
        self.assertEqual(v2_info["majority_short_symbols"], 0)

    def test_factor_missing_symbol_no_trade(self):
        # E ailesi funding YOK → oyuncu faktörlerden biri hesaplanamıyor
        # → o sembol SKORLANMAZ (fail-closed; eksik veriyle karar YOK)
        self.runner._funding_history = (
            lambda s: None if s == "AAAUSDT" else self.funding)
        records, candidates, v2_info = self._run()
        for r in records:
            if r.symbol == "AAAUSDT":
                self.assertEqual(r.decision, "REJECTED")
                self.assertTrue(any(
                    rr.startswith("V2U_FACTOR_MISSING")
                    for rr in r.rejection_reasons))
        self.assertEqual(v2_info["factor_missing_symbols"], 1)

    def test_weighted_path_untouched_by_mode(self):
        # weighted mod (varsayılan) DONMUŞ sözleşme: weights YOK →
        # NO_TRADE + V2_SOURCE_UNAVAILABLE; deneysel yöntem ÇAĞRILMAZ
        w = BrainRunner(
            db_path=os.path.join(self.tmp.name, "brain_w.db"),
            log_dir=os.path.join(self.tmp.name, "log_w"),
            entry_source=ENTRY_SOURCE_V2,
            v2_weights_path=os.path.join(self.tmp.name, "yok.json"),
            now_ms=lambda: self.now_ms)
        w._v2_unweighted_records = (
            lambda *a, **k: (_ for _ in ()).throw(AssertionError(
                "deneysel yöntem weighted modda çağrılmamalı"))
        )   # noqa: E731  — çağrılırsa test patlar
        try:
            records, candidates, v2_info = w._v2_records(
                self.now_ms, self.now_ms, self.gates, {}, self.syms,
                self.bars, self.engine, {}, {}, self.bar_ts,
                None, {}, 0.0)
            self.assertEqual(records, [])
            self.assertEqual(candidates, [])
            self.assertFalse(v2_info["weights_ready"])
            self.assertIn("V2W_MISSING", v2_info["weights_reason"])
            self.assertEqual(v2_info["decision"], "NO_TRADE")
        finally:
            w.db.close()


# --------------------------------------------------------------- M4
SYM = "ETHUSDT"
TICK_NOW = T0 + 100 * BAR


def uwx_brain_record(symbol, direction, *, ts=TICK_NOW, price=100.0,
                     notional=80.0, ok=True, source=ENTRY_SOURCE_V2,
                     v2_model_version=V2_MODEL_VERSION,
                     v2_composite_z=0.5, v2_mode=V2_EXPERIMENTAL_TAG):
    """Deneysel mod V2 beyin kaydı (PredictionRecord.to_dict biçimi)."""
    return {"symbol": symbol, "direction": direction, "ts": ts,
            "cycle_id": 7, "decision": "CANDIDATE", "regime": "V2",
            "signal_score": None, "quality_threshold": 66.5,
            "quality_pass": True, "calibrated_probability": 0.34,
            "probability_is_calibrated": False,
            "expected_gross_return_pct": 1.6,
            "expected_net_return_pct": 1.1,
            "expected_transaction_costs_pct": 0.5,
            "funding_estimate_pct": 0.1, "slippage_estimate_pct": 0.03,
            "prediction_uncertainty_pct": 5.2, "stop_distance_pct": 2.0,
            "expected_holding_bars": 174.3,
            "expected_holding_hours": 697.2,
            "rejection_reasons": [],
            "model_version": MODEL_VERSION, "calibration_domain": "V2",
            "price": price, "spread_pct": 0.02, "quote_volume_24h": 9e7,
            "last_funding_rate": 0.0001, "momentum": 0.05, "mom_t": 2.0,
            "sigma_bar": 0.01,
            "sizing": {"ok": ok, "reasons": [], "warnings": [],
                       "capped_by": [], "stop_distance_pct": 2.0,
                       "notional": notional if ok else None,
                       "qty": (notional / price) if ok else None,
                       "risk_usdt": notional * 0.02 if ok else None},
            "source": source, "v2_model_version": v2_model_version,
            "v2_composite_z": v2_composite_z,
            "v2_factor_z": None,
            "v2_mode": v2_mode,
            "v2_votes": {"A1": 1, "B1": -1}}


class UwxLiveBase(unittest.TestCase):
    """FakeExchange + sentetik BRAIN_DB + v2 deneysel arm'li canary."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.syms = ["APTUSDT", "ETHUSDT", "WLDUSDT"]
        self.ex.symbols = self.syms
        base = FakeExchange()
        self.ex.filters = dict(base.filters)
        novi = {"tickSize": "0.010", "stepSize": "0.01", "minQty": "0.01",
                "minNotional": "5", "quantityPrecision": 2,
                "pricePrecision": 4}
        for s in ("APTUSDT", "WLDUSDT"):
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
        self.lc = None

    def tearDown(self):
        if self.lc is not None:
            self.lc.stop()
        self.tmp.cleanup()

    def _make(self, records, *, entry_source=ENTRY_SOURCE_V2,
              v2_mode=V2_MODE_UNWEIGHTED_EXPERIMENTAL):
        brain_fixture_db(self.brain_path, [{
            "cycle_id": 7, "ts": TICK_NOW, "decision": "CANDIDATE",
            "model_version": MODEL_VERSION, "universe_eligible": 519,
            "market_data_covered": 519, "liquid": 152, "history_warm": 152,
            "scored": 152, "records": records}])
        brain = BrainDecisionSource(
            db_path=self.brain_path, expected_model_version=MODEL_VERSION,
            now_ms=lambda: self.clock())
        self.lc = make_canary(
            self.tmp.name, self.ex, entry_policy=cq.ENTRY_POLICY_QUALITY,
            symbols=self.syms, signal_source=SIGNAL_SOURCE_BRAIN,
            brain_source=brain, entry_source=entry_source,
            v2_mode=v2_mode)
        prime(self.lc)
        self.lc._set_state("brain_exit_policy", "RISK_ONLY")
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        set_direction_enabled(self.lc.db_path, -1, True, "t", "test")
        return self.lc

    def _tick(self, lc=None):
        lc = lc or self.lc
        if self.clock() < TICK_NOW:
            self.clock.advance(TICK_NOW - self.clock())
            for s in list(self.ex.mark_ts):
                self.ex.mark_ts[s] = self.clock()
            self.ex.book_ticker_time = {}
            for r in self.ex.premium_index():
                lc.rm.update_mark(r["symbol"], float(r["markPrice"]),
                                  int(r["time"]))
        return lc.strategy_tick(now_ms=self.clock())

    def _orders_log(self):
        p = os.path.join(self.tmp.name, "live_orders.jsonl")
        if not os.path.exists(p):
            return []
        return [json.loads(x) for x in open(p) if x.strip()]


class TestM4LiveModeGuard(UwxLiveBase):

    def test_experimental_candidate_enters_chain_with_audit_fields(self):
        self._make([uwx_brain_record(SYM, 1)])
        out = self._tick()
        self.assertNotEqual(out, [])
        logs = self._orders_log()
        # emir gönderildi + doldu (FakeExchange bellek içi); giriş
        # denemesi kaydı entry_source taşır (monitor §8.2 okur)
        atts = [r for r in logs if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertTrue(atts)
        self.assertEqual(atts[0]["entry_source"], ENTRY_SOURCE_V2)
        self.assertNotEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertFalse([r for r in logs
                          if r["kind"] == "V2_SOURCE_MISMATCH"])

    def test_brain_decision_record_carries_v2_mode(self):
        # geçerli kaynak + geçersiz boyutlandırma → BLOCKED yolu
        # BRAIN_DECISION kaydını yazar; mod etiketi orada görünür
        # (BÖLÜM F denetim alanları deseni + talimat §1 mod kaydı)
        self._make([uwx_brain_record(SYM, 1, ok=False, notional=0)])
        self._tick()
        logs = self._orders_log()
        bds = [r for r in logs if r.get("kind") == "BRAIN_DECISION"]
        self.assertTrue(bds)
        self.assertEqual(bds[0]["entry_source"], ENTRY_SOURCE_V2)
        self.assertEqual(bds[0]["record_source"], ENTRY_SOURCE_V2)
        self.assertEqual(bds[0]["v2_model_version"], V2_MODEL_VERSION)
        self.assertEqual(bds[0]["v2_mode"], V2_EXPERIMENTAL_TAG)
        self.assertEqual(bds[0]["result"], "BLOCKED")

    def test_mode_mismatch_weighted_record_blocked_no_order(self):
        # deneysel canlı + weighted-usulü kayıt (v2_mode=None) → RED
        self._make([uwx_brain_record(SYM, 1, v2_mode=None)])
        self._tick()
        logs = self._orders_log()
        mism = [r for r in logs if r["kind"] == "V2_SOURCE_MISMATCH"]
        self.assertEqual(len(mism), 1)
        self.assertIsNone(mism[0]["record_v2_mode"])
        self.assertEqual(mism[0]["expected_v2_mode"],
                         V2_EXPERIMENTAL_TAG)
        self.assertEqual(mism[0]["action"], "RETRYABLE_BLOCK")
        self.assertFalse([r for r in logs
                          if r.get("kind") == "LIVE_ENTRY_ATTEMPT"])

    def test_weighted_live_rejects_experimental_record(self):
        # ayna: weighted canlı + deneysel kayıt → RED (modlar karışamaz)
        self._make([uwx_brain_record(SYM, 1)],
                   v2_mode=V2_MODE_WEIGHTED)
        self._tick()
        logs = self._orders_log()
        mism = [r for r in logs if r["kind"] == "V2_SOURCE_MISMATCH"]
        self.assertEqual(len(mism), 1)
        self.assertEqual(mism[0]["record_v2_mode"],
                         V2_EXPERIMENTAL_TAG)
        self.assertIsNone(mism[0]["expected_v2_mode"])
        self.assertFalse([r for r in logs
                          if r.get("kind") == "LIVE_ENTRY_ATTEMPT"])

    def test_legacy_source_still_blocked_in_experimental(self):
        # §2: legacy kaynaklı aday deneysel modda da KESİN RED
        self._make([uwx_brain_record(SYM, 1, source="legacy")])
        self._tick()
        logs = self._orders_log()
        self.assertTrue([r for r in logs
                         if r["kind"] == "V2_SOURCE_MISMATCH"])
        self.assertFalse([r for r in logs
                          if r.get("kind") == "LIVE_ENTRY_ATTEMPT"])


# --------------------------------------------------------------- M5
class TestM5Construction(unittest.TestCase):
    """İki süreç farklı modda ÇALIŞAMAZ — kurulum sözleşmesi."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_brain_runner_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            BrainRunner(
                db_path=os.path.join(self.tmp.name, "b.db"),
                log_dir=self.tmp.name, entry_source=ENTRY_SOURCE_V2,
                v2_mode="bogus")

    def test_brain_runner_experimental_with_legacy_source_raises(self):
        with self.assertRaises(ValueError):
            BrainRunner(
                db_path=os.path.join(self.tmp.name, "b.db"),
                log_dir=self.tmp.name,
                v2_mode=V2_MODE_UNWEIGHTED_EXPERIMENTAL)

    def test_live_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            make_canary(self.tmp.name, FakeExchange(),
                        entry_policy=cq.ENTRY_POLICY_QUALITY,
                        symbols=["ETHUSDT"],
                        signal_source=SIGNAL_SOURCE_BRAIN,
                        brain_source=BrainDecisionSource(
                            db_path=os.path.join(self.tmp.name, "br.db")),
                        entry_source=ENTRY_SOURCE_V2, v2_mode="bogus")

    def test_live_experimental_with_legacy_source_raises(self):
        with self.assertRaises(ValueError):
            make_canary(self.tmp.name, FakeExchange(),
                        entry_policy=cq.ENTRY_POLICY_QUALITY,
                        symbols=["ETHUSDT"],
                        signal_source=SIGNAL_SOURCE_BRAIN,
                        brain_source=BrainDecisionSource(
                            db_path=os.path.join(self.tmp.name, "br.db")),
                        v2_mode=V2_MODE_UNWEIGHTED_EXPERIMENTAL)


# --------------------------------------------------------------- M6
class TestM6MonitorModeAware(unittest.TestCase):
    """Monitor entry:v2_unavailable denetimi mod-farkındalığı.

    OPERATÖR TALİMATI 2026-12-15 §1: unweighted_experimental modda
    weights artefaktı KULLANILMAZ → kuyruktaki eski weighted-dönem
    V2_SOURCE_UNAVAILABLE olayları CRIT üretMEZ (ENTRY re-pause YOK);
    weighted modda eski davranış aynen korunur (CRIT)."""

    def _monitor(self, bot_records, brain_records):
        import importlib.util
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bot_log = os.path.join(tmp.name, "live_orders.jsonl")
        brain_log = os.path.join(tmp.name, "brain_cycles.jsonl")
        with open(bot_log, "w") as f:
            for r in bot_records:
                f.write(json.dumps(r) + "\n")
        with open(brain_log, "w") as f:
            for r in brain_records:
                f.write(json.dumps(r) + "\n")
        spec = importlib.util.spec_from_file_location(
            "canary_monitor_uwx_test", os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "deploy", "canary_monitor.py"))
        mod = importlib.util.module_from_spec(spec)
        os.environ["CANARY_MONITOR_BOT_LOG"] = bot_log
        os.environ["CANARY_MONITOR_BRAIN_CYCLE_LOG"] = brain_log
        try:
            spec.loader.exec_module(mod)
        finally:
            del os.environ["CANARY_MONITOR_BOT_LOG"]
            del os.environ["CANARY_MONITOR_BRAIN_CYCLE_LOG"]
        return mod

    def test_experimental_mode_unavailable_events_not_crit(self):
        mod = self._monitor(
            [{"t": 1, "kind": "RUNNER_START", "entry_source": "v2",
              "v2_mode": "unweighted_experimental"}],
            [{"t": 1, "kind": "V2_SOURCE_UNAVAILABLE",
              "reason": "V2W_MISSING:/yok"}])
        ck = mod.Check()
        mod._check_entry_v2_source(ck)
        res = {r[0]: r[1] for r in ck.results}
        self.assertEqual(res.get("entry:v2_unavailable"), "NA")
        self.assertEqual(res.get("entry:v2_source"), "OK")

    def test_weighted_mode_unavailable_still_crit(self):
        # eski release (v2_mode alanı YOK) / weighted → CRIT korunur
        mod = self._monitor(
            [{"t": 1, "kind": "RUNNER_START", "entry_source": "v2"}],
            [{"t": 1, "kind": "V2_SOURCE_UNAVAILABLE",
              "reason": "V2W_MISSING:/yok"}])
        ck = mod.Check()
        mod._check_entry_v2_source(ck)
        res = {r[0]: r[1] for r in ck.results}
        self.assertEqual(res.get("entry:v2_unavailable"), "CRIT")

    def test_experimental_mode_no_events_ok_path(self):
        mod = self._monitor(
            [{"t": 1, "kind": "RUNNER_START", "entry_source": "v2",
              "v2_mode": "unweighted_experimental"}],
            [{"t": 1, "kind": "CYCLE", "decision": "NO_TRADE"}])
        ck = mod.Check()
        mod._check_entry_v2_source(ck)
        res = {r[0]: r[1] for r in ck.results}
        self.assertEqual(res.get("entry:v2_unavailable"), "NA")


if __name__ == "__main__":
    unittest.main()
