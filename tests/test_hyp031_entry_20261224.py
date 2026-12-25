"""test_hyp031_entry_20261224.py — HYP-031 GİRİŞ KAYNAĞI kabul testleri.

HYP-031 (2026-12-24): haftalık kesitsel momentum (mom+max+turn kompozit,
kartil long/short) canlı botun giriş karar kaynağı olarak
implementasyonunun kabulü. Kaynak zincir:
  prereg (kilitli)  : research/prereg_hyp031_mommax_turn_20261223.json
  referans uygulama : tools/hyp006/forward_eval_hyp031.py
  üretim modülü     : canary_hyp031.py + canary_brain_runner hyp031 arm'i
                      + canary_live kaynak guard'ı/sıralaması

Kapsam (yalnız kritik kabul davranışları):
  H1 faktör doğruluğu — referans çekirdeğinin birebir transkripsiyonuyla
     eşdeğerlik (rastgele veri, çoklu tohum) + elerme kuralları (t/tL
     eksik, kapanış ≤0, nokta/getiri alt sınırı, qv0≤0).
  H2 kompozit + kartil seçimi — bağımsız yeniden hesapla eşitlik;
     n=8 → kk=2 bacak; n=4 → kesit RED; deterministik sıra.
  H3 hafta çapa aritmetiği — ANCHOR_EPOCH hizası, R<2 RED, haftanın
     ilk saatinde çapa KAPANMAMIŞ → bekle (PIT).
  H4 beyin arm'i uçtan uca — gerçek run_cycle (sahte ağ katmanı):
     kayıt YALNIZ kartil üyelerine, source/model/regime/signal_score
     sözleşmesi, maliyet modeli 168h tutma, legacy döngü ÇALIŞMAZ,
     execution engelli üye skorlanır ama aday DEĞİL.
  H5 haftalık önbellek — aynı hafta tek fetch; hafta değişince yeniden;
     restart (yeni örnek) → yeniden; 1h PIT filtresi + ağırlık 5.
  H6 fail-closed — R<2 / çapa kapanmamış / kesit <5 → aday ÜRETİLMEZ,
     gerekçe info'da; kapanmamış çapayla fetch YAPILMAZ.
  H7 giriş kaynağı sözleşmesi — hyp031 geçerli; v2 arşiv REDdi sürer;
     bilinmeyen RED; BrainRunner kurulumda doğrular.
  H8 canary_live kaynak guard'ı + sıralama — legacy kayıtlı aday
     ENTRY_SOURCE_MISMATCH ile RETRYABLE_BLOCK (emir YOK); doğru
     kaynaklı aday emir zincirine girer (denetim alanlarıyla);
     sıralama composite_z azalan; kurulum sözleşmesi.

Emir YOK (FakeExchange bellek içi); STRATEGY_NO_GO duruşu değişmez;
ağ YOK.
"""
import datetime as dt
import json
import os
import random
import sqlite3
import statistics as st
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (FakeExchange, FakeClock, make_canary,  # noqa: E402
                                 prime, T0, grant_entry_auth)
import canary_quality as cq  # noqa: E402
from canary_live import set_direction_enabled  # noqa: E402
from canary_brain import (MODEL_VERSION, BR_ILLIQUID_24H,  # noqa: E402
                          gate_market_data_integrity)
from canary_brain_adapter import (BrainDecisionSource,  # noqa: E402
                                  brain_fixture_db, SIGNAL_SOURCE_BRAIN)
from canary_brain_runner import (BrainRunner, W_KLINES_1H,  # noqa: E402
                                 global_ranking)
from canary_entry_source import (ENTRY_SOURCE_LEGACY, ENTRY_SOURCE_HYP031,  # noqa: E402
                                 ENTRY_SOURCES, validate_entry_source)
from canary_hyp031 import (ANCHOR_EPOCH_MS, HOLD_H, HOUR_MS,  # noqa: E402
                           HYP031_MODEL_ID, HYP031_REGIME,
                           HYP031_STATUS_ANCHOR_NOT_CLOSED,
                           HYP031_STATUS_INSUFFICIENT_HISTORY,
                           HYP031_STATUS_OK, KLINES_LIMIT_1H, LOOK_H,
                           STEP_H, anchor_open_ms, compute_cross_section,
                           resolve_week, select_quartiles, week_index)
from h1_adapter import H1SignalEngine  # noqa: E402

BAR = 4 * 3600 * 1000
WEEK = STEP_H * HOUR_MS
# hafta 2 çapası (A+336h) kapanmış, hafta içi güvenli an
NOW = ANCHOR_EPOCH_MS + 2 * WEEK + 5 * HOUR_MS
T_ANCHOR = anchor_open_ms(2)


# ---------------------------------------------------------------------------
# sentetik veri üreticileri
# ---------------------------------------------------------------------------
def synth_1h(n_syms, t_end, seed, *, hours=340, hole_p=0.0):
    """{sym: {open_ts: (close, qv)}} — t_end'e KADAR (dahil) saatlik düzgün
    ızgara. Sembol 0 deliksiz (birleşik allts ızgarası tam); diğerlerinde
    olasılıkla delik. Deterministik (tohum)."""
    rnd = random.Random(seed)
    out = {}
    t0 = t_end - hours * HOUR_MS
    for k in range(n_syms):
        sym = f"S{k:02d}USDT"
        m = {}
        p = 100.0 * (1.0 + 0.4 * rnd.random())
        qv_base = 1e6 * (1.0 + rnd.random())
        for ts in range(t0, t_end + HOUR_MS, HOUR_MS):
            if k > 0 and rnd.random() < hole_p:
                continue                     # delik — faktör penceresi kırılır
            p *= 1.0 + rnd.uniform(-0.01, 0.01)
            qv = qv_base * (1.0 + 0.5 * rnd.random())
            m[ts] = (round(p, 8), round(qv, 4))
        out[sym] = m
    return out


def gold_bars(mom_close=110.0, base_close=100.0, qv0_bar=2.0, qv1_bar=4.0,
              t_end=T_ANCHOR):
    """EL DEĞERİ bilinen tek sembol ızgarası: sabit kapanışlar + t nokta-
    sıçraması; qv0 penceresi 2.0/bar, qv1 penceresi 4.0/bar.
    mom = max = 110/100−1 = 0.10; turn = (168×4)/(169×2)."""
    t0 = t_end - LOOK_H * HOUR_MS
    m = {}
    for ts in range(t0, t_end + HOUR_MS, HOUR_MS):
        c = mom_close if ts == t_end else base_close
        in_qv1 = ts >= t_end - 167 * HOUR_MS
        m[ts] = (c, qv1_bar if in_qv1 else qv0_bar)
    return m


