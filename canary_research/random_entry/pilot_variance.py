#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pilot_variance.py — §8 pilot: varyans / otokorelasyon / zaman-küme YALNIZ.

Talimat 2026-12-06 §8: "n=12'den hesaplanan σ'yı yeterli pilot sayma;
daha geniş tarihsel veriden yalnız varyans, otokorelasyon ve zaman-küme
ölçen ayrı pilot hesaplama hazırla (ortalama getiri / PnL / win rate /
performans sıralaması ÜRETMEZ)."

BU SCRIPT ÇIKARMAZ: ortalama getiri, medyan getiri, PnL, win rate,
sembol performans sıralaması. ÜRETİR: per-sembol ve havuzlanmış
varyans/otokorelasyon/varyans-oranı istatistikleri + erişilebilirlik
aralığı kataloğu (§4: sembol başına başlangıç/bitiş, çok-rejim kapsam).

Girdi: OHLC JSON dizinleri ({ts: [close,bv,qv,high,low,open]}) — v2
(güncel semboller) + delist arşivi (delist_archive_v1/ohlc_4d). Pencere
sonu 2026-12-05 (kapalı barlar; §4). Ortak sembol ÇAKIŞMASI reddedilir
(aynı sembol iki dizinde → hata; uydurma/birleştirme YOK).

Kullanım:
  python3 pilot_variance.py --ohlc-dir D1 [--ohlc-dir D2 ...]
      --out pilot_variance_20261206.json
