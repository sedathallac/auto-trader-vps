"""matched_pool.py — eşleştirilmiş rastgele-giriş için karar-barı havuzu.

Talimat 2026-12-06 §6 (RANDOM-ENTRY HARNESS): rastgele giriş sembolleri
yalnızca aynı karar anında DONDURULMUŞ likidite kuralını geçen
sembollerden çekilir; volatilite rejimi sigma çeyreğiyle eşleştirilir.

Bu modül ÜRETİM motorunu DEĞİŞTİRMEZ — HistoricalMarketData'yı salt-okunur
kullanır. Likidite eşdeğerliği: artımlı indeks,
HistoricalMarketData.liquidity_point_in_time ile BİREBİR aynı sonucu
verir (denklik testi:
tests/test_random_entry_calibration_20261206.py::
LiquidityIndexEquivalenceTests).

Sigma: üretim H1SignalEngine EWMA'sıyla AYNI yineleme
(var = LAMBDA*var + (1-LAMBDA)*r²; r = log(close/prev)) — h1_adapter
sabitleri doğrudan içe aktarılır (kopya YOK).
"""

import math

from h1_adapter import LAMBDA, LOOKBACK
from brain_replay import (BAR_MS, DAY_MS, BARS_PER_DAY, LIQ_WINDOW_DAYS,
                          LIQ_MIN_DAILY_OBS, KLINES_LIMIT,
                          decision_now_ms)

# Üretim kapı eşiği (gate_market_data min_quote_volume_24h) — DEĞİŞMEDİ
LIQ_THRESHOLD_USDT = 5_000_000.0