def synth_gate(price=100.0, *, now_ms=NOW):
    """Veri-bütünlüğü TEMİZ kapı (gerçek gate_market_data_integrity)."""
    ticker = {"symbol": "X", "quoteVolume": "50000000",
              "lastPrice": str(price)}
    book = {"bidPrice": str(price * 0.9999), "askPrice": str(price * 1.0001)}
    premium = {"markPrice": str(price), "lastFundingRate": "0.0001",
               "time": now_ms - 1000}
    return gate_market_data_integrity(
        "X", ticker=ticker, book=book, premium=premium, now_ms=now_ms,
        max_age_ms=120_000)


# ---------------------------------------------------------------------------
# referans transkripsiyonu (tools/hyp006/forward_eval_hyp031.py çekirdeği —
# birebir; yalnız disk yükleme yerine bellek sözlüğü alır)
# ---------------------------------------------------------------------------
def reference_cross_section(syms, t_anchor):
    allts = sorted(set().union(*[set(m) for m in syms.values()]))
    i = allts.index(t_anchor)
    LOOK = 336
    t, tL = allts[i], allts[i - LOOK]
    f = {}
    for s, x in syms.items():
        if t not in x or tL not in x or x[t][0] <= 0 or x[tL][0] <= 0:
            continue
        pts = [allts[j] for j in range(i - LOOK, i + 1, 24)
               if allts[j] in x]
        if len(pts) < 6:
            continue
        rets = [x[pts[k]][0] / x[pts[k - 1]][0] - 1
                for k in range(1, len(pts)) if x[pts[k - 1]][0] > 0]
        if len(rets) < 4:
            continue
        qv1 = sum(x[allts[j]][1]
                  for j in range(i - 167, i + 1) if allts[j] in x)
        qv0 = sum(x[allts[j]][1]
                  for j in range(i - LOOK, i - 167) if allts[j] in x)
        if qv0 <= 0:
            continue
        f[s] = {"mom": x[t][0] / x[tL][0] - 1.0,
                "max": max(rets), "turn": qv1 / qv0}
    if len(f) < 5:
        return None, f, None, None
    syms_i = sorted(f)
    comp = {s: 0.0 for s in syms_i}
    for k in ("mom", "max", "turn"):
        vals = [f[s][k] for s in syms_i]
        mu = sum(vals) / len(vals)
        sd = st.stdev(vals) if len(vals) > 1 else 0
        for s, v in zip(syms_i, vals):
            comp[s] += (v - mu) / sd if sd > 0 else 0.0
    srt = sorted(comp.items(), key=lambda q: q[1])
    kk = max(1, int(len(srt) * 0.25))
    hi = [s for s, _ in srt[-kk:]]
    lo = [s for s, _ in srt[:kk]]
    return comp, f, hi, lo


# --------------------------------------------------------------- H1
class TestH1FactorCorrectness(unittest.TestCase):
    """Faktör hesabı — referans eşdeğerliği + elerme kuralları."""

    def test_gold_values(self):
        m = gold_bars()
        comp, factors = compute_cross_section({"GOLDUSDT": m}, T_ANCHOR)
        # tek sembol → kesit < 5 → comp None; faktörler yine görünür
        self.assertIsNone(comp)
        f = factors["GOLDUSDT"]
        self.assertAlmostEqual(f["mom"], 0.10, places=12)
        self.assertAlmostEqual(f["max"], 0.10, places=12)
        # qv1 = 168×4; qv0 = 169×2 (referans asimetrisi BİREBİR)
        self.assertAlmostEqual(f["turn"], (168 * 4.0) / (169 * 2.0),
                               places=12)

    def test_equivalence_with_reference_multiple_seeds(self):
        for seed in (1, 7, 42):
            syms = synth_1h(9, T_ANCHOR, seed, hole_p=0.05)
            r_comp, r_f, r_hi, r_lo = reference_cross_section(
                syms, T_ANCHOR)
            comp, factors = compute_cross_section(syms, T_ANCHOR)
            self.assertEqual(set(factors), set(r_f), f"tohum={seed}")
            for s in r_f:
                for k in ("mom", "max", "turn"):
                    self.assertAlmostEqual(factors[s][k], r_f[s][k],
                                           places=9,
                                           msg=f"tohum={seed} {s}.{k}")
            if r_comp is None:
                self.assertIsNone(comp, f"tohum={seed}")
            else:
                self.assertIsNotNone(comp, f"tohum={seed}")
                for s in r_comp:
                    self.assertAlmostEqual(comp[s], r_comp[s], places=9,
                                           msg=f"tohum={seed} {s}")
                longs, shorts = select_quartiles(comp)
                self.assertEqual(longs, r_hi, f"tohum={seed}")
                self.assertEqual(shorts, r_lo, f"tohum={seed}")

    def test_exclusion_missing_anchor_or_lookback(self):
        m = gold_bars()
        no_anchor = {k: v for k, v in m.items() if k != T_ANCHOR}
        _, f1 = compute_cross_section({"X": no_anchor}, T_ANCHOR)
        self.assertEqual(f1, {})
        no_tL = {k: v for k, v in m.items()
                 if k != T_ANCHOR - LOOK_H * HOUR_MS}
        _, f2 = compute_cross_section({"X": no_tL}, T_ANCHOR)
        self.assertEqual(f2, {})

    def test_exclusion_nonpositive_close(self):
        m = gold_bars()
        m[T_ANCHOR - LOOK_H * HOUR_MS] = (0.0, 2.0)   # tL kapanışı ≤ 0
        _, f = compute_cross_section({"X": m}, T_ANCHOR)
        self.assertEqual(f, {})

    def test_exclusion_too_few_grid_points(self):
        # 24h ızgara noktalarından yalnız 5'i kalsın (< MIN_POINTS=6);
        # t (k=14) ve tL (k=0) dahil — elenen neden pts sayısıdır
        m = gold_bars()
        tL = T_ANCHOR - LOOK_H * HOUR_MS
        keep = {tL + k * 24 * HOUR_MS for k in (0, 2, 4, 8, 14)}
        m2 = {ts: v for ts, v in m.items()
              if (ts - tL) % (24 * HOUR_MS) != 0 or ts in keep}
        pts_n = sum(1 for ts in m2 if (ts - tL) % (24 * HOUR_MS) == 0)
        self.assertEqual(pts_n, 5)               # kurulum doğrulaması
        _, f = compute_cross_section({"X": m2}, T_ANCHOR)
        self.assertEqual(f, {})

    def test_exclusion_too_few_returns(self):
        # pts ≥ 6 ama ardışık getiri < 4: ara noktaların kapanışı ≤ 0
        # (referans: yalnız ÖNCEKİ kapanış > 0 — p0→p1 getirisi −1 yasal)
        m = gold_bars()
        tL = T_ANCHOR - LOOK_H * HOUR_MS
        for k in range(1, 12):                   # p1..p11 kapanışı 0
            m[tL + k * 24 * HOUR_MS] = (0.0, 2.0)
        # sayılan rets: (p0→p1)=−1, (p12→p13), (p13→p14) → 3 < 4
        _, f = compute_cross_section({"X": m}, T_ANCHOR)
        self.assertEqual(f, {})

    def test_exclusion_qv0_nonpositive(self):
        m = gold_bars()
        for ts in list(m):                        # qv0 penceresi tamamen 0
            if ts < T_ANCHOR - 167 * HOUR_MS:
                m[ts] = (m[ts][0], 0.0)
        _, f = compute_cross_section({"X": m}, T_ANCHOR)
        self.assertEqual(f, {})


