"""POINT-IN-TIME EVREN DÜZELTMESİ (2026-12-06) — DAR deterministik testler.

Operatör talimatı (§4 dondurulmuş kural + §5 look-ahead kayıtları + §3
koleksiyon elemesinin kaldırılması) için NIRENGI testleri:

  (1)  liquidity_point_in_time: 30 gün pencere, medyan, n_obs,
       window_end_ts — elle hesaplanmış değerlerle
  (2)  <7 geçerli gün → fail-closed: snapshot qv=0, kapı RED, sembol
       evrende KALIR (aday-hazır DEĞİL — koleksiyon/aday ayrımı)
  (3)  kısmi gün (6'dan az KAPANMIŞ bar) SAYILMAZ
  (4)  gelecek günler OKUNAMAZ (look-ahead guard — gelecek hacim medyanı
       kaldıramaz)
  (5)  pencere ≤30 günle sınırlı (31+ gün → yalnız son 30)
  (6)  gate_market_data entegrasyonu: medyan ≥5M geçiş, <5M ret,
       <7 gözlem ret (qv=0 üzerinden)
  (7)  replay_decision_ts şema additifliği + kayıt alanları (§5)
  (8)  motor düzeyi: her aday kararı için ts kaydı vardır; look-ahead
       değişmezleri (window_end < karar anı; öznitelik barı = karar barı)

Ağ YOK; canlı DB YOK; emir YOK. Bütün veri sentetik/deterministik.
"""
import math
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brain_replay import (BAR_MS, DAY_MS, LIQ_WINDOW_DAYS,
                          LIQ_MIN_DAILY_OBS, HistoricalMarketData,
                          ReplayEngine, ReplayResultStore, decision_now_ms)
from canary_brain import gate_market_data

# UTC-gün hizalı taban (DAY_MS'in katı = BAR_MS'in katı; izzgaraya uyar)
DAY0 = 86400000 * 20600
SYM = "AAAUSDT"
SYM_LO = "BBBUSDT"


def _bar(close, qv):
    """Sözleşme satırı [close, base_vol, QUOTE_vol, high, low, open] —
    qv = GÜNLÜK-TOPLAM değil BAR quote-volume'ı (v[2]; HistoricalMarketData
    yalnız bu alanı okur). [Koşu-1 düzeltmesi: ilk yardımcı qv'yi v[1]'e
    (base_vol) koyuyordu — fark tam close çarpanıydı; uygulama kodu
    değişmedi.]"""
    return [close, round(qv / close, 10) if close else 0.0, qv,
            close, close, close]


def _series_days(n_days, day_qv, close=100.0):
    """n_days TAM UTC günü (gün başına 6 bar). day_qv(d) → o günün TOPLAM
    quote-volume'ı (bar başına /6 bölünür)."""
    out = {}
    for d in range(n_days):
        qv = day_qv(d) / 6.0
        for k in range(6):
            out[DAY0 + d * DAY_MS + k * BAR_MS] = _bar(close, qv)
    return out


def _after_day(n):
    """n tam günün son barının kapanışından 60sn sonra (karar anı)."""
    return DAY0 + n * DAY_MS - 1 + 60_000


