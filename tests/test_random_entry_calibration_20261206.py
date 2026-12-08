"""RANDOM-ENTRY HARNESS KALİBRASYONU (2026-12-06) — Talimat B §7.

Yalnızca İKİ kalibrasyon testi (Test A null-FPR, Test B güç) + bunların
 dayandığı bileşenlerin DAR deterministik nirengileri (denklik/eşleştirme
/determinizm). Üretim dosyaları (brain_replay.py / canary_brain.py /
canary_live.py) DEĞİŞTİRİLMEZ — yalnız çağrılır. Ağ YOK; canlı DB YOK;
emir YOK. Bütün veri sentetik/deterministik.

ÖN-KAYITLI PARAMETRELER (sonuçlardan ÖNCE sabitlendi — §7):
  Test A — null hipotez FPR (avantajsız sentetik sinyal):
    H0: işlem başına net getiri = −COST + N(0, SIGMA)
      N_TRADES=12      (Görev C V0 gerçek işlem sayısı düzeyi)
      N_VARIANTS=4     (aile: V0-V3; varyantlar bağımsız — H0 null)
      SIGMA=16.737 %   (Görev C pilot σ'sı — senaryo sabiti)
      COST=0.323 %     (Görev C ölçülmüş senaryo maliyet medyanı)
      COST_UPPER=1.5×COST (yalnız BU TESTİN kapı parametresi)
      ALPHA=0.05, K_FAMILIES=400, BOOTSTRAP_REPLICATES=2000,
      RW_REPLICATES=1000, SEED=20261206
    Kapı (Görev C protokol biçimi): REDDET ⇔ LCB_net>0 VE LCB_brut>
      maliyet üst sınırı; LCB = bootstrap_ci_mean(...)'in
      lcb_one_sided'i (5. persentil — üretim kapısı aynı anahtarı
      kullanır); brut_i = net_i + COST (ayrı bootstrap koşusu — Görev C
      ile aynı biçim).
    Kabul: hipotez-düzeyi FPR ∈ [0.020, 0.085]; aile-düzeyi
      (Romano-Wolf stepdown) FWER ∈ [0.020, 0.085]. Beklenen ≈ 0.04-0.05.
  Test B — bilinen avantajda güç:
    H1: net = +MU_INJ + N(0, SIGMA); MU_INJ=5.0 %/işlem, N_TRADES=100,
      K=200, kapı: LCB_net>0 (birincil kapı), hedef güç ≥ 0.80 (§8
      Z_BETA=0.8416 ile tutarlı), SEED=20261207. Kuramsal güç ≈ 0.91.
  Ayna nirengisi (motor muhasebesi): 20 sim; market tohumu 7000+i, plan
    tohumu 8000+i; kabul: n_kapalı ≥ 80; |ort brüt %| ≤ 2.0;
    ort maliyet % ∈ [0.15, 0.50] (beklenen ≈ 0.20-0.25).

§7 KURALI: bu dosya BİR KEZ koşulur. FAIL'de DUR — otomatik düzeltme /
yeniden test döngüsü YOK. Sonuçlar strateji performans kanıtı DEĞİLDİR
(yalnız istatistiksel mekanizma kalibrasyonu).
"""
import math
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brain_replay import (BAR_MS, DAY_MS, HistoricalMarketData,  # noqa: E402
                          LIQ_MIN_DAILY_OBS, LIQ_WINDOW_DAYS)
from canary_intelligence.bootstrap import bootstrap_ci_mean  # noqa: E402
from canary_intelligence.multiple_testing import romano_wolf  # noqa: E402
from canary_intelligence.stats_core import mean, sd  # noqa: E402
from canary_research.random_entry import (IncrementalLiquidityIndex,  # noqa: E402
                                          MatchedPoolBuilder,
                                          RandomEntryHarness,
                                          RandomScheduleBuilder)
from canary_research.random_entry.schedule import sigma_quartile  # noqa: E402