"""

import argparse
import json
import math
import os
import statistics

BAR_MS = 4 * 3600 * 1000
DAY_MS = 24 * 3600 * 1000
BARS_PER_DAY = 6
WINDOW_END_TS = None  # --window-end ile aşılır (öntanımlı 2026-12-05)


def window_end_default():
    import datetime
    return int(datetime.datetime(
        2026, 12, 5, 23, 59, 59, 999999,
        tzinfo=datetime.timezone.utc).timestamp() * 1000)


def load_symbol_maps(dirs, window_end_ts):
    """Dizinler birleşimi → {sym: {ts: close}} (yalnız close; çakışma hata)."""
    merged = {}
    overlap = []
    for d in dirs:
        if not os.path.isdir(d):
            raise SystemExit(f"dizin yok: {d}")
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".json") or fn.startswith("_"):
                continue
            sym = fn[:-5]
            path = os.path.join(d, fn)
            with open(path) as f:
                raw = json.load(f)
            bars = {int(ts): float(v[0]) for ts, v in raw.items()
                    if int(ts) + BAR_MS - 1 <= window_end_ts
                    and float(v[0]) > 0}
            if not bars:
                continue
            if sym in merged:
                overlap.append(sym)
                continue
            merged[sym] = bars
    if overlap:
        raise SystemExit("sembol çakışması (iki dizinde aynı sembol — "
                         "birleştirme YOK): %s" % sorted(set(overlap)))
    return merged


def autocorr(xs, lag):
    n = len(xs)
    if n <= lag + 2:
        return None
    mu = sum(xs) / n
    var = sum((x - mu) ** 2 for x in xs) / n
    if var <= 0:
        return None
    num = sum((xs[i] - mu) * (xs[i + lag] - mu)
              for i in range(n - lag))
    return num / (var * (n - lag))


def symbol_stats(bars):
    """Bir sembolün varyans/otokorelasyon/zaman-küme istatistikleri.

    Getiri: log-close-to-close (üretim EWMA ile aynı temel). Günlük seri
    yalnız TAM günlerden (6 kapalı bar) — likidite kuralının gün
    tanımıyla tutarlı. ORTALAMA ÜRETİLMEZ.
    """
    ts_list = sorted(bars)
    closes = [bars[t] for t in ts_list]
    r4 = [math.log(closes[i] / closes[i - 1])
          for i in range(1, len(closes))]
    # tam gün günlük getiriler (gün = 6 bar; eksik gün ATLANIR)
    by_day = {}
    for t, c in zip(ts_list, closes):
        by_day.setdefault(t // DAY_MS, []).append(c)
    rday = []
    for d in sorted(by_day):
        cs = by_day[d]
        if len(cs) == BARS_PER_DAY:
            rday.append(sum(math.log(cs[i] / cs[i - 1])
                            for i in range(1, len(cs))))
    var4 = statistics.pvariance(r4) if len(r4) >= 3 else None
    vard = statistics.pvariance(rday) if len(rday) >= 3 else None
    r4_abs = [abs(x) for x in r4]
    out = {
        "n_bars": len(ts_list),
        "first_ts": ts_list[0], "last_ts": ts_list[-1],
        "n_full_days": len(rday),
        "var_4h": var4, "sigma_4h_pct": (math.sqrt(var4) * 100.0
                                         if var4 else None),
        "var_daily": vard, "sigma_daily_pct": (math.sqrt(vard) * 100.0
                                               if vard else None),
        "autocorr_4h": {str(lag): autocorr(r4, lag)
                        for lag in range(1, 7)},
        "autocorr_daily": {str(lag): autocorr(rday, lag)
                           for lag in range(1, 6)},
        "autocorr_abs_4h": {str(lag): autocorr(r4_abs, lag)
                            for lag in range(1, 7)},
    }
    # varyans oranı VR6 = var(günlük) / (6·var(4h)) — zaman-küme /
    # gün-içi bağımlılık ölçüsü (1'den büyük → kümelenme)
    out["variance_ratio_6"] = (vard / (6.0 * var4)
                               if var4 and var4 > 0 and vard else None)
    return out


def pooled(stats):
    """Semboller-arası dağılım özetleri (medyan/çeyrek) — sıralama YOK."""

    def dist(key):
        vals = sorted(s[key] for s in stats if s.get(key) is not None)
        if not vals:
            return None

        def q(p):
            pos = p * (len(vals) - 1)
            lo = int(pos)
            hi = min(lo + 1, len(vals) - 1)
            return round(vals[lo] * (1 - (pos - lo))
                         + vals[hi] * (pos - lo), 8)
        return {"n": len(vals), "p25": q(0.25), "median": q(0.5),
                "p75": q(0.75)}

    out = {"n_symbols": len(stats),
           "sigma_4h_pct": dist("sigma_4h_pct"),
           "sigma_daily_pct": dist("sigma_daily_pct"),
           "variance_ratio_6": dist("variance_ratio_6")}
    for ac in ("autocorr_4h", "autocorr_daily", "autocorr_abs_4h"):
        out[ac] = {}
        lags = stats[0][ac].keys() if stats else []
        for lag in lags:
            vals = sorted(s[ac][lag] for s in stats
                          if s[ac].get(lag) is not None)
            if vals:
                out[ac][lag] = round(statistics.median(vals), 6)
    return out


def coverage(merged):
    """§4 kapsam: yıl bazlı sembol varlığı + medyan günlük varyans
    (YALNIZ varyans — getiri düzeyi YOK) + listelenme/bitiş yaşam döngüsü
    sayıları. Çok-rejim kapsam kanıtı: yıl yıl değişen volatilite
    (varyans) dağılımı + delist/listelenme dalgaları görünür."""
    import datetime
    years = {}

    def year_of(ts):
        return str(datetime.datetime.fromtimestamp(
            ts / 1000, datetime.timezone.utc).year)

    for sym, bars in merged.items():
        by_day = {}
        for t, c in sorted(bars.items()):
            by_day.setdefault(t // DAY_MS, []).append(c)
        rday = {}
        for d in sorted(by_day):
            cs = by_day[d]
            if len(cs) == BARS_PER_DAY:
                rday[d] = sum(math.log(cs[i] / cs[i - 1])
                              for i in range(1, len(cs)))
        if not rday:
            continue
        days = sorted(rday)
        first_d, last_d = days[0], days[-1]
        # yıl → bu sembolün o yıldaki tam günleri + günlük varyansı
        by_year = {}
        for d in days:
            by_year.setdefault(year_of(d * DAY_MS), []).append(rday[d])
        for yr, rets in by_year.items():
            y = years.setdefault(yr, {"symbols_with_data": 0,
                                      "full_days": 0,
                                      "var_daily_list": [],
                                      "new_listings": 0, "endings": 0})
            y["symbols_with_data"] += 1
            y["full_days"] += len(rets)
            if len(rets) >= 3:
                y["var_daily_list"].append(statistics.pvariance(rets))
        years.setdefault(year_of(first_d * DAY_MS),
                         {"symbols_with_data": 0, "full_days": 0,
                          "var_daily_list": [], "new_listings": 0,
                          "endings": 0})["new_listings"] += 1
        years.setdefault(year_of(last_d * DAY_MS),
                         {"symbols_with_data": 0, "full_days": 0,
                          "var_daily_list": [], "new_listings": 0,
                          "endings": 0})["endings"] += 1
    out = {}
    for yr in sorted(years):
        y = years[yr]
        out[yr] = {
            "symbols_with_data": y["symbols_with_data"],
            "full_days": y["full_days"],
            "median_var_daily": (round(statistics.median(
                y["var_daily_list"]), 10) if y["var_daily_list"] else None),
            "new_listings": y["new_listings"],
            "data_endings": y["endings"],
            "note": "data_endings = son veri günü bu yılda olan semboller "
                    "(delist GÖSTERGESİ, kesin tarih değil)",
        }
    return out


def main():
    global WINDOW_END_TS
    ap = argparse.ArgumentParser()
    ap.add_argument("--ohlc-dir", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--window-end", default=None,
                    help="ISO tarih (öntanımlı 2026-12-05)")
    ap.add_argument("--ranges-out", default=None,
                    help="sembol başına erişilebilir aralık kataloğu (JSON)")
    args = ap.parse_args()
    if args.window_end:
        import datetime
        dt = datetime.datetime.fromisoformat(args.window_end).replace(
            tzinfo=datetime.timezone.utc)
        end_ts = int(dt.timestamp() * 1000)
    else:
        end_ts = window_end_default()
    WINDOW_END_TS = end_ts

    merged = load_symbol_maps(args.ohlc_dir, end_ts)
    print(f"semboller: {len(merged)} (pencere sonu ts={end_ts})")
    stats = {}
    for i, sym in enumerate(sorted(merged)):
        stats[sym] = symbol_stats(merged[sym])
        if (i + 1) % 100 == 0:
            print(f"  {i+1}/{len(merged)} sembol işlendi", flush=True)

    all_stats = list(stats.values())
    result = {
        "date": "2026-12-06",
        "instruction": "Talimat B §8 — varyans/otokorelasyon/zaman-küme "
                       "pilotu (ortalama getiri/PnL/win rate/sıralama YOK)",
        "window_end_ts": end_ts,
        "ohlc_dirs": args.ohlc_dir,
        "pooled": pooled(all_stats),
        "coverage_by_year": coverage(merged),
        "hold_note": "işlem-düzeyi σ türetimi mme_mu_alt scriptinde "
                     "(σ_4h × sqrt(tutuş barları)); burada YOK",
    }
    with open(args.out, "w") as f:
        json.dump(result, f, indent=1, sort_keys=True)
    ranges = {sym: {"first_ts": s["first_ts"], "last_ts": s["last_ts"],
                    "n_bars": s["n_bars"], "n_full_days": s["n_full_days"]}
              for sym, s in stats.items()}
    ranges_path = args.ranges_out or args.out.replace(
        ".json", "_ranges.json")
    with open(ranges_path, "w") as f:
        json.dump({"window_end_ts": end_ts, "symbols": ranges}, f,
                  indent=1, sort_keys=True)
    print("yazıldı:", args.out, "+", ranges_path)
    print(json.dumps(result["pooled"], indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