# --------------------------------------------------------------- H2
class TestH2CompositeQuartiles(unittest.TestCase):

    def test_n8_composite_matches_independent_recomputation(self):
        syms = synth_1h(8, T_ANCHOR, 99)
        comp, factors = compute_cross_section(syms, T_ANCHOR)
        self.assertIsNotNone(comp)
        self.assertEqual(len(comp), 8)
        names = sorted(factors)
        expected = {s: 0.0 for s in names}
        for k in ("mom", "max", "turn"):
            vals = [factors[s][k] for s in names]
            mu = sum(vals) / len(vals)
            sd = st.stdev(vals)
            for s, v in zip(names, vals):
                expected[s] += (v - mu) / sd
        for s in names:
            self.assertAlmostEqual(comp[s], expected[s], places=9, msg=s)

    def test_n8_kk2_legs_disjoint(self):
        syms = synth_1h(8, T_ANCHOR, 99)
        comp, _f = compute_cross_section(syms, T_ANCHOR)
        longs, shorts = select_quartiles(comp)
        self.assertEqual(len(longs), 2)           # kk = int(8×0.25) = 2
        self.assertEqual(len(shorts), 2)
        self.assertFalse(set(longs) & set(shorts))
        # long kompozitleri short'ların ÜSTÜNDE
        self.assertTrue(all(comp[s] > comp[t]
                            for s in longs for t in shorts))

    def test_n4_cross_section_rejected(self):
        syms = synth_1h(4, T_ANCHOR, 5)
        comp, factors = compute_cross_section(syms, T_ANCHOR)
        self.assertIsNone(comp)                   # < MIN_CROSS_SECTION=5
        self.assertEqual(len(factors), 4)

    def test_quartile_deterministic_order(self):
        comp = {"A": 1.0, "B": 3.0, "C": 2.0, "D": 0.5, "E": -1.0,
                "F": 0.0, "G": 2.5, "H": -0.5}
        longs, shorts = select_quartiles(comp)
        # artan sıralamada son iki (sıra korunur) / ilk iki
        self.assertEqual(longs, ["G", "B"])
        self.assertEqual(shorts, ["E", "H"])


# --------------------------------------------------------------- H3
class TestH3WeekAnchorArithmetic(unittest.TestCase):

    def test_anchor_epoch_matches_prereg_oos_start(self):
        # 2026-12-23T00:00:00Z — forward değerlendirici OOS_START birebir
        expected = int(dt.datetime(2026, 12, 23, tzinfo=dt.timezone.utc)
                       .timestamp() * 1000)
        self.assertEqual(ANCHOR_EPOCH_MS, expected)

    def test_week_index_boundaries(self):
        self.assertEqual(week_index(ANCHOR_EPOCH_MS), 0)
        self.assertEqual(week_index(ANCHOR_EPOCH_MS + WEEK - 1), 0)
        self.assertEqual(week_index(ANCHOR_EPOCH_MS + WEEK), 1)
        self.assertEqual(week_index(ANCHOR_EPOCH_MS + 2 * WEEK), 2)

    def test_anchor_open(self):
        self.assertEqual(anchor_open_ms(0), ANCHOR_EPOCH_MS)
        self.assertEqual(anchor_open_ms(2), ANCHOR_EPOCH_MS + 2 * WEEK)
        # R=2 → tL = A (referans ilk kesit i=LOOK ile hizalı)
        self.assertEqual(anchor_open_ms(2) - LOOK_H * HOUR_MS,
                         ANCHOR_EPOCH_MS)

    def test_resolve_week_insufficient_history(self):
        # OPERATÖR KARARI 2026-12-24: MIN_WEEK=0 → yalnız A ÖNCESİ
        # (negatif hafta) geçersiz. A ile başlayan R=0 artık geçerli
        # (çapa kapanmışsa OK / ilk saatte ANCHOR_NOT_CLOSED).
        for now in (ANCHOR_EPOCH_MS - 1, ANCHOR_EPOCH_MS - WEEK):
            status, week, t = resolve_week(now)
            self.assertEqual(status, HYP031_STATUS_INSUFFICIENT_HISTORY)
            self.assertLess(week, 0)
            self.assertIsNone(t)
        # R=0 çapa kapanmış (A + 1h) → OK (MIN_WEEK=0 politikası)
        st, wk, ta = resolve_week(ANCHOR_EPOCH_MS + HOUR_MS)
        self.assertEqual((st, wk, ta), (HYP031_STATUS_OK, 0,
                                        ANCHOR_EPOCH_MS))

    def test_resolve_week_anchor_not_closed_then_ok(self):
        anchor = anchor_open_ms(2)
        status, week, t = resolve_week(anchor + 30 * 60_000)
        self.assertEqual(status, HYP031_STATUS_ANCHOR_NOT_CLOSED)
        self.assertEqual(week, 2)
        self.assertEqual(t, anchor)
        status, week, t = resolve_week(anchor + HOUR_MS)
        self.assertEqual(status, HYP031_STATUS_OK)
        self.assertEqual((week, t), (2, anchor))
        # sonraki haftanın ilk saati yine beklemede (PIT)
        status, _w, _t = resolve_week(anchor_open_ms(3) + 30 * 60_000)
        self.assertEqual(status, HYP031_STATUS_ANCHOR_NOT_CLOSED)


# --------------------------------------------------------------- H4/H5/H6
def _make_runner(tmp, *, now_ms, entry_source=ENTRY_SOURCE_HYP031):
    return BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                       log_dir=os.path.join(tmp, "log"),
                       entry_source=entry_source,
                       now_ms=lambda: now_ms)


def _fake_sizing(calls):
    def _size(s, d, gates, closes, sigma_bar, bar_ts_s, held_risk,
              held_series, account, budget_per, budget_total_consumed,
              hold_bars=None, sizing=None, confidence=None):
        # 2026-12-25 K3: _size_direction opsiyonel sizing/confidence
        # parametreleri aldı — fikstür yeni imzayla uyumlu. Çağrı kaydı
        # (s, d, hold_bars) biçimini KORUR; sizing/confidence imza uyumu
        # içindir (yeni K3 parametreleri — davranış iddiası burada YOK).
        calls.append((s, d, hold_bars))
        return {"ok": True, "reasons": [], "warnings": [], "capped_by": [],
                "stop_distance_pct": 2.0, "notional": 50.0,
                "qty": 0.5, "risk_usdt": 1.0}
    return _size