class LiquidityPointInTimeTests(unittest.TestCase):
    """(1)(3)(4)(5): dondurulmuş ölçümün kendisi."""

    def test_median_window_and_count(self):
        # 40 gün; T(d) = (d+1)·1e6 → pencere gün 10..39, medyan 25.5e6
        hmd = HistoricalMarketData(
            {SYM: _series_days(40, lambda d: (d + 1) * 1_000_000)})
        now = _after_day(40)
        liq = hmd.liquidity_point_in_time(SYM, now)
        self.assertEqual(liq["n_obs"], 30)
        self.assertEqual(liq["window_days"], LIQ_WINDOW_DAYS)
        self.assertAlmostEqual(liq["median_daily_qv"], 25_500_000.0,
                               places=6)
        self.assertEqual(liq["window_end_ts"], DAY0 + 40 * DAY_MS - 1)

    def test_window_caps_at_30(self):
        # 45 gün → yalnız son 30'u (gün 15..44); T(d)=(d+1)e6 → medyan
        # 15..44 orta ikilisi (30e6+31e6)/2 = 30.5e6
        hmd = HistoricalMarketData(
            {SYM: _series_days(45, lambda d: (d + 1) * 1_000_000)})
        liq = hmd.liquidity_point_in_time(SYM, _after_day(45))
        self.assertEqual(liq["n_obs"], 30)
        self.assertAlmostEqual(liq["median_daily_qv"], 30_500_000.0,
                               places=6)
        self.assertEqual(liq["window_end_ts"], DAY0 + 45 * DAY_MS - 1)

    def test_partial_day_not_counted(self):
        # 8 tam gün + 9. günün İLK 3 barı kapanmış (dev qv) → gün 9
        # SAYILMAZ; n_obs=8, medyan T(0..7)=1e6..8e6 → (4+5)/2=4.5e6
        data = _series_days(8, lambda d: (d + 1) * 1_000_000)
        for k in range(3):
            data[DAY0 + 8 * DAY_MS + k * BAR_MS] = _bar(100.0, 1e9)
        hmd = HistoricalMarketData({SYM: data})
        now = DAY0 + 8 * DAY_MS + 3 * BAR_MS - 1 + 60_000
        liq = hmd.liquidity_point_in_time(SYM, now)
        self.assertEqual(liq["n_obs"], 8)
        self.assertAlmostEqual(liq["median_daily_qv"], 4_500_000.0,
                               places=6)
        self.assertEqual(liq["window_end_ts"], DAY0 + 8 * DAY_MS - 1)

    def test_future_days_unreadable(self):
        # veride 40 gün var; karar 11. günün sonunda → yalnız gün 0..10
        # (T=1e6..11e6, medyan 6e6); gelecekteki dev hacimler OKUNAMAZ
        hmd = HistoricalMarketData(
            {SYM: _series_days(40, lambda d: (d + 1) * 1_000_000)})
        now = _after_day(11)
        liq = hmd.liquidity_point_in_time(SYM, now)
        self.assertEqual(liq["n_obs"], 11)
        self.assertAlmostEqual(liq["median_daily_qv"], 6_000_000.0,
                               places=6)
        self.assertEqual(liq["window_end_ts"], DAY0 + 11 * DAY_MS - 1)
        # snapshot da aynı ölçümü taşır (gelecek sızması yok)
        t, _b, _p = hmd.snapshot(SYM, now)
        self.assertAlmostEqual(float(t["quoteVolume"]), 6_000_000.0,
                               places=0)

    def test_first_partial_day_excluded(self):
        # seri 16:00'da başlar → 0. gün 2 bar (kısmi) → SAYILMAZ
        data = _series_days(10, lambda d: 10_000_000.0)
        for k in (4, 5):                      # 16:00, 20:00 UTC barları
            ts = DAY0 - (6 - k) * BAR_MS      # gün −1'in son 2 barı
            data[ts] = _bar(100.0, 5_000_000.0)
        hmd = HistoricalMarketData({SYM: data})
        liq = hmd.liquidity_point_in_time(SYM, _after_day(10))
        self.assertEqual(liq["n_obs"], 10)
        self.assertAlmostEqual(liq["median_daily_qv"], 10_000_000.0,
                               places=6)


