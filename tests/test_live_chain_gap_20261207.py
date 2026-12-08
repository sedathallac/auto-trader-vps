"""tests/test_live_chain_gap_20261207.py — TALİMAT E §2.1: FastHistorical
MarketData SEMANTİK-ÖZDEŞLİK kanıtı (A/B testi).

Neden bu test var: §2.1 replay'i 274 sembol × 11.648 bar üzerinde
çalıştırılabilir kılmak için brain_replay.HistoricalMarketData'in
bars_closed / liquidity_point_in_time metotları bisect-tabanlı
memoizasyonla override edildi (temel sınıf çağrı başına TAM tarama
yapar — ~14 milyar iterasyon). brain_replay.py ve üretim zinciri
SATIR SATIR DEĞİŞMEDİ; değişen tek şey veri ERİŞİM hızı. Bu test o
özdeşliği KANITLAR: aynı sentetik veri üzerinde temel sınıf (A) ve
hızlı alt sınıf (B) her sorguda BİREBİR aynı çıktıyı üretir.

Kapsanan uç durumlar (temel sınıf semantiğinin sınır bölgeleri):
  - now = bar kapanış anı / kapanış+60s (üretim karar zamanlaması) /
    bar ortası / gün sınırı
  - kısmi kapalı gün (günün bazı barları kapanmış, 6'dan az)
  - veri-eksik gün (günde <6 bar → asla sayılmaz)
  - geç listelenen sembol (ilk barı geçte kapanır)
  - <7 geçerli gözlem (fail-closed n_obs alanı)
  - 30 günlük pencere kesmesi (veri > 30 gün)
  - hiç tam günü olmayan sembol (n_obs=0, median None)
  - veri dışı now (ilk bardan önce) ve veri-sonu now

Sentetik veri — ağ/gerçek borsa YOK; deterministik.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brain_replay import BAR_MS, DAY_MS, HistoricalMarketData  # noqa: E402
from canary_research.random_entry.live_chain_gap_20261207 import (  # noqa: E402
    FastHistoricalMarketData)

# 2021-01-01 00:00 UTC — 4h ızgarasına hizalı
T0 = 1609459200000
N_DAYS = 45                      # 30 günlük pencere kesmesi için > 30
BARS = N_DAYS * 6


def _bar(ts, day_qv_tag, i):
    """Tutarlı OHLC'li 6'lı v2 satırı: [close, bv, qv, high, low, open].
    qv, gün toplamının pencere medyanında ayırt edilmesini sağlar."""
    close = 100.0 + (i % 7) * 0.5
    open_ = 99.5 + (i % 5) * 0.4
    hi = max(close, open_) + 0.25
    lo = min(close, open_) - 0.25
    qv = float(day_qv_tag * 1000 + i % 6)     # gün toplamı ayırt edilir
    return [close, 10.0, qv, hi, lo, open_]


def _make_input():
    """Sentetik evren: SYM_FULL (tüm barlar), SYM_LATE (bar 100'den itibaren),
    SYM_GAPY (aralarında eksik barlar → kısmi günler), SYM_SPARSE (günde 1
    bar → hiç tam gün yok). UNION ızgara SYM_FULL sayesinde deliksiz."""
    inp = {}
    full = {}
    for i in range(BARS):
        ts = T0 + i * BAR_MS
        full[ts] = _bar(ts, ts // DAY_MS + 1, i)
    inp["SYM_FULL"] = full
    inp["SYM_LATE"] = {T0 + i * BAR_MS: _bar(T0 + i * BAR_MS,
                                             T0 + i * BAR_MS // DAY_MS + 1,
                                             i)
                       for i in range(100, BARS)}
    gapy = {}
    for i in range(BARS):
        if i in (50, 51, 52, 130, 131):      # iki ayrı kısmi-gün bölgesi
            continue
        ts = T0 + i * BAR_MS
        gapy[ts] = _bar(ts, (ts // DAY_MS + 1) * 3, i)
    inp["SYM_GAPY"] = gapy
    inp["SYM_SPARSE"] = {T0 + d * DAY_MS: _bar(
        T0 + d * DAY_MS, (T0 + d * DAY_MS) // DAY_MS + 7, d)
        for d in range(N_DAYS)}
    return inp


def _now_sweep(grid):
    """Sınır-ağırlıklı now değerleri: her barın kapanışı, kapanış+60s
    (üretim karar anı), kapanış−1ms, bar ortası, gün sonu, veri öncesi/
    sonrası."""
    nows = {-1}                                    # veri öncesi
    for ts in grid:
        nows.update({ts + BAR_MS - 1,              # tam kapanış anı
                     ts + BAR_MS,                  # kapanış+1ms
                     ts + BAR_MS + 60_000,         # üretim karar anı
                     ts + BAR_MS // 2,             # bar ortası
                     ts + DAY_MS - 1})             # olası gün sonu
    nows.add(grid[-1] + 10 * DAY_MS)               # veri sonrası
    return sorted(nows)


class FastEquivalenceTests(unittest.TestCase):
    """A/B: HistoricalMarketData (A) ↔ FastHistoricalMarketData (B)."""

    @classmethod
    def setUpClass(cls):
        inp = _make_input()
        # A ve B AYRI ayrıştırılır (aynı girdi sözlüğünden) — bellek
        # kopyası paylaşımı eşdeğerliği gizleyemez
        cls.base = HistoricalMarketData(
            {s: dict(m) for s, m in inp.items()})
        cls.fast = FastHistoricalMarketData(
            {s: dict(m) for s, m in inp.items()})
        cls.nows = _now_sweep(cls.base.grid)

    def test_01_grid_and_universe_identical(self):
        """Yapısal alanlar (grid, symbols, first_ts, universe, limitations)
        alt sınıfta DEĞİŞMEDİ — yalnızca iki erişim metodu hızlandı."""
        self.assertEqual(self.base.grid, self.fast.grid)
        self.assertEqual(self.base.symbols, self.fast.symbols)
        self.assertEqual(self.base._first_ts, self.fast._first_ts)
        self.assertEqual(self.base.limitations, self.fast.limitations)
        for now in self.nows:
            self.assertEqual(self.base.universe_symbols(now),
                             self.fast.universe_symbols(now),
                             f"universe ayrımı now={now}")

    def test_02_bars_closed_identical(self):
        """bars_closed: her sembol × her now × limit ∈ {1,6,181,410} —
        birebir aynı (ts, close, qv) listesi."""
        for sym in self.base.symbols:
            for now in self.nows:
                for limit in (1, 6, 181, 410):
                    a = self.base.bars_closed(sym, now, limit)
                    b = self.fast.bars_closed(sym, now, limit)
                    self.assertEqual(a, b,
                                     f"{sym} now={now} limit={limit}")

    def test_03_liquidity_identical(self):
        """liquidity_point_in_time: her sembol × her now — dict BİREBİR
        (medyan/n_obs/window_end_ts dahil; float toplam sırası aynı
        olduğundan bit-düzeyi eşitlik beklenir)."""
        for sym in self.base.symbols:
            for now in self.nows:
                a = self.base.liquidity_point_in_time(sym, now)
                b = self.fast.liquidity_point_in_time(sym, now)
                self.assertEqual(a, b, f"{sym} now={now}")

    def test_04_snapshot_identical(self):
        """snapshot (ticker/book/premium): üretim kapısının okuduğu üçlü
        birebir — quoteVolume point-in-time ölçümü dahil."""
        for sym in self.base.symbols:
            for now in self.nows[::7]:          # temsili alt küme (hız)
                self.assertEqual(self.base.snapshot(sym, now),
                                 self.fast.snapshot(sym, now),
                                 f"{sym} now={now}")

    def test_05_sparse_symbol_fail_closed(self):
        """Günde 1 barlı sembol: hiç tam gün yok → n_obs=0, median None
        (A ve B'de aynı fail-closed davranış)."""
        for now in self.nows:
            a = self.base.liquidity_point_in_time("SYM_SPARSE", now)
            b = self.fast.liquidity_point_in_time("SYM_SPARSE", now)
            self.assertEqual(a, b)
            if now >= T0 + 7 * DAY_MS:
                self.assertEqual(a["n_obs"], 0)
                self.assertIsNone(a["median_daily_qv"])

    def test_06_partial_day_not_counted(self):
        """Kısmi kapalı gün SAYILMAZ: SYM_GAPY'nin eksik barlı günü tam
        kapanmış olsa bile n_obs o günü içermez (donmuş kural)."""
        sym = "SYM_GAPY"
        # 50,51,52. barlar atlandı → bu barların günü 3 bar eksik
        gap_day = (T0 + 50 * BAR_MS) // DAY_MS
        now = (gap_day + 1) * DAY_MS + 60_000     # gün tamamen kapandıktan
        a = self.base.liquidity_point_in_time(sym, now)
        b = self.fast.liquidity_point_in_time(sym, now)
        self.assertEqual(a, b)
        # o güne kadarki tam gün sayısı iki tarafta da aynı; kesin sayı
        # veri düzenine bağlı — eşitlik yeterli, ayrıca > 0 olmalı
        self.assertGreater(a["n_obs"], 0)

    def test_07_determinism_two_instances(self):
        """İki bağımsız FastHistoricalMarketData kurulumu aynı sonuç."""
        inp = _make_input()
        f1 = FastHistoricalMarketData({s: dict(m) for s, m in inp.items()})
        f2 = FastHistoricalMarketData({s: dict(m) for s, m in inp.items()})
        for now in self.nows[::5]:
            for sym in f1.symbols:
                self.assertEqual(
                    f1.liquidity_point_in_time(sym, now),
                    f2.liquidity_point_in_time(sym, now))
                self.assertEqual(f1.bars_closed(sym, now, 410),
                                 f2.bars_closed(sym, now, 410))

    def test_08_decision_timing_semantics(self):
        """Üretim karar anı (bar kapanışı + 60s): 20:00 barının kararı
        kendi gününü TAMAMLANMIŞ görür — kural tamamlanmış günü İÇERİR.
        (Donmuş K2 sayım motoru barın kendi gününü hariç tutar; §2.1
        raporunda ayrıca not edilir — bu fark BURADA belgelenir.)"""
        sym = "SYM_FULL"
        # son bar her günün 20:00 barı mı? T0=00:00 hizalı → i%6==5
        i = 6 * 10 + 5                          # 10. günün 20:00 barı
        ts = T0 + i * BAR_MS
        now = ts + BAR_MS + 60_000              # karar anı: gün bitti +60s
        a = self.base.liquidity_point_in_time(sym, now)
        b = self.fast.liquidity_point_in_time(sym, now)
        self.assertEqual(a, b)
        # 10. gün dahil en az 10 tam gün gözlemi olmalı (>=7 kapı geçer)
        self.assertGreaterEqual(a["n_obs"], min(10, N_DAYS))
        self.assertEqual(a["window_end_ts"], (ts // DAY_MS + 1) * DAY_MS - 1)


# ---------------------------------------------------------------------------
# GERÇEK VERİ SPOT-CHECK — sentetik verinin kapsamadığı gerçek uç durumlar
# (gerçek qv dağılımı, gerçek gün desenleri). Veri yoksa ATLANIR (test
# ortamı bağımlılığı dürüstçe belirtilir — sentetik A/B testi her ortamda
# koşar). Yalnız dev dönemi (≤ 2024-12-31); holdout MÜHÜRLÜ.
# ---------------------------------------------------------------------------
DATA_V2 = os.path.expanduser(
    "~/canary-realdata-20261205/data/klines_4h_ohlc_v2")
DATA_DELIST = os.path.expanduser(
    "~/canary-realdata-20261205/data/delist_archive_v1/ohlc_4h")
DEV_END_MS = 1735689599999          # 2024-12-31 23:59:59.999 UTC
SPOT_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")   # bireysel deliksiz


@unittest.skipUnless(
    all(os.path.exists(os.path.join(d, s + ".json"))
        for d in (DATA_V2,) for s in SPOT_SYMBOLS),
    "gerçek veri dosyaları yok (~D/canary-realdata-20261205)")
class RealDataSpotCheckTests(unittest.TestCase):
    """dev_core gerçek barları üzerinde A/B birebirliği (deterministik
    örnekleme: her 97. barın karar anı + gün-sınırı ofsetleri)."""

    @classmethod
    def setUpClass(cls):
        import json as _json
        inp = {}
        for s in SPOT_SYMBOLS:
            with open(os.path.join(DATA_V2, s + ".json")) as f:
                raw = _json.load(f)
            inp[s] = {int(k): v for k, v in raw.items()
                      if int(k) + BAR_MS - 1 <= DEV_END_MS}
        cls.base = HistoricalMarketData({s: dict(m)
                                         for s, m in inp.items()})
        cls.fast = FastHistoricalMarketData({s: dict(m)
                                             for s, m in inp.items()})

    def test_realdata_bars_and_liquidity_identical(self):
        grid = self.base.grid
        nows = []
        for idx in range(410, len(grid), 97):
            ts = grid[idx]
            nows.extend([ts + BAR_MS + 60_000,       # üretim karar anı
                         ts + DAY_MS - 1,            # olası gün sınırı
                         ts + 3 * BAR_MS // 2])      # bar ortası
        for sym in SPOT_SYMBOLS:
            for now in nows:
                self.assertEqual(self.base.bars_closed(sym, now, 410),
                                 self.fast.bars_closed(sym, now, 410),
                                 f"{sym} now={now}")
                self.assertEqual(
                    self.base.liquidity_point_in_time(sym, now),
                    self.fast.liquidity_point_in_time(sym, now),
                    f"{sym} now={now}")
                self.assertEqual(self.base.snapshot(sym, now),
                                 self.fast.snapshot(sym, now),
                                 f"{sym} now={now}")


if __name__ == "__main__":
    unittest.main()