# UTC-gün hizalı taban (DAY_MS ∈ BAR_MS katları — ızgaraya uyar)
DAY0 = 86_400_000 * 20600
N_BARS = 560                       # 410 warm-up + 150 karar barı
SYMS = ("ALPHAUSDT", "BETAUSDT", "GAMMAUSDT",
        "DELTAUSDT", "EPSUSDT", "ZETAUSDT")
ATTEMPT_NOTIONAL = 30.0            # 2×30=60 < MAX_TOTAL_NOTIONAL=100


def _bar(close, qv, high, low, open_):
    """Sözleşme satırı [close, base_vol, QUOTE_vol, high, low, open]."""
    return [close, 1.0, qv, high, low, open_]


def _make_market(seed, n_bars=N_BARS, syms=SYMS, bar_vol=0.01,
                 qv_per_bar=5_000_000.0):
    """Kesintisiz tekdüze ızgaralı sentetik piyasa — simetrik rastgele
    yürüyüş. OHLC doğrulamasını geçer (low ≤ close/open ≤ high);
    mark = kontrat [high, low, open] üçlüsü (m_lo ≤ m_op ≤ m_hi)."""
    rng = random.Random(seed)
    grid = [DAY0 + i * BAR_MS for i in range(n_bars)]
    data, mark = {}, {}
    for k, s in enumerate(syms):
        px = 40.0 * (1.0 + 0.35 * k) * (1.0 + 0.05 * rng.random())
        m, mk = {}, {}
        for ts in grid:
            open_ = px
            px = open_ * math.exp(rng.gauss(0.0, bar_vol))
            close = px
            hi = max(open_, close) * (1.0 + abs(rng.gauss(0.0, 0.0015)))
            lo = min(open_, close) * (1.0 - abs(rng.gauss(0.0, 0.0015)))
            m[str(ts)] = _bar(round(close, 8), qv_per_bar,
                              round(hi, 8), round(lo, 8), round(open_, 8))
            mk[str(ts)] = [round(hi, 8), round(lo, 8), round(open_, 8)]
        data[s], mark[s] = m, mk
    return HistoricalMarketData(data, mark_data=mark)


def _make_attempts(n_bars=N_BARS, start=410, every=3,
                   notional=ATTEMPT_NOTIONAL):
    """Görev C girişimlerinin YAPISAL kalıbı: her 3. barda 1 girişim."""
    out = []
    for i in range(start, n_bars, every):
        out.append({"bar_ts": DAY0 + i * BAR_MS, "rank": 1,
                    "notional": notional, "symbol": SYMS[i % len(SYMS)]})
    return out