class FailClosedAndGateTests(unittest.TestCase):
    """(2)(6): <7 gözlem fail-closed + üretim kapısı entegrasyonu."""

    def test_insufficient_obs_fail_closed_but_in_universe(self):
        # 5 tam gün (medyan 1e8 — eşiğin ÜSTÜNDE) ama 5 < 7 gözlem:
        # ölçüm YALANMAZ, sıfır VARSAYILMAZ → kapıya 0.0 gider → RED
        hmd = HistoricalMarketData(
            {SYM: _series_days(5, lambda d: 100_000_000.0)})
        now = _after_day(5)
        liq = hmd.liquidity_point_in_time(SYM, now)
        self.assertEqual(liq["n_obs"], 5)
        self.assertGreater(liq["median_daily_qv"], 5_000_000)
        t, b, p = hmd.snapshot(SYM, now)
        self.assertEqual(float(t["quoteVolume"]), 0.0)
        g = gate_market_data(SYM, ticker=t, book=b, premium=p, now_ms=now,
                             max_age_ms=120_000, min_quote_volume_24h=5e6,
                             max_spread_pct=0.10)
        self.assertFalse(g.eligible)
        self.assertTrue(any("ILLIQUID" in r for r in g.reasons))
        # evrende KALIR (koleksiyon/evren üyeliği ≠ aday-hazırlık)
        self.assertIn(SYM, hmd.universe_symbols(now))

    def test_gate_pass_median_above_threshold(self):
        # 10 gün, T=6e6 → medyan 6e6 ≥ 5M → kapı GEÇER
        hmd = HistoricalMarketData(
            {SYM: _series_days(10, lambda d: 6_000_000.0)})
        now = _after_day(10)
        t, b, p = hmd.snapshot(SYM, now)
        self.assertAlmostEqual(float(t["quoteVolume"]), 6_000_000.0,
                               places=0)
        g = gate_market_data(SYM, ticker=t, book=b, premium=p, now_ms=now,
                             max_age_ms=120_000, min_quote_volume_24h=5e6,
                             max_spread_pct=0.10)
        self.assertTrue(g.eligible, g.reasons)

    def test_gate_reject_median_below_threshold(self):
        # 10 gün, T=4e6 → medyan 4e6 < 5M → BR_ILLIQUID_24H ret
        hmd = HistoricalMarketData(
            {SYM: _series_days(10, lambda d: 4_000_000.0)})
        now = _after_day(10)
        t, b, p = hmd.snapshot(SYM, now)
        g = gate_market_data(SYM, ticker=t, book=b, premium=p, now_ms=now,
                             max_age_ms=120_000, min_quote_volume_24h=5e6,
                             max_spread_pct=0.10)
        self.assertFalse(g.eligible)
        self.assertTrue(any("ILLIQUID" in r for r in g.reasons))

    def test_liquidity_varies_point_in_time(self):
        # aynı sembol, iki farklı karar anı → iki farklı ölçüm
        # (güncel-anlık-görüntü filtresinin kaldırıldığının kanıtı).
        # 40 gün: 0..9 T=1e8, 10..39 T=1e6.
        #   erken (_after_day(12)): pencere gün 0..11 (12 gözlem — pencere
        #     dolmadıysa mevcut 7-29 kullanılır) → medyan 1e8
        #   geç (_after_day(40)): pencere gün 10..39 (30 gözlem) → 1e6
        data = {}
        for d in range(40):
            qv = (100_000_000.0 if d < 10 else 1_000_000.0) / 6.0
            for k in range(6):
                data[DAY0 + d * DAY_MS + k * BAR_MS] = _bar(100.0, qv)
        hmd = HistoricalMarketData({SYM: data})
        early = hmd.liquidity_point_in_time(SYM, _after_day(12))
        late = hmd.liquidity_point_in_time(SYM, _after_day(40))
        self.assertEqual(early["n_obs"], 12)
        self.assertAlmostEqual(early["median_daily_qv"], 100_000_000.0,
                               places=6)
        self.assertEqual(late["n_obs"], 30)
        self.assertAlmostEqual(late["median_daily_qv"], 1_000_000.0,
                               places=6)


