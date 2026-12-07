#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ess_block_dependency_20261207.py — 1.580 günlük kümenin GERÇEK blok
bağımlılığı ve etkin örneklem (ESS) hesabı.

OPERATÖR TALİMATI (2026-12-07, Talimat D sonrası):
  1. 1.580 günlük kümenin gerçek blok bağımlılığı ve etkin örneklem hesabı.
  KISIT: YALNIZ dev_core; 113'lük birincil holdout ve ikincil holdout
  MÜHÜRLÜ — bu script onların sembol/dönemlerine DOKUNMAZ.

YÖNTEM (hesaplamaya girMEDEN önce sabitlendi):
  - Flip zaman damgaları: donmuş sayım motoru (signal_count_only_
    20261207.py, sha256 6fef8577…) DEĞİŞTİRİLMEDEN yeniden koşulur —
    deterministik yeniden üretim; toplam 31.857flip birebir doğrulama
    KAPISIDIR (uyuşmazlıkta ABORT). İleri-getiri/performans OKUNMAZ.
  - Blok bağımlılığı iki katmanda ölçülür:
      (i)  GÜN İÇİ çapraz-sembol eşzamanlılık: karar-barı küme boyut
           dağılımı (aynı 4h barında kaç sembol flip) — piyasa faktörü.
      (ii) GÜNLER ARASI seri bağımlılık: günlük flip sayısı serisinin
           (takvim, 0'lar dahil) otokorelasyonu — lag 1..14.
  - Trend kontrolü: devren evreni büyür (2019: 7 flip → 2024: 12.229);
    ham otokorelasyonu trend şişirir → HAM ve YIL-DETREND (yıl
    ortalaması çıkarılmış) seriler İKİSİ de raporlanır.
  - ESS (etkin örneklem):
        N_eff = T / (1 + 2·Σ_{k=1..K} ρ̂_k)
      K = ilk negatif otokorelasyona kadar (Bartlett kesimi); T = takvim
      gün sayısı. k_eff (blok sayısına düzeltme) = 1580 / (1 + 2·Σρ̂).
  - DUYARLILIK (PROPOSED — donmuş A2 sayıları DEĞİŞMEZ): k_eff ile
    Test B ilk-adım gücü yeniden hesaplanır.

Koşum: /usr/bin/python3 -I canary_research/random_entry/
ess_block_dependency_20261207.py --out <json>  (numpy 1.26)
"""
import argparse
import datetime
import importlib.util
import json
import math
import os

import numpy as np

# ---- donmuş motoru değiştirmeden yükle -------------------------------------
_ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "signal_count_only_20261207.py")
_spec = importlib.util.spec_from_file_location("official_engine", _ENGINE)
OFF = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(OFF)

MANIFEST = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "dev_holdout_split_manifest_v2_20261207.json")
FROZEN_COUNT_JSON = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "signal_count_only_20261207.json")
DEV_END_MS = OFF.DEV_END_MS
DAY_MS = OFF.DAY_MS
BAR_MS = OFF.BAR_MS

# donmuş A2 sabitleri (duyarlılık için; testb_power_realistic ile aynı)
SIGMA = 16.737
Z0 = 2.2414
DELTA_C1 = 0.3023
DELTA_C2 = 0.4887


# ---- saf istatistik fonksiyonları (birim testli) ----------------------------
def autocorr(x, lag):
    """Lag-k Pearson otokorelasyonu (seri ortalama-merkezli)."""
    x = np.asarray(x, dtype=float)
    if len(x) <= lag:
        return 0.0
    xm = x - x.mean()
    denom = float((xm * xm).sum())
    if denom == 0.0:
        return 0.0
    return float((xm[:-lag] * xm[lag:]).sum() / denom)


def sum_autocorr(x, max_lag=None):
    """Σρ̂_k, k=1..K; K = ilk negatif ρ'ya kadar (Bartlett kesimi),
    yoksa max_lag'e kadar. K hiçbir zaman max_lag'i aşmaz."""
    x = np.asarray(x, dtype=float)
    if max_lag is None:
        max_lag = min(len(x) // 4, 50)
    s = 0.0
    for k in range(1, max_lag + 1):
        r = autocorr(x, k)
        if r < 0.0:
            break
        s += r
    return s


def ess(x, max_lag=None):
    """N_eff = T / (1 + 2·Σρ̂). Beyaz gürültüde ≈ T; AR(1)'de
    teorik ≈ T(1−ρ)/(1+ρ)."""
    x = np.asarray(x, dtype=float)
    return len(x) / (1.0 + 2.0 * sum_autocorr(x, max_lag))


def phi(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def cond_sd(n, k):
    return math.sqrt(SIGMA ** 2 * (0.30 / k + 0.40 / n) +
                     (0.5 / math.sqrt(n)) ** 2)


def first_step_power(delta, n, k):
    return phi(delta / cond_sd(n, k) - Z0)


def quantiles(xs, qs=(0.25, 0.5, 0.75, 0.9, 0.95, 0.99)):
    if not len(xs):
        return {}
    a = np.asarray(xs, dtype=float)
    return {f"p{int(q * 100)}": round(float(np.quantile(a, q)), 2)
            for q in qs}


def day_id_of(ts):
    """Karar anı (bar kapanışı) UTC gün kimliği."""
    return (ts + BAR_MS) // DAY_MS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(MANIFEST) as f:
        m = json.load(f)
    syms = sorted(m["cells"]["dev_core"]["symbols"])   # YALNIZ dev_core

    # ---- deterministik yeniden üretim (birebir kapısı) ----------------------
    bar_cluster_sizes = []        # gün değil: KARAR BARI başına flip sayısı
    day_counts = {}               # karar günü → flip sayısı
    n_flips_total = 0
    for s in syms:
        loaded = OFF.load_symbol(s)
        if loaded is None:
            continue
        ts, close, qv = loaded
        flips, _st = OFF.count_flips(ts, close, qv, 0, DEV_END_MS)
        n_flips_total += len(flips)
        for t, _d in flips:
            bar_cluster_sizes.append(t)      # bar kimliği (ham)
            g = day_id_of(t)
            day_counts[g] = day_counts.get(g, 0) + 1

    with open(FROZEN_COUNT_JSON) as f:
        frozen = json.load(f)
    dev = frozen["cells"]["dev_core"]
    gate_total = dev["raw_flips_total"]
    if n_flips_total != gate_total:
        raise SystemExit(f"ABORT: yeniden üretim {n_flips_total} != "
                         f"dondurulmuş {gate_total}")
    k_days = dev["effective_clusters"]["distinct_decision_days"]
    if len(day_counts) != k_days:
        raise SystemExit(f"ABORT: gün kümesi {len(day_counts)} != {k_days}")

    # ---- (i) gün içi çapraz-sembol eşzamanlılık -----------------------------
    bc = np.bincount(np.array(bar_cluster_sizes) // BAR_MS)  # bar → flip sayısı
    bar_sizes = bc[bc > 0]
    within_bar = {
        "n_decision_bars": int(len(bar_sizes)),
        "flips_per_bar_mean": round(float(bar_sizes.mean()), 3),
        "flips_per_bar_median": float(np.median(bar_sizes)),
        "flips_per_bar_max": int(bar_sizes.max()),
        "flips_per_bar_quantiles": quantiles(bar_sizes),
        "poisson_dispersion_index": round(
            float(bar_sizes.var() / max(bar_sizes.mean(), 1e-9)), 3),
        "note": "aynı 4h karar barında kaç sembol flip — çapraz-sembol "
                "eşzamanlılık (piyasa faktörü); Poisson'da dispersiyon=1",
    }

    # ---- günlük seri (takvim, 0'lar dahil) ----------------------------------
    days = sorted(day_counts)
    d0, d1 = days[0], days[-1]
    T = d1 - d0 + 1
    cal = np.zeros(T, dtype=float)
    for g, c in day_counts.items():
        cal[g - d0] = c
    active = int((cal > 0).sum())
    day_sizes = cal[cal > 0]

    # yıl detrend: her yılın ortalaması çıkar (evren büyüme trendi)
    year_mean = {}
    years = []
    for i in range(T):
        y = datetime.datetime.fromtimestamp(
            (d0 + i) * DAY_MS / 1000, datetime.timezone.utc).year
        years.append(y)
    years = np.array(years)
    for y in np.unique(years):
        year_mean[int(y)] = float(cal[years == y].mean())
    cal_detrend = np.array([cal[i] - year_mean[int(years[i])]
                            for i in range(T)])

    # ---- (ii) günler arası seri bağımlılık -----------------------------------
    lags = list(range(1, 15))
    ac_raw = {k: round(autocorr(cal, k), 4) for k in lags}
    ac_det = {k: round(autocorr(cal_detrend, k), 4) for k in lags}

    def block_stats(x, label):
        s = sum_autocorr(x, max_lag=14)
        n_eff = ess(x, max_lag=14)
        return {
            "sum_autocorr_bartlett": round(s, 4),
            "n_eff_calendar_days": round(n_eff, 1),
            "k_eff_blocks": round(k_days / (1.0 + 2.0 * s), 1),
            "calendar_days_T": T,
        }

    raw_stats = block_stats(cal, "ham")
    det_stats = block_stats(cal_detrend, "detrend")

    # ---- 4h-bar küme serisi (ikincil görünüm) --------------------------------
    bar_days = np.array(bar_cluster_sizes) // BAR_MS
    b0, b1 = int(bar_days.min()), int(bar_days.max())
    TB = b1 - b0 + 1
    barcal = np.bincount(bar_days - b0, minlength=TB).astype(float)
    bar_ac_raw = {k: round(autocorr(barcal, k), 4) for k in lags[:7]}
    s_bar = sum_autocorr(barcal, max_lag=14)
    n_eff_bar = float(TB) / (1.0 + 2.0 * s_bar)

    # ---- duyarlılık: k_eff ile Test B gücü (PROPOSED) ------------------------
    n = n_flips_total
    k_eff_det = det_stats["k_eff_blocks"]
    sensitivity = {
        "frozen_k": k_days,
        "k_eff_detrended": k_eff_det,
        "power_C1_frozen_k": round(first_step_power(DELTA_C1, n, k_days), 4),
        "power_C2_frozen_k": round(first_step_power(DELTA_C2, n, k_days), 4),
        "power_C1_k_eff": round(first_step_power(DELTA_C1, n, k_eff_det), 4),
        "power_C2_k_eff": round(first_step_power(DELTA_C2, n, k_eff_det), 4),
        "note": "duyarlılık — donmuş A2 rapor sayıları DEĞİŞMEZ; k_eff "
                "yıl-detrend otokorelasyon düzeltmesiyle indirgenmiş "
                "etkin blok sayısıdır",
    }

    out = {
        "date": "2026-12-07",
        "authority": "operatör talimatı (Talimat D sonrası) — 1.580 günlük "
                     "kürenin gerçek blok bağımlılığı ve ESS hesabı; "
                     "YALNIZ dev_core; holdout hücreleri MÜHÜRLÜ",
        "reproduction_gate": {
            "engine": "signal_count_only_20261207.py (değiştirilmedi)",
            "flips_reproduced": n_flips_total,
            "flips_frozen": gate_total,
            "match": n_flips_total == gate_total,
            "days_reproduced": len(day_counts),
            "days_frozen": k_days,
        },
        "scope": {"cell": "dev_core", "n_symbols": len(syms),
                  "forward_returns_read": False},
        "within_day_cross_symbol": within_bar,
        "daily_series": {
            "calendar_days_T": T,
            "active_days": active,
            "active_fraction": round(active / T, 4),
            "flips_per_active_day_mean": round(float(day_sizes.mean()), 3),
            "flips_per_active_day_quantiles": quantiles(day_sizes),
            "flips_per_active_day_max": int(day_sizes.max()),
            "yearly_means": year_mean,
        },
        "serial_dependency": {
            "autocorr_raw": ac_raw,
            "autocorr_year_detrended": ac_det,
            "bar_series_autocorr_raw_lag1_7": bar_ac_raw,
        },
        "effective_sample_size": {
            "formula": "N_eff = T/(1+2·Σρ̂_k); k_eff = 1580/(1+2·Σρ̂_k); "
                       "K = ilk negatif ρ (Bartlett), ≤14",
            "raw": raw_stats,
            "year_detrended_primary": det_stats,
            "bar_series_n_eff": round(n_eff_bar, 1),
            "bar_series_T": TB,
        },
        "power_sensitivity_PROPOSED": sensitivity,
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