class IncrementalLiquidityIndex:
    """liquidity_point_in_time'ın artımlı (O(log) sorgu) eşdeğeri.

    Üretim semantiği BİREBİR korunur (denklik testi garanti eder):
      - günler sözlüğü: ≥1 KAPALI barı olan günler (kapalı olmayan bar
        sayılmaz — gün sözlüğüne hiç girmez);
      - pencere: bu günlerin SON 30'u (tam gün OLMAYANLAR da pencereye
        girer — yalnız medyana katılmaz; bu üretim davranışıdır);
      - tam gün: pencere içinde 6 KAPALI barı olan gün.

    Geçmiş günler için bar-kapanışlığı statiktir; yalnız cari gün now'a
    bağlıdır. Kesimler:
      d gününün bir barı kapalı  ⇔ günün İLK barı + BAR_MS - 1 <= now
      d günü TAMAMEN kapalı     ⇔ (d+1)*DAY_MS - 1 <= now
    """

    def __init__(self, data):
        # sym -> [(day_id, n_bars, qv_sum, first_ts)] — veride barı olan
        # tüm günler. first_ts = o günün İLK barının açılış ts'i: bir
        # günün "≥1 kapalı barı" olması koşulu ızgara ofset-0 barına
        # DEĞİL, günün gerçek ilk barına bağlıdır (üretim: ts + BAR_MS
        # - 1 <= now koşuluyla sözlüğe girer — kısmi başlangıçlı günler
        # gerçek ilk barı kapanana kadar pencerede yer tutmaz).
        self._days = {}
        for sym in data.symbols:
            m = data._data.get(sym) or {}
            days = {}
            for ts in sorted(m):
                days.setdefault(ts // DAY_MS, []).append((ts, m[ts][1]))
            self._days[sym] = [(d, len(v), sum(qv for _t, qv in v),
                                min(t for t, _q in v))
                               for d, v in sorted(days.items())]

    def query(self, symbol, now_ms):
        """Üretim liquidity_point_in_time dönüşüyle birebir aynı dict."""
        days = self._days.get(symbol)
        if not days:
            return None
        # günün bir barı kapalı ⇔ first_ts + BAR_MS - 1 <= now
        closed_limit = now_ms - BAR_MS + 1
        # tam gün ⇔ son bar da kapalı ⇔ (d+1)*DAY_MS - 1 <= now
        cutoff_full = (now_ms - DAY_MS + 1) // DAY_MS
        lo, hi = 0, len(days)
        while lo < hi:
            mid = (lo + hi) // 2
            if days[mid][3] <= closed_limit:
                lo = mid + 1
            else:
                hi = mid
        window = days[max(0, lo - LIQ_WINDOW_DAYS):lo]
        daily, last_full = [], None
        for d, n_bars, qv_sum, _first_ts in window:
            if n_bars == BARS_PER_DAY and d <= cutoff_full:
                daily.append(qv_sum)
                last_full = d
        if not daily:
            return {"median_daily_qv": None, "n_obs": 0,
                    "window_end_ts": None, "window_days": LIQ_WINDOW_DAYS}
        daily.sort()
        n = len(daily)
        med = (daily[n // 2] if n % 2
               else (daily[n // 2 - 1] + daily[n // 2]) / 2.0)
        return {"median_daily_qv": med, "n_obs": n,
                "window_end_ts": (last_full + 1) * DAY_MS - 1,
                "window_days": LIQ_WINDOW_DAYS}


class MatchedPoolBuilder:
    """Karar barı başına: likidite-geçen semboller + sigma çeyrekleri.

    Çıktı (build): {bar_ts: {"now_ms", "n_pool", "sigma": {sym: sigma},
    "close": {sym: close}, "buckets": {1..4: [syms]}, "edges": [q25,q50,q75]}}
    Sim-bağımsızdır — bir kez kurulur, tüm simülasyonlar paylaşır.
    """

    def __init__(self, data, *, liq_threshold_usdt=LIQ_THRESHOLD_USDT):
        self.data = data
        self.liq_threshold = float(liq_threshold_usdt)
        self.liq_index = IncrementalLiquidityIndex(data)

    def build(self, start_bar_index, end_bar_index, *, progress_every=500):
        """Grid [start, end) karar barları için havuz. start >= KLINES_LIMIT
        (warm-up performansa GİRMEZ — ReplayEngine.run sözleşmesiyle aynı)."""
        if start_bar_index < KLINES_LIMIT:
            raise ValueError(
                f"start_bar_index ({start_bar_index}) < KLINES_LIMIT "
                f"({KLINES_LIMIT}) — warm-up performansa GİRMEMELİ")
        grid = self.data.grid
        end_i = min(end_bar_index, len(grid))
        # EWMA durumu (üretim H1SignalEngine.end_bar yinelemesi)
        ewma_var = {s: None for s in self.data.symbols}
        prev_close = {s: None for s in self.data.symbols}
        pools = {}
        # ızgarayı baştan besle (warm-up EWMA'sı için), yalnız [start,end)
        # için havuz yaz
        for i in range(end_i):
            bar_ts = grid[i]
            now = decision_now_ms(bar_ts)
            m = self.data._data
            for sym in self.data.symbols:
                row = m.get(sym, {}).get(bar_ts)
                if row is None:
                    continue
                close = row[0]
                pc = prev_close[sym]
                if pc is not None:
                    r = math.log(close / pc)
                    ewma_var[sym] = (r * r if ewma_var[sym] is None
                                     else LAMBDA * ewma_var[sym]
                                     + (1 - LAMBDA) * r * r)
                prev_close[sym] = close
            if i < start_bar_index:
                continue
            sigma, close_map, liq_pass = {}, {}, []
            for sym in self.data.symbols:
                row = m.get(sym, {}).get(bar_ts)
                if row is None:
                    continue
                v = ewma_var[sym]
                if v is None or v <= 0:
                    continue
                liq = self.liq_index.query(sym, now)
                if liq is None or liq["n_obs"] < LIQ_MIN_DAILY_OBS:
                    continue          # fail-closed — evrende KALIR, aday olmaz
                if (liq["median_daily_qv"] or 0.0) < self.liq_threshold:
                    continue
                sigma[sym] = math.sqrt(v)
                close_map[sym] = row[0]
                liq_pass.append(sym)
            # sigma çeyrekleri (havuz içi sıralama; üretim sıralaması DEĞİL —
            # yalnız eşleştirme katmanı)
            syms_sorted = sorted(liq_pass, key=lambda s: sigma[s])
            n = len(syms_sorted)
            buckets, edges = {1: [], 2: [], 3: [], 4: []}, []
            if n:
                edges = [sigma[syms_sorted[int(n * q)]] if int(n * q) < n
                         else sigma[syms_sorted[-1]] for q in (0.25, 0.5, 0.75)]
                for j, s in enumerate(syms_sorted):
                    q = min(4, 1 + int(4 * j / n)) if n > 1 else 2
                    buckets[q].append(s)
            pools[bar_ts] = {"now_ms": now, "n_pool": n, "sigma": sigma,
                             "close": close_map, "buckets": buckets,
                             "edges": edges}
            if progress_every and (i - start_bar_index) % progress_every == 0:
                print(f"matched_pool: bar {i}/{end_i} pool={n}", flush=True)
        return pools