class DecisionTsRecordTests(unittest.TestCase):
    """(7): replay_decision_ts şeması + kayıt semantiği (§5)."""

    def test_schema_additive(self):
        work = tempfile.mkdtemp(prefix="pits_")
        store = ReplayResultStore(os.path.join(work, "r.db"))
        names = {r[0] for r in store.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for t in ("replay_runs", "replay_cycle_events",
                  "replay_entry_attempts", "replay_trades",
                  "replay_decision_ts"):
            self.assertIn(t, names)
        # eski tabloların satır yazımı DEĞİŞMEDİ (10 sütun attempts)
        store.log_attempt(1, "D1", 1, 123, "AAAUSDT", 1, 1, "REJECTED",
                          "X", None)
        self.assertEqual(len(store.dump("replay_entry_attempts")), 1)

    def test_log_decision_ts_fields_and_fill_update(self):
        work = tempfile.mkdtemp(prefix="pits_")
        store = ReplayResultStore(os.path.join(work, "r.db"))
        liq = {"median_daily_qv": 6.2e6, "n_obs": 21,
               "window_end_ts": DAY0 + 21 * DAY_MS - 1, "window_days": 30}
        store.log_decision_ts(1, "D1", "AAAUSDT", 7, 1000, 2000,
                              liquidity=liq)
        store.log_decision_ts(1, "D1", "AAAUSDT", 7, 1000, 2000,
                              entry_bar_ts=1000, entry_now_ms=2000,
                              liquidity=liq)      # FILLED güncellemesi
        row = store.dump("replay_decision_ts")[0]
        cols = [d[0] for d in store.db.execute(
            "SELECT * FROM replay_decision_ts LIMIT 1").description]
        d = dict(zip(cols, row))
        self.assertEqual(d["decision_id"], "D1")
        self.assertEqual(d["bar_ts"], 1000)
        self.assertEqual(d["decision_now_ms"], 2000)
        self.assertEqual(d["entry_bar_ts"], 1000)      # güncellendi
        self.assertEqual(d["entry_now_ms"], 2000)
        self.assertEqual(d["feature_latest_closed_bar_ts"], 1000)
        self.assertEqual(d["liquidity_n_obs"], 21)
        self.assertEqual(d["liquidity_window_end_ts"],
                         DAY0 + 21 * DAY_MS - 1)
        self.assertAlmostEqual(d["liquidity_median_daily_qv"], 6.2e6)


# ---- motor düzeyi (8) — STD_DATA deseni (test_brain_replay_shadow
# üreticileriyle birebir; öz-durumlu kopya) ---------------------------------

BASE_TS = 1781812800000          # gerçek epoch tabanı (ms)


def _series(n, drift, seed, vol=0.02, qv=2e7, p0=1.0, start=0):
    out = {}
    for i in range(start, n):
        px = p0 * (1 + drift) ** i * (1 + vol * math.sin(i * 0.7 + seed))
        out[BASE_TS + i * BAR_MS] = [round(px, 10), qv,
                                     round(qv * px, 4)]
    return out


ENGINE_DATA = {
    "UP1USDT": _series(700, 0.0012, 1),
    "UP2USDT": _series(700, 0.0012, 3),
    "DN1USDT": _series(700, -0.0014, 2),
    "DN2USDT": _series(700, -0.0014, 4),
}


class EngineDecisionTsTests(unittest.TestCase):
    """(8): motor koşusunda her aday kararı ts kaydı alır; değişmezler
    (look-ahead) tutar. qv=2e7/bar → günlük 1.2e8 ≥ 5M: UP/DN sembolleri
    likidite kapısını YENİ kuraldan da geçiriyor (regresyon da burada)."""

    def test_engine_records_decision_ts_per_attempt(self):
        work = tempfile.mkdtemp(prefix="piteng_")
        eng = ReplayEngine(HistoricalMarketData(dict(ENGINE_DATA)),
                           work_dir=work)
        eng.run(410, 430)
        eng.finish(430)
        attempts = eng.store.dump("replay_entry_attempts")
        dts = eng.store.dump("replay_decision_ts")
        self.assertGreater(len(attempts), 0, "aday kararı oluşmadı")
        # her denemenin bir ts kaydı VARDIR (birebir karar kümesi)
        a_ids = {a[1] for a in attempts}
        d_ids = {d[1] for d in dts}
        self.assertEqual(a_ids, d_ids)
        cols = [c[0] for c in eng.store.db.execute(
            "SELECT * FROM replay_decision_ts LIMIT 1").description]
        for row in dts:
            d = dict(zip(cols, row))
            # look-ahead değişmezleri (§5)
            self.assertEqual(d["feature_latest_closed_bar_ts"],
                             d["bar_ts"])
            self.assertLess(d["liquidity_window_end_ts"],
                            d["decision_now_ms"])
            self.assertGreaterEqual(d["liquidity_n_obs"],
                                    LIQ_MIN_DAILY_OBS)
            self.assertGreaterEqual(d["liquidity_median_daily_qv"],
                                    5_000_000.0)
            # giriş yalnız FILLED satırlarında damgalanır
            filled = any(a[1] == d["decision_id"] and a[7] == "FILLED"
                         for a in attempts)
            self.assertEqual(d["entry_bar_ts"] is not None, filled)
        # en az bir dolgu: zincir yeni kural altında da işlem açıyor
        self.assertTrue(any(a[7] == "FILLED" for a in attempts),
                        "hiç giriş dolmadı — likidite kuralı zinciri "
                        "tıkadı")


if __name__ == "__main__":
    unittest.main()