# ----------------------------------------------------------------------------
# (1) IncrementalLiquidityIndex ≡ HistoricalMarketData.liquidity_point_in_time
#     (matched_pool.py docstring sözleşmesi; İNCELEME P2-A semantiği dahil)
# ----------------------------------------------------------------------------
class LiquidityIndexEquivalenceTests(unittest.TestCase):
    """Artımlı indeks, üretim ölçümüyle BİREBİR aynı dict döndürmeli.

    HistoricalMarketData ızgarası KESİNTİSİZ ister → kısmi günler yalnız
    koşunun BAŞında (geç başlayan barlar) veya SONUNda (erken biten
    barlar) olabilir; orta-delik veri kurucuda ValueError olur (uydurma
    YOK — üretim davranışı)."""

    @staticmethod
    def _run_data(start_offset, n_days, qv_of_day, end_offset=6):
        """start_offset..5 barlarıyla başlayan, n_days tam gün süren,
        son günü end_offset barda biten kesintisiz koşu."""
        m = {}
        close = 100.0
        d = 0
        # baş günü (kısmi): ofset start_offset..5
        for k in range(start_offset, 6):
            ts = DAY0 + d * DAY_MS + k * BAR_MS
            close *= 1.01
            m[str(ts)] = _bar(round(close, 8), qv_of_day(0) / 6.0,
                              round(close * 1.001, 8),
                              round(close * 0.999, 8), round(close, 8))
        for d in range(1, n_days):
            for k in range(6):
                ts = DAY0 + d * DAY_MS + k * BAR_MS
                close *= 1.01
                m[str(ts)] = _bar(round(close, 8), qv_of_day(d) / 6.0,
                                  round(close * 1.001, 8),
                                  round(close * 0.999, 8), round(close, 8))
        # son gün (kısmi): ofset 0..end_offset-1
        for k in range(end_offset):
            ts = DAY0 + n_days * DAY_MS + k * BAR_MS
            close *= 1.01
            m[str(ts)] = _bar(round(close, 8), qv_of_day(n_days) / 6.0,
                              round(close * 1.001, 8),
                              round(close * 0.999, 8), round(close, 8))
        return m

    def test_equivalence_sweep_all_symbols_and_phases(self):
        # üç yapı: tam koşu / geç başlayan (önde kısmi gün) / erken biten
        # (arkada kısmi gün) + hiç verisi olmayan sembol (None ≡ None)
        def qv(d):                      # gün toplamı qv
            return (1.0 + (d % 7)) * 6_000_000.0
        data = {
            "HHHUSDT": self._run_data(0, 45, qv, end_offset=6),
            "IIIUSDT": self._run_data(3, 44, qv, end_offset=6),
            "JJJUSDT": self._run_data(0, 44, qv, end_offset=3),
        }
        hmd = HistoricalMarketData(data)
        idx = IncrementalLiquidityIndex(hmd)
        checked = n_obs30 = n_obs_ge7 = 0
        span = 48 * DAY_MS
        for s in list(data) + ["KKKUSDT"]:
            for step in range(0, span, BAR_MS // 2):
                now = DAY0 + step + 60_000
                a = idx.query(s, now)
                b = hmd.liquidity_point_in_time(s, now)
                self.assertEqual(a, b, f"{s}@{now}: indeks ≠ üretim")
                checked += 1
                if b is not None and b["n_obs"] >= LIQ_MIN_DAILY_OBS:
                    n_obs_ge7 += 1
                if b is not None and b["n_obs"] == LIQ_WINDOW_DAYS:
                    n_obs30 += 1
        # boş geçme (vaküum test) koruması: anlamlı durumlar gerçekten
        # örneklendi — hem dolu pencere hem fail-closed bölge görüldü
        # (n_obs=30 yalnız gün-tamamlama anlarında görünür — P2-A kısmi
        # gün yuvası gün içinde n_obs'u 29'a düşürür)
        self.assertGreater(checked, 2000)
        self.assertGreater(n_obs30, 50)
        self.assertGreater(n_obs_ge7, n_obs30)

    def test_leading_partial_day_boundary(self):
        # İlk barı ofset 3'te açılan sembol: o bar KAPANMADAN önce gün
        # sözlüğünde YOK (üretim: ts+BAR_MS-1<=now); kapandıktan sonra
        # pencere yuvası İŞGAL EDER ama tam gün SAYILMAZ (n_obs=0);
        # ilk TAM gün kapanınca n_obs=1.
        def qv(d):
            return 6_000_000.0
        data = {"MMMUSDT": self._run_data(3, 3, qv, end_offset=6)}
        hmd = HistoricalMarketData(data)
        idx = IncrementalLiquidityIndex(hmd)
        first_ts = DAY0 + 3 * BAR_MS
        before = first_ts + BAR_MS - 2          # ilk bar kapanmadan 1ms
        at_close = first_ts + BAR_MS - 1 + 1    # ilk bar kapandı
        after_full_day1 = DAY0 + 2 * DAY_MS - 1 + 1  # gün 1 tamamlandı
        for now in (before, at_close, after_full_day1):
            self.assertEqual(idx.query("MMMUSDT", now),
                             hmd.liquidity_point_in_time("MMMUSDT", now))
        liq = hmd.liquidity_point_in_time("MMMUSDT", before)
        self.assertEqual(liq["n_obs"], 0)
        self.assertIsNone(liq["median_daily_qv"])
        liq = hmd.liquidity_point_in_time("MMMUSDT", at_close)
        self.assertEqual(liq["n_obs"], 0)       # kısmi gün sayılmaz
        liq = hmd.liquidity_point_in_time("MMMUSDT", after_full_day1)
        self.assertEqual(liq["n_obs"], 1)

    def test_trailing_partial_day_occupies_window_slot(self):
        # P2-A paritesi: 35 tam gün + son günün ilk 3 barı kapanmış →
        # pencere = son 30 gün-kovası (kısmi gün DAHİL) → tam gün sayısı
        # 29 (gün 5 pencereden düşer). Üretim ile indeks aynı sonucu
        # vermeli VE beklenen sayı 29 olmalı.
        def qv(d):
            return (1.0 + d) * 1_000_000.0
        data = {"NNNUSDT": self._run_data(0, 35, qv, end_offset=3)}
        hmd = HistoricalMarketData(data)
        idx = IncrementalLiquidityIndex(hmd)
        now = DAY0 + 35 * DAY_MS + 3 * BAR_MS - 1 + 1  # son bar kapandı
        self.assertEqual(idx.query("NNNUSDT", now),
                         hmd.liquidity_point_in_time("NNNUSDT", now))
        liq = hmd.liquidity_point_in_time("NNNUSDT", now)
        self.assertEqual(liq["n_obs"], 29)
        # pencere gün 6..35; tam günler 6..34 → qv 7e6..35e6 medyanı
        self.assertAlmostEqual(liq["median_daily_qv"], 21_000_000.0,
                               places=4)


# ----------------------------------------------------------------------------
# (2) eşleştirilmiş rastgele plan — determinizm + eşleştirme özellikleri
# ----------------------------------------------------------------------------
class SchedulePropertyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = _make_market(1234)
        cls.pools = MatchedPoolBuilder(cls.data).build(410, N_BARS)
        cls.attempts = _make_attempts()

    def test_pool_all_symbols_liquid(self):
        for bar_ts, pool in self.pools.items():
            self.assertEqual(pool["n_pool"], len(SYMS))
            self.assertGreaterEqual(pool["n_pool"], 4)

    def test_determinism_same_seed(self):
        s1, st1 = RandomScheduleBuilder(self.pools, self.attempts,
                                        seed=777).build()
        s2, st2 = RandomScheduleBuilder(self.pools, self.attempts,
                                        seed=777).build()
        self.assertEqual(st1, st2)
        self.assertEqual(sorted(s1), sorted(s2))
        for now in s1:
            self.assertEqual([d.decision_id for d in s1[now]],
                             [d.decision_id for d in s2[now]])
            self.assertEqual([d.stop_distance_pct for d in s1[now]],
                             [d.stop_distance_pct for d in s2[now]])

    def test_different_seed_differs(self):
        s1, _ = RandomScheduleBuilder(self.pools, self.attempts,
                                      seed=777).build()
        s3, _ = RandomScheduleBuilder(self.pools, self.attempts,
                                      seed=778).build()
        ids1 = sorted(d.decision_id for decs in s1.values() for d in decs)
        ids3 = sorted(d.decision_id for decs in s3.values() for d in decs)
        self.assertNotEqual(ids1, ids3)

    def test_matching_properties(self):
        sched, stats = RandomScheduleBuilder(self.pools, self.attempts,
                                             seed=777).build()
        self.assertEqual(stats["attempts"], len(self.attempts))
        self.assertEqual(stats["no_pool"], 0)
        self.assertEqual(stats["bucket_empty_fallback"], 0)
        self.assertEqual(stats["capped_by_pool_size"], 0)
        self.assertEqual(stats["scheduled"], len(self.attempts))
        att_by_bar = {a["bar_ts"]: a for a in self.attempts}
        # zaman kümelemesi: plan barları ≡ girişim barları (birebir)
        planned_bars = sorted(decs[0].decision_bar_open_ts
                              for decs in sched.values())
        self.assertEqual(planned_bars,
                         sorted(a["bar_ts"] for a in self.attempts))
        ids = set()
        for now, decs in sched.items():
            self.assertEqual(len(decs), 1)     # bar başına 1 girişim
            for d in decs:
                bar_ts = d.decision_bar_open_ts
                pool = self.pools[bar_ts]
                a = att_by_bar[bar_ts]
                self.assertIn(bar_ts, att_by_bar)
                self.assertIn(d.symbol, pool["sigma"])   # likidite havuzu
                # volatilite rejimi: çekilen sembolün çeyreği = girişim
                # sembolünün çeyreği (aynı ölçüm, rank-tabanlı)
                self.assertEqual(sigma_quartile(pool, d.symbol),
                                 sigma_quartile(pool, a["symbol"]))
                # boyut: girişim notional'ı birebir taşınır
                self.assertEqual(d.suggested_notional, ATTEMPT_NOTIONAL)
                self.assertAlmostEqual(
                    d.suggested_quantity,
                    ATTEMPT_NOTIONAL / pool["close"][d.symbol], places=9)
                # stop: çekilen sembolün KENDİ sigma_bar'ından (2×σ)
                self.assertAlmostEqual(
                    d.stop_distance_pct,
                    2.0 * pool["sigma"][d.symbol] * 100.0, places=9)
                self.assertIn(d.direction, (1, -1))
                self.assertNotIn(d.decision_id, ids)   # kimlik tekil
                ids.add(d.decision_id)
                self.assertEqual(d.model_version,
                                 "CANARY_RANDOM_ENTRY_MATCHED_v1.0")

    def test_direction_balance_across_seeds(self):
        # yön simetrik (null hipotez yön bilgisi taşımaz): 30 tohum ×
        # ~50 çekiliş; kabul [0.40, 0.60] (beklenen 0.50; ±7σ marj)
        n_long = n_tot = 0
        for seed in range(500, 530):
            sched, _ = RandomScheduleBuilder(self.pools, self.attempts,
                                             seed=seed).build()
            for decs in sched.values():
                for d in decs:
                    n_tot += 1
                    n_long += (d.direction == 1)
        frac = n_long / n_tot
        self.assertGreaterEqual(frac, 0.40)
        self.assertLessEqual(frac, 0.60)


# ----------------------------------------------------------------------------
# (3) harness — ÜRETİM SimulationExecution yoluyla uçtan uca
# ----------------------------------------------------------------------------
class HarnessEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = _make_market(1234)
        cls.pools = MatchedPoolBuilder(cls.data).build(410, N_BARS)
        cls.attempts = _make_attempts()

    def _run(self, work_dir, seed, market=None, pools=None):
        data = market if market is not None else self.data
        pools = pools if pools is not None else self.pools
        sched, _stats = RandomScheduleBuilder(pools, self.attempts,
                                              seed=seed).build()
        h = RandomEntryHarness(data, work_dir=work_dir, schedule=sched,
                               params_meta={"seed": seed,
                                            "test": "calibration"})
        h.run(410, N_BARS)
        h.finish(N_BARS)
        rows = h.store.db.execute(
            "SELECT symbol, direction, entry_bar_ts, exit_bar_ts,"
            " exit_reason, notional, stop_distance_pct, net_pnl,"
            " gross_pnl_ref, slippage_cost, commission_cost, funding_cost"
            " FROM replay_trades WHERE run_id=?", (h.run_id,)).fetchall()
        attempts = h.store.db.execute(
            "SELECT bar_ts, result, notional FROM replay_entry_attempts"
            " WHERE run_id=?", (h.run_id,)).fetchall()
        h.close()
        return rows, attempts

    def test_determinism(self):
        with tempfile.TemporaryDirectory() as t1, \
                tempfile.TemporaryDirectory() as t2:
            r1, a1 = self._run(os.path.join(t1, "w"), 999)
            r2, a2 = self._run(os.path.join(t2, "w"), 999)
        self.assertEqual(r1, r2)
        self.assertEqual(a1, a2)
        self.assertGreater(len(r1), 0)

    def test_production_gates_and_matching(self):
        with tempfile.TemporaryDirectory() as t:
            rows, attempts = self._run(os.path.join(t, "w"), 999)
        attempt_bars = {a["bar_ts"] for a in self.attempts}
        filled = 0
        for bar_ts, result, notional in attempts:
            self.assertIn(bar_ts, attempt_bars)   # zaman kümelemesi
            if result == "FILLED":
                filled += 1
                self.assertEqual(notional, ATTEMPT_NOTIONAL)
        self.assertGreater(filled, 10)
        # kapasite ≤ 2 (üretim RiskManager atomik kapısı)
        for r in rows:
            self.assertEqual(r[5], ATTEMPT_NOTIONAL)
            pool = self.pools[r[2]]
            self.assertAlmostEqual(r[6], 2.0 * pool["sigma"][r[0]] * 100.0,
                                   places=9)
        for i in range(410, N_BARS):
            ts = DAY0 + i * BAR_MS
            n_open = sum(1 for r in rows
                         if r[2] <= ts and (r[3] is None or r[3] > ts))
            self.assertLessEqual(n_open, 2)
        # muhasebe kimliği: net = brüt − (slip+komisyon+funding)
        for r in rows:
            if r[4] is not None and r[4] != "OPEN_AT_END":
                self.assertAlmostEqual(
                    r[7], r[8] - r[9] - r[10] - r[11], delta=1e-6)
        # çıkış nedenleri üretim kümesinden (SL/SAFE/FLIP/OPEN_AT_END)
        allowed = {"SL_EXIT", "SAFE_EXIT", "QUALITY_TARGET_FLIP_EXIT",
                   "OPEN_AT_END"}
        for r in rows:
            if r[4] is not None:
                self.assertIn(r[4], allowed)

    def test_mirror_on_symmetric_random_walk(self):
        # yön-çifti aynası (Görev 11.1): simetrik yürüyüşte rastgele yön
        # ⇒ E[brüt]=0, E[net]=−maliyet. Bu İSTATİSTİKSEL ayna nirengisi
        # motor muhasebesinin yön sapması/çifte-maliyet tutmadığını doğrular
        # (performans keşfi DEĞİL — §11 kapsamında koşu YOK).
        gross, costs, nets = [], [], []
        for i in range(20):
            data = _make_market(7000 + i)
            pools = MatchedPoolBuilder(data).build(410, N_BARS)
            with tempfile.TemporaryDirectory() as t:
                rows, _a = self._run(os.path.join(t, "w"), 8000 + i,
                                     market=data, pools=pools)
            for r in rows:
                if (r[4] is not None and r[4] != "OPEN_AT_END"
                        and r[5]):
                    gross.append(100.0 * r[8] / r[5])
                    costs.append(100.0 * (r[9] + r[10] + r[11]) / r[5])
                    nets.append(100.0 * r[7] / r[5])
        n = len(gross)
        self.assertGreaterEqual(n, 80)
        mg = sum(gross) / n
        mc = sum(costs) / n
        mn = sum(nets) / n
        self.assertLessEqual(abs(mg), 2.0)
        self.assertGreaterEqual(mc, 0.15)
        self.assertLessEqual(mc, 0.50)
        self.assertAlmostEqual(mn, mg - mc, places=9)


# ----------------------------------------------------------------------------
# (4) Test A — null hipotez FPR kalibrasyonu (ÖN-KAYITLI; §7)
# ----------------------------------------------------------------------------
class CalibrationTestANullFPR(unittest.TestCase):
    """Avantajsız sentetik sinyalde aile-düzeyi FPR α'ya yakın olmalı ve
    toleransı aşmamalı. Kapı = Görev C protokol biçimi (LCB_net>0 VE
    LCB_brut>maliyet üst sınırı). Sonuç STRATEJİ KANITI DEĞİLDİR."""

    N_TRADES = 12
    N_VARIANTS = 4
    SIGMA_PCT = 16.737
    COST_PCT = 0.323
    COST_UPPER_MULT = 1.5
    ALPHA = 0.05
    K_FAMILIES = 400
    BOOT_REPS = 2000
    RW_REPS = 1000
    SEED = 20261206
    FPR_TOL = (0.020, 0.085)
    FWER_TOL = (0.020, 0.085)

    def test_null_fpr(self):
        rng = random.Random(self.SEED)
        fam_rejects = hyp_rejects = total_hyps = 0
        for _fam in range(self.K_FAMILIES):
            nets = []
            for _v in range(self.N_VARIANTS):
                nets.append([self.COST_PCT * -1.0
                             + rng.gauss(0.0, self.SIGMA_PCT)
                             for _ in range(self.N_TRADES)])
            for net in nets:
                lcb_net = bootstrap_ci_mean(
                    rng, net, replicates=self.BOOT_REPS)["lcb_one_sided"]
                lcb_gross = bootstrap_ci_mean(
                    rng, [x + self.COST_PCT for x in net],
                    replicates=self.BOOT_REPS)["lcb_one_sided"]
                rej = (lcb_net > 0.0
                       and lcb_gross > self.COST_UPPER_MULT * self.COST_PCT)
                hyp_rejects += rej
                total_hyps += 1
            tstats = [mean(s) / (sd(s) / math.sqrt(len(s))) for s in nets]
            rw = romano_wolf(tstats, nets, rng=rng,
                             replicates=self.RW_REPS, alpha=self.ALPHA)
            fam_rejects += bool(rw["reject"])
        fpr = hyp_rejects / total_hyps
        fwer = fam_rejects / self.K_FAMILIES
        print(f"\nTest A (null FPR): per-hypothesis FPR={fpr:.4f} "
              f"(hedef {self.ALPHA}, tolerans {self.FPR_TOL}); "
              f"family FWER={fwer:.4f} (tolerans {self.FWER_TOL})")
        self.assertGreaterEqual(fpr, self.FPR_TOL[0])
        self.assertLessEqual(fpr, self.FPR_TOL[1])
        self.assertGreaterEqual(fwer, self.FWER_TOL[0])
        self.assertLessEqual(fwer, self.FWER_TOL[1])


# ----------------------------------------------------------------------------
# (5) Test B — bilinen avantajda güç (ÖN-KAYITLI; §7)
# ----------------------------------------------------------------------------
class CalibrationTestBPower(unittest.TestCase):
    """Enjekte edilmiş +5%/işlem avantajda birincil kapı (LCB_net>0)
    hedef gücü (≥0.80) sağlamalı."""

    N_TRADES = 100
    MU_INJ_PCT = 5.0
    SIGMA_PCT = 16.737
    K = 200
    POWER_TARGET = 0.80
    SEED = 20261207

    def test_power(self):
        rng = random.Random(self.SEED)
        hits = 0
        for _k in range(self.K):
            net = [self.MU_INJ_PCT + rng.gauss(0.0, self.SIGMA_PCT)
                   for _ in range(self.N_TRADES)]
            lcb = bootstrap_ci_mean(rng, net,
                                    replicates=2000)["lcb_one_sided"]
            hits += (lcb > 0.0)
        power = hits / self.K
        print(f"\nTest B (güç): power={power:.3f} "
              f"(hedef ≥ {self.POWER_TARGET})")
        self.assertGreaterEqual(power, self.POWER_TARGET)


if __name__ == "__main__":
    unittest.main(verbosity=2)