class _BrainArmBase(unittest.TestCase):
    """Ortak düzenek: 8 sembol, gerçek run_cycle, sahte ağ katmanı."""

    N = 8

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.syms = [f"S{k:02d}USDT" for k in range(self.N)]
        self.bars_1h = synth_1h(self.N, T_ANCHOR, 2024)
        # 4h replay motoru (sigma/boyutlama girdisi — legacy paylaşım)
        self.engine = H1SignalEngine(symbols=self.syms)
        t0 = (NOW // BAR - 220) * BAR
        self.klines_4h = {}
        self.bar_ts = {}
        rnd = random.Random(7)
        for s in self.syms:
            rows, p = [], 100.0
            for i in range(220):
                p *= 1.0 + rnd.uniform(-0.02, 0.02)
                rows.append((t0 + i * BAR, p, 1e7))
            self.klines_4h[s] = rows
            self.bar_ts[s] = [r[0] for r in rows]
            for (ts, c, qv) in rows:
                self.engine.end_bar(s, ts, c)
        self.sizing_calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def _patch_network(self, runner):
        runner._universe = lambda: (self.syms, None, None)
        tickers = {s: {"lastPrice": "100", "quoteVolume": "50000000"}
                   for s in self.syms}
        books = {s: {"bidPrice": "99.95", "askPrice": "100.05"}
                 for s in self.syms}
        premium = {s: {"markPrice": "100", "lastFundingRate": "0.0001",
                       "time": NOW - 1000} for s in self.syms}
        runner._market_snapshots = lambda: (tickers, books, premium)
        runner._klines_closed = lambda symbol, now_ms: \
            self.klines_4h[symbol]
        runner._klines_closed_1h = lambda symbol, now_ms: \
            self.bars_1h[symbol]
        runner._size_direction = _fake_sizing(self.sizing_calls)

    def _gates(self, now_ms=NOW):
        return {s: synth_gate(now_ms=now_ms) for s in self.syms}

    def _warm(self):
        return {s: True for s in self.syms}

    def _records_call(self, runner, cycle_id, now_ms, syms=None):
        return runner._hyp031_records(
            cycle_id, now_ms, syms or self.syms, self._gates(now_ms), {},
            self.engine, self._warm(), self.bar_ts, {}, {}, None, None,
            0.0)


class TestH4BrainArmEndToEnd(_BrainArmBase):

    def test_run_cycle_produces_quartile_records_only(self):
        runner = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(runner)
        try:
            summary = runner.run_cycle()
        finally:
            db_path = os.path.join(self.tmp.name, "brain.db")
            runner.db.close()
        f = summary["funnel"]
        # hafta sözleşmesi
        self.assertEqual(f["hyp031"]["status"], HYP031_STATUS_OK)
        self.assertEqual(f["hyp031"]["week"], 2)
        self.assertEqual(f["hyp031"]["anchor_open_ms"], T_ANCHOR)
        self.assertEqual(f["hyp031"]["cross_section_n"], self.N)
        self.assertEqual(len(f["hyp031"]["long_quartile"]), 2)
        self.assertEqual(len(f["hyp031"]["short_quartile"]), 2)
        # yalnız kartil üyeleri kayıt oldu (8 sembol × 2 yön legacy DEĞİL)
        self.assertEqual(f["records"], 4)
        self.assertEqual(f["candidates"], 4)
        self.assertEqual(f["long_candidates"], 2)
        self.assertEqual(f["short_candidates"], 2)
        self.assertEqual(summary["decision"], "CANDIDATE")
        # motor envanteri + skor üretimi sayımı
        self.assertEqual(f["strategy_engines"],
                         [MODEL_VERSION, HYP031_MODEL_ID])
        self.assertEqual(f["signal_scored_symbols"], 4)
        self.assertEqual(f["quality_computed_symbols"], 0)
        # kayıt sözleşmesi (DB'den — kalıcı biçim)
        con = sqlite3.connect(db_path)
        try:
            rows = con.execute(
                "SELECT record_json FROM prediction_records").fetchall()
        finally:
            con.close()
        self.assertEqual(len(rows), 4)
        recs = [json.loads(r[0]) for r in rows]
        for r in recs:
            self.assertEqual(r["source"], ENTRY_SOURCE_HYP031)
            self.assertEqual(r["model_version"], HYP031_MODEL_ID)
            self.assertEqual(r["regime"], HYP031_REGIME)
            self.assertIsNotNone(r["signal_score"])   # composite_z
            self.assertIsNone(r["expected_net_return_pct"])  # uydurma YOK
            self.assertEqual(r["expected_holding_hours"], float(HOLD_H))
            self.assertTrue(r["sizing"]["ok"])
            self.assertEqual(r["decision"], "CANDIDATE")
            # yön eşlemesi: long kartil +1, short kartil −1
            expected = (1 if r["symbol"] in f["hyp031"]["long_quartile"]
                        else -1)
            self.assertEqual(r["direction"], expected)
            self.assertIn(r["symbol"],
                          f["hyp031"]["long_quartile"]
                          + f["hyp031"]["short_quartile"])
        # maliyet modeli 168h tutma sözleşmesi (42×4h bar)
        self.assertTrue(self.sizing_calls)
        for (_s, _d, hb) in self.sizing_calls:
            self.assertAlmostEqual(hb, HOLD_H / 4.0)

        # global sıralama hyp031 dalı: composite_z azalan
        class _R:
            pass
        objs = []
        for r in recs:
            o = _R()
            o.__dict__.update(r)
            objs.append(o)
        ranked = global_ranking(objs)
        scores = [r.signal_score for r in ranked]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_exec_blocked_member_rejected_but_scored(self):
        # kartil üyesinin anlık görüntüsü düşük hacimli → execution engeli:
        # kayıt ÜRETİLİR (skor görünür) ama aday DEĞİL (P0-B sözleşmesi)
        comp, _factors = compute_cross_section(self.bars_1h, T_ANCHOR)
        longs, shorts = select_quartiles(comp)
        blocked_sym = (longs + shorts)[0]
        runner = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(runner)
        original = runner._market_snapshots

        def snapshots():
            tickers, books, premium = original()
            tickers = dict(tickers)
            tickers[blocked_sym] = {"lastPrice": "100",
                                    "quoteVolume": "1000"}
            return tickers, books, premium
        runner._market_snapshots = snapshots
        try:
            summary = runner.run_cycle()
        finally:
            db_path = os.path.join(self.tmp.name, "brain.db")
            runner.db.close()
        f = summary["funnel"]
        self.assertEqual(f["hyp031"]["status"], HYP031_STATUS_OK)
        self.assertEqual(f["records"], 4)          # kayıt üretildi
        con = sqlite3.connect(db_path)
        try:
            rows = con.execute(
                "SELECT record_json FROM prediction_records").fetchall()
        finally:
            con.close()
        recs = {json.loads(r[0])["symbol"]: json.loads(r[0]) for r in rows}
        self.assertEqual(recs[blocked_sym]["decision"], "REJECTED")
        self.assertTrue(any(x.startswith(BR_ILLIQUID_24H)
                            for x in recs[blocked_sym]["rejection_reasons"]))
        self.assertIn(blocked_sym, f["execution_blocked_by_reason"]
                      [BR_ILLIQUID_24H])
        # aday sayısı 3'e düştü (engelli üye aday DEĞİL)
        self.assertEqual(f["candidates"], 3)


class TestH5WeeklyCache(_BrainArmBase):

    def test_fetch_once_per_week_refetch_on_rollover(self):
        runner = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(runner)
        fetches = []

        def fetch_1h(symbol, now_ms):
            fetches.append(symbol)
            return self.bars_1h[symbol]
        runner._klines_closed_1h = fetch_1h
        try:
            r1, c1, i1 = self._records_call(runner, 1, NOW)
            self.assertEqual(len(fetches), self.N)      # soğuk: hepsi
            r2, c2, i2 = self._records_call(runner, 2, NOW + 3 * HOUR_MS)
            self.assertEqual(len(fetches), self.N)      # aynı hafta: YOK
            self.assertEqual(len(r2), len(r1))
            self.assertEqual(i2["long_quartile"], i1["long_quartile"])
            # hafta 3'e devir (çapa kapanmış) → yeniden fetch
            now3 = anchor_open_ms(3) + 2 * HOUR_MS
            r3, c3, i3 = self._records_call(runner, 3, now3)
            self.assertEqual(len(fetches), 2 * self.N)
            self.assertEqual(i3["week"], 3)
        finally:
            runner.db.close()

    def test_restart_refetches_idempotent(self):
        runner_a = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(runner_a)
        self._records_call(runner_a, 1, NOW)
        runner_a.db.close()
        runner_b = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(runner_b)
        fetches = []

        def fetch_1h(symbol, now_ms):
            fetches.append(symbol)
            return self.bars_1h[symbol]
        runner_b._klines_closed_1h = fetch_1h
        try:
            r, c, i = self._records_call(runner_b, 2, NOW)
            self.assertEqual(len(fetches), self.N)   # restart → yeniden
            self.assertEqual(len(r), 4)              # aynı kesit (idempotent)
        finally:
            runner_b.db.close()

    def test_klines_1h_pit_filter_and_weight(self):
        runner = _make_runner(self.tmp.name, now_ms=NOW)
        rows = []
        t0 = NOW - 3 * HOUR_MS
        for i in range(3):
            open_ts = t0 + i * HOUR_MS
            close_time = open_ts + HOUR_MS - 1
            rows.append([open_ts, "99", "101", "98", "100.5",
                         "123", close_time, "5000.0", "1", "0"])
        # son bar HENÜZ kapanmamış (close_time > now)
        rows.append([NOW, "99", "101", "98", "999.0", "1", NOW + HOUR_MS,
                     "7777.0", "1", "0"])
        weights = []

        def fake_get(path, params=None, weight=1):
            weights.append(weight)
            assert path == "/fapi/v1/klines" and params["interval"] == "1h" \
                and params["limit"] == KLINES_LIMIT_1H
            return rows
        runner._get = fake_get
        try:
            out = runner._klines_closed_1h("XUSDT", NOW)
        finally:
            runner.db.close()
        self.assertEqual(sorted(out), [t0, t0 + HOUR_MS, t0 + 2 * HOUR_MS])
        self.assertNotIn(NOW, out)                 # PIT: kapanmamış hariç
        self.assertEqual(out[t0], (100.5, 5000.0))
        # ağırlık sözleşmesi: _get'e W_KLINES_1H=5 geçirilir (limit 600
        # bandı) — RateScheduler.acquire gerçek _get içinde çağrıldığından
        # doğrudan gözlem noktası burasıdır
        self.assertEqual(weights, [5])
        self.assertEqual(W_KLINES_1H, 5)


class TestH6FailClosed(_BrainArmBase):

    def test_insufficient_history_no_records(self):
        # MIN_WEEK=0 (operatör kararı 2026-12-24): A ÖNCESİ zamanlar
        # INSUFFICIENT_HISTORY → aday ÜRETİLMEZ (fail-closed).
        now = ANCHOR_EPOCH_MS - 100 * HOUR_MS     # negatif hafta
        runner = _make_runner(self.tmp.name, now_ms=now)
        self._patch_network(runner)
        try:
            r, c, i = self._records_call(runner, 1, now)
            self.assertEqual(r, [])
            self.assertEqual(c, [])
            self.assertEqual(i["status"],
                             HYP031_STATUS_INSUFFICIENT_HISTORY)
            self.assertIn("note", i)
        finally:
            runner.db.close()

    def test_anchor_not_closed_waits(self):
        now = anchor_open_ms(2) + 30 * 60_000       # haftanın ilk saati
        runner = _make_runner(self.tmp.name, now_ms=now)
        self._patch_network(runner)
        fetches = []

        def fetch_1h(symbol, now_ms):
            fetches.append(symbol)
            return self.bars_1h[symbol]
        runner._klines_closed_1h = fetch_1h
        try:
            r, c, i = self._records_call(runner, 1, now)
            self.assertEqual(r, [])
            self.assertEqual(i["status"], HYP031_STATUS_ANCHOR_NOT_CLOSED)
            # fetch YAPILMAZ — önbellek kapanmamış çapayla zehirlenmez
            self.assertEqual(fetches, [])
        finally:
            runner.db.close()

    def test_small_cross_section_no_records(self):
        runner = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(runner)
        small_syms = sorted(self.bars_1h)[:3]
        small = {s: self.bars_1h[s] for s in small_syms}
        runner._klines_closed_1h = lambda symbol, now_ms: \
            small.get(symbol, {})
        try:
            r, c, i = self._records_call(runner, 1, NOW, syms=small_syms)
            self.assertEqual(r, [])
            self.assertEqual(i["cross_section_n"], 3)
            self.assertIn("note", i)
        finally:
            runner.db.close()


# --------------------------------------------------------------- H7
class TestH7EntrySourceContract(unittest.TestCase):

    def test_sources_registry(self):
        self.assertEqual(ENTRY_SOURCES, ("legacy", ENTRY_SOURCE_HYP031))
        self.assertEqual(validate_entry_source(ENTRY_SOURCE_HYP031),
                         ENTRY_SOURCE_HYP031)
        self.assertEqual(validate_entry_source("legacy"), "legacy")

    def test_v2_still_archived_rejected(self):
        with self.assertRaises(ValueError) as cm:
            validate_entry_source("v2")
        self.assertIn("ARŞİVE", str(cm.exception))

    def test_unknown_rejected(self):
        with self.assertRaises(ValueError):
            validate_entry_source("bogus")

    def test_brain_runner_validates_both_sides(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = BrainRunner(db_path=os.path.join(tmp, "b.db"),
                            log_dir=tmp, entry_source=ENTRY_SOURCE_HYP031,
                            now_ms=lambda: NOW)
            self.assertEqual(r.entry_source, ENTRY_SOURCE_HYP031)
            r.db.close()
            with self.assertRaises(ValueError):
                BrainRunner(db_path=os.path.join(tmp, "b2.db"),
                            log_dir=tmp, entry_source="v2",
                            now_ms=lambda: NOW)


# --------------------------------------------------------------- H8
SYM = "ETHUSDT"
SYM2 = "APTUSDT"
TICK_NOW = T0 + 100 * BAR


def hyp031_brain_record(symbol, direction, *, ts=TICK_NOW, price=100.0,
                        notional=80.0, ok=True,
                        source=ENTRY_SOURCE_HYP031, composite_z=1.5,
                        **extra):
    """HYP-031 kaynaklı beyin kaydı (PredictionRecord.to_dict biçimi)."""
    rec = {"symbol": symbol, "direction": direction, "ts": ts,
           "cycle_id": 7, "decision": "CANDIDATE", "regime": HYP031_REGIME,
           "signal_score": composite_z, "quality_threshold": None,
           "quality_pass": None, "calibrated_probability": None,
           "probability_is_calibrated": False,
           "expected_gross_return_pct": None,
           "expected_net_return_pct": None,
           "expected_transaction_costs_pct": 0.5,
           "funding_estimate_pct": None, "slippage_estimate_pct": None,
           "prediction_uncertainty_pct": None, "stop_distance_pct": 2.0,
           "expected_holding_bars": 42.0, "expected_holding_hours": 168.0,
           "rejection_reasons": [],
           "model_version": MODEL_VERSION, "calibration_domain": "HYP031",
           "price": price, "spread_pct": 0.02, "quote_volume_24h": 9e7,
           "last_funding_rate": 0.0001, "momentum": 0.05, "mom_t": None,
           "sigma_bar": 0.01,
           "sizing": {"ok": ok, "reasons": [], "warnings": [],
                      "capped_by": [], "stop_distance_pct": 2.0,
                      "notional": notional if ok else None,
                      "qty": (notional / price) if ok else None,
                      "risk_usdt": notional * 0.02 if ok else None},
           "source": source}
    rec.update(extra)
    return rec


class H8LiveBase(unittest.TestCase):
    """FakeExchange + sentetik BRAIN_DB + entry_source=hyp031 canary."""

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

    def _make(self, records, *, entry_source=ENTRY_SOURCE_HYP031):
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
            brain_source=brain, entry_source=entry_source)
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


class TestH8SourceGuardAndOrdering(H8LiveBase):

    def test_legacy_source_candidate_blocked_no_order(self):
        lc = self._make([hyp031_brain_record(
            SYM, 1, source=ENTRY_SOURCE_LEGACY)])
        out = self._tick()
        logs = self._orders_log()
        # guard olayı
        mism = [r for r in logs if r["kind"] == "ENTRY_SOURCE_MISMATCH"]
        self.assertEqual(len(mism), 1)
        self.assertEqual(mism[0]["record_source"], ENTRY_SOURCE_LEGACY)
        self.assertEqual(mism[0]["expected_entry_source"],
                         ENTRY_SOURCE_HYP031)
        self.assertEqual(mism[0]["action"], "RETRYABLE_BLOCK")
        # emir GÖNDERİLMEDİ
        self.assertFalse([r for r in logs
                          if r.get("kind") == "LIVE_ENTRY_ATTEMPT"])
        self.assertFalse([r for r in logs
                          if r.get("kind") == "BRAIN_DECISION"])
        self.assertEqual(out, [])
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        # tick görünürlüğü + aday zincirden çıkarıldı
        self.assertTrue(lc._last_brain_tick["entry_source_mismatched"])
        self.assertEqual(lc._last_brain_tick["candidates_seen"], 1)

    def test_valid_hyp031_candidate_enters_chain_with_audit_fields(self):
        self._make([hyp031_brain_record(SYM, 1, composite_z=1.5)])
        out = self._tick()
        self.assertNotEqual(out, [])
        logs = self._orders_log()
        atts = [r for r in logs if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertTrue(atts)
        self.assertEqual(atts[0]["entry_source"], ENTRY_SOURCE_HYP031)
        self.assertNotEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        # guard olayı YOK (doğru kaynaklı)
        self.assertFalse([r for r in logs
                          if r["kind"] == "ENTRY_SOURCE_MISMATCH"])

    def test_brain_decision_audit_fields(self):
        # geçerli kaynak + geçersiz boyutlandırma → BLOCKED yolu
        self._make([hyp031_brain_record(SYM, 1, ok=False, notional=0)])
        self._tick()
        logs = self._orders_log()
        bds = [r for r in logs if r.get("kind") == "BRAIN_DECISION"]
        self.assertTrue(bds)
        self.assertEqual(bds[0]["entry_source"], ENTRY_SOURCE_HYP031)
        self.assertEqual(bds[0]["record_source"], ENTRY_SOURCE_HYP031)
        self.assertEqual(bds[0]["result"], "BLOCKED")

    def test_ordering_by_composite_z_descending(self):
        # iki aday: yüksek kompozit önce değerlendirilir (bütçe 1/döngü —
        # düşük kompozitli CYCLE_ENTRY_BUDGET_SPENT görür). İşleniş sırası
        # kanıtı: tick evaluated listesi + dolduran pozisyon
        self._make([hyp031_brain_record(SYM, 1, composite_z=0.5),
                    hyp031_brain_record(SYM2, 1, composite_z=2.5)])
        self._tick()
        ev = self.lc._last_brain_tick["evaluated"]
        self.assertEqual([e["symbol"] for e in ev], [SYM2, SYM])
        self.assertEqual([e["result"] for e in ev],
                         ["FILLED", "CYCLE_ENTRY_BUDGET_SPENT"])
        self.assertNotEqual(self.ex.positions[SYM2]["positionAmt"], 0.0)
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        # emir yalnız yüksek kompozitliye gitti
        atts = [r for r in self._orders_log()
                if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertEqual([r["symbol"] for r in atts], [SYM2])

    def test_construction_contract(self):
        # bilinmeyen → ValueError; arşivlenmiş "v2" → ValueError
        with self.assertRaises(ValueError):
            make_canary(self.tmp.name, self.ex,
                        entry_policy=cq.ENTRY_POLICY_QUALITY,
                        symbols=self.syms,
                        signal_source=SIGNAL_SOURCE_BRAIN,
                        brain_source=BrainDecisionSource(
                            db_path=self.brain_path),
                        entry_source="bilinmeyen")
        with self.assertRaises(ValueError):
            make_canary(self.tmp.name, self.ex,
                        entry_policy=cq.ENTRY_POLICY_QUALITY,
                        symbols=self.syms,
                        signal_source=SIGNAL_SOURCE_BRAIN,
                        brain_source=BrainDecisionSource(
                            db_path=self.brain_path),
                        entry_source="v2")


class TestH9ExitContract(H8LiveBase):
    """H9 — HYP-031 arm'inde çıkış sözleşmesi (2026-12-24 mimari düzeltme):

    (a) legacy H1 hedef-flip çıkışı arm'de KAPALI (yanlış erken çıkış yok),
    (b) holding_H=168h tutma çıkışı: süre dolunca reduce-only çıkış."""

    def _pos_id(self, sym):
        rows = [p for p in self.lc.rm.open_positions()
                if p["symbol"] == sym]
        return rows[0]["pos_id"] if rows else None

    def test_legacy_quality_flip_exit_is_disabled_for_hyp031(self):
        # pozisyon aç; legacy motor yönü ters olsa bile _quality_target_exits
        # hyp031 arm'inde HİÇBİR çıkış tetiklemez
        self._make([hyp031_brain_record(SYM, 1, composite_z=1.5)])
        self._tick()
        pos_id = self._pos_id(SYM)
        self.assertIsNotNone(pos_id)
        # legacy motor yönünü pozisyonun TERSİNE zorla (-1), sonra doğrudan
        # _quality_target_exits çağır — arm guard'ı çıkışı engellemeli
        self.lc.engine._state(SYM)["dir"] = -1
        before = {p["pos_id"]: p["status"]
                  for p in self.lc.rm.open_positions()}
        self.lc._quality_target_exits(self.clock())
        after = {p["pos_id"]: p["status"]
                 for p in self.lc.rm.open_positions()}
        self.assertEqual(before, after)
        logs = [r for r in self._orders_log()
                if r.get("kind") == "QUALITY_REVERSAL_EXIT"]
        self.assertEqual(logs, [])

    def test_holding_expiry_triggers_exit_after_168h(self):
        # pozisyon aç (entry_ts = T0 civarı), saati 168h ileri al → çıkış
        self._make([hyp031_brain_record(SYM, 1, composite_z=1.5)])
        self._tick()
        pos_id = self._pos_id(SYM)
        self.assertIsNotNone(pos_id)
        pos = [p for p in self.lc.rm.open_positions()
               if p["pos_id"] == pos_id][0]
        # 168h dolmadan: tutma çıkışı tetiklenmez
        self.lc._hyp031_holding_exits(int(pos["entry_ts"]) + 168 * 3600 * 1000 - 1)
        logs = [r for r in self._orders_log()
                if r.get("kind") == "HYP031_HOLDING_EXIT"]
        self.assertEqual(logs, [])
        # 168h dolunca: çıkış tetiklenir (reduce-only; HYP031_HOLDING_EXIT)
        now_after = int(pos["entry_ts"]) + 168 * 3600 * 1000
        self.lc._hyp031_holding_exits(now_after)
        logs = [r for r in self._orders_log()
                if r.get("kind") == "HYP031_HOLDING_EXIT"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["symbol"], SYM)
        self.assertEqual(logs[0]["hold_ms"], 168 * 3600 * 1000)
        self.assertGreaterEqual(logs[0]["elapsed_ms"], logs[0]["hold_ms"])


# --------------------------------------------------------------- H10
# HAFTA SLOTU (2026-12-24 mimari düzeltme): haftalık kesitsel strateji +
# 4h döngü decision_id'leri → SL sonrası AYNI hafta churn. Testler GERÇEK
# hafta zaman damgaları ister (T0 = Aralık 2024, ANCHOR'dan önce →
# resolve_week INSUFFICIENT_HISTORY dönerdi; H8'in TICK_NOW'u bunun için
# etkisizdi). Grant TTL (400 gün) saat atlamasında aşılır → her atlamadan
# sonra yenilenir.
WK2_NOW = anchor_open_ms(2) + 100 * HOUR_MS      # hafta 2 içi güvenli an
WK2_NEXT = WK2_NOW + BAR + 60 * 1000             # hâlâ hafta 2 (~104. saat)
WK3_NOW = anchor_open_ms(3) + 5 * HOUR_MS        # hafta 3 başı


class H10LiveBase(H8LiveBase):
    """Hafta slotu tabanı — döngüler saat atlamasıyla ilerler."""

    def _cycle(self, records, cycle_ts):
        brain_fixture_db(self.brain_path, [{
            "cycle_id": 7, "ts": cycle_ts, "decision": "CANDIDATE",
            "model_version": MODEL_VERSION, "universe_eligible": 519,
            "market_data_covered": 519, "liquid": 152, "history_warm": 152,
            "scored": 152, "records": records}])

    def _make(self, records, *, entry_source=ENTRY_SOURCE_HYP031):
        self._cycle(records, WK2_NOW)
        brain = BrainDecisionSource(
            db_path=self.brain_path, expected_model_version=MODEL_VERSION,
            now_ms=lambda: self.clock())
        self.lc = make_canary(
            self.tmp.name, self.ex, entry_policy=cq.ENTRY_POLICY_QUALITY,
            symbols=self.syms, signal_source=SIGNAL_SOURCE_BRAIN,
            brain_source=brain, entry_source=entry_source)
        prime(self.lc)
        self.lc._set_state("brain_exit_policy", "RISK_ONLY")
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        set_direction_enabled(self.lc.db_path, -1, True, "t", "test")
        return self.lc

    def _tick_at(self, ts):
        if self.clock() < ts:
            self.clock.advance(ts - self.clock())
        grant_entry_auth(self.lc)      # saat atlaması TTL'i aşar → yenile
        for s in list(self.ex.mark_ts):
            self.ex.mark_ts[s] = self.clock()
        self.ex.book_ticker_time = {}
        for r in self.ex.premium_index():
            self.lc.rm.update_mark(r["symbol"], float(r["markPrice"]),
                                   int(r["time"]))
        return self.lc.strategy_tick(now_ms=self.clock())

    def _close(self, sym, exit_px=100.0):
        """SL çıkışı simülasyonu: defter kapanışı + borsa flat + koruma
        emirleri gitti (dolmuş stop açık listede görünmez)."""
        rows = [p for p in self.lc.rm.open_positions() if p["symbol"] == sym]
        self.assertTrue(rows)
        self.ex.positions[sym]["positionAmt"] = 0.0
        self.lc.rm.close_position(rows[0]["pos_id"], exit_px, self.clock(),
                                  exit_comm=0.05)
        self.ex.algos = {k: v for k, v in self.ex.algos.items()
                         if v["symbol"] != sym}
        try:
            self.lc.recover_pending_protection_cleanups(self.clock())
        except Exception:
            pass                        # temizlik en iyi çaba — iddia değil


class TestH10WeekSlot(H10LiveBase):
    """H10 — (a) aynı hafta yeniden giriş RED, (b) hafta devri slotu
    yeniler, (c) BLOCKED aday slot TÜKETMEZ, (d) slot yön ayrımı yapmaz,
    (e) startup geri dolgusu fix-öncesi pozisyonu kapsar."""

    def test_same_week_reentry_after_exit_is_skipped(self):
        # hafta 2: giriş → SL çıkışı → yeni döngü AYNI haftada: churn
        # senaryosunun ta kendisi (fix öncesi yeniden girerdi)
        self._make([hyp031_brain_record(SYM, 1, ts=WK2_NOW,
                                        composite_z=1.5)])
        self._tick_at(WK2_NOW)
        self.assertNotEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self._close(SYM)
        # yeni döngü: yeni decision_id (aynı sembol, aynı hafta)
        self._cycle([hyp031_brain_record(SYM, 1, ts=WK2_NEXT,
                                         composite_z=1.5)], WK2_NEXT)
        self._tick_at(WK2_NEXT)
        # yeniden giriş YOK
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        logs = self._orders_log()
        skips = [r for r in logs if r.get("kind") == "HYP031_WEEK_SLOT_SKIP"]
        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0]["symbol"], SYM)
        self.assertEqual(skips[0]["week"], 2)
        self.assertEqual(skips[0]["action"], "RETRYABLE_BLOCK")
        # yalnız İLK döngüde emir gönderildi
        atts = [r for r in logs if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertEqual([a["symbol"] for a in atts], [SYM])
        # tick görünürlüğü
        skipped = self.lc._last_brain_tick.get("hyp031_week_slot_skipped")
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["symbol"], SYM)
        self.assertEqual(skipped[0]["week"], 2)

    def test_week_rollover_renews_slot(self):
        # hafta 2 girişi → çıkış → hafta 3 döngüsü: YENİ slot → giriş
        self._make([hyp031_brain_record(SYM, 1, ts=WK2_NOW,
                                        composite_z=1.5)])
        self._tick_at(WK2_NOW)
        self._close(SYM)
        self._cycle([hyp031_brain_record(SYM, 1, ts=WK3_NOW,
                                         composite_z=1.5)], WK3_NOW)
        self._tick_at(WK3_NOW)
        self.assertNotEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        logs = self._orders_log()
        atts = [r for r in logs if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertEqual([a["symbol"] for a in atts], [SYM, SYM])
        self.assertFalse([r for r in logs
                          if r.get("kind") == "HYP031_WEEK_SLOT_SKIP"])

    def test_blocked_candidate_does_not_consume_slot(self):
        # geçersiz boyutlandırma → BLOCKED (emir YOK) → slot tükenMEZ;
        # sonraki döngüde geçerli aday KARTİL SIRASINA göre girer
        self._make([hyp031_brain_record(SYM, 1, ts=WK2_NOW, ok=False,
                                        notional=0)])
        self._tick_at(WK2_NOW)
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertFalse(self.lc._hyp031_week_slot_consumed(2, SYM))
        self._cycle([hyp031_brain_record(SYM, 1, ts=WK2_NEXT,
                                         composite_z=1.5)], WK2_NEXT)
        self._tick_at(WK2_NEXT)
        self.assertNotEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertTrue(self.lc._hyp031_week_slot_consumed(2, SYM))

    def test_slot_locks_both_directions(self):
        # long gir → çık → aynı hafta SHORT adayı da RED: kartil bacağı
        # sembol-başına haftada TEK (yön anahtara KASITLI dahil değil)
        self._make([hyp031_brain_record(SYM, 1, ts=WK2_NOW,
                                        composite_z=1.5)])
        self._tick_at(WK2_NOW)
        self._close(SYM)
        self._cycle([hyp031_brain_record(SYM, -1, ts=WK2_NEXT,
                                         composite_z=-1.5)], WK2_NEXT)
        self._tick_at(WK2_NEXT)
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        skips = [r for r in self._orders_log()
                 if r.get("kind") == "HYP031_WEEK_SLOT_SKIP"]
        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0]["direction"], -1)
        self.assertEqual(skips[0]["week"], 2)

    def test_startup_backfill_covers_prefix_position(self):
        # DEPLOY senaryosu: fix ÖNCESİ açılmış pozisyonun slot kaydı yok.
        # Slot satırını sil (pre-fix durumu) → yeni süreç (restart) prime'ında
        # startup_reconcile geri dolgusu yazmalı; sonra churn kapalı kalmalı.
        self._make([hyp031_brain_record(SYM, 1, ts=WK2_NOW,
                                        composite_z=1.5)])
        self._tick_at(WK2_NOW)
        self.assertTrue(self.lc._hyp031_week_slot_consumed(2, SYM))
        key = self.lc._hyp031_week_slot_key(2, SYM)
        self.lc._db_execute("DELETE FROM live_state WHERE key=?", (key,))
        self.lc._db_commit()
        self.assertFalse(self.lc._hyp031_week_slot_consumed(2, SYM))
        # restart: aynı dizin/DB üzerinde YENİ süreç (saat hafta 2'de)
        self.lc.stop()
        self.lc = None
        self._cycle([hyp031_brain_record(SYM, 1, ts=WK2_NOW,
                                         composite_z=1.5)], WK2_NOW)
        brain = BrainDecisionSource(
            db_path=self.brain_path, expected_model_version=MODEL_VERSION,
            now_ms=lambda: self.clock())
        self.lc = make_canary(
            self.tmp.name, self.ex, entry_policy=cq.ENTRY_POLICY_QUALITY,
            symbols=self.syms, signal_source=SIGNAL_SOURCE_BRAIN,
            brain_source=brain, entry_source=ENTRY_SOURCE_HYP031)
        prime(self.lc)
        # geri dolgu: açık pozisyonun haftası için slot YAZILDI
        self.assertTrue(self.lc._hyp031_week_slot_consumed(2, SYM))
        # davranışsal kanıt: çık → aynı hafta yeni döngü → yeniden giriş YOK
        self._close(SYM)
        self._cycle([hyp031_brain_record(SYM, 1, ts=WK2_NEXT,
                                         composite_z=1.5)], WK2_NEXT)
        self._tick_at(WK2_NEXT)
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        skips = [r for r in self._orders_log()
                 if r.get("kind") == "HYP031_WEEK_SLOT_SKIP"]
        self.assertEqual(len(skips), 1)


if __name__ == "__main__":
    unittest.main()
