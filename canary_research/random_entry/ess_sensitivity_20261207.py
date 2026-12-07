#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ess_sensitivity_20261207.py — TALİMAT E §2.2: ESS DUYARLILIK PAKETİ.

AMAÇ: Görev 1'in k_eff ≈ 205 sonucunun (lag-14 kesim, yıl-detrend günlük
seri) kestirim yöntemine duyarlılığını sistematik ölçmek. 205 KESİN SAYI
DEĞİLDİR — bu paket k_eff'in (lag × kernel × agregasyon × bootstrap)
boyunca değişim aralığını üretir.

PAKET (talimat §2.2 maddeleri):
  1. LAG TARAMASI: kesim lag'ı 7/14/21/28/42 (ham + yıl-detrend günlük).
  2. KERNEL KARŞILAŞTIRMASI: (a) ilk-negatif kesim (Görev 1 yöntemi,
     temel), (b) dikdörtgen (lag'lere kadar tam ağırlık), (c) Bartlett
     ağırlıklı (w_k = 1 − k/(L+1)).
  3. AGREGASYON DUYARLILIĞI: günlük / 4h-bar / haftalık küme serileri.
  4. BLOK ÖRNEKLEME: (a) GÜN-BLOK bootstrap — günler birim olarak
     yeniden örneklenir → gün-içi çapraz-sembol eşzamanlılık (piyasa
     faktörü) KORUNUR; Politis-Romano durağan blok bootstrap
     (beklenen blok ℓ gün ∈ {7,14,28}); 4h seride ℓ ∈ {6,42} bar
     (1 gün / 1 hafta). (b) SEMBOL-KÜMELİ bootstrap — semboller
     yeniden örneklenir, her sembolün ZAMAN serisi bütün kalır
     (sembol-içi zaman bağımlılığı korunur; çapraz-sembol gün
     korelasyonu kırılır). (c) İKİ YÖNLÜ (sembol × zaman) küme
     bootstrap: TASARIM ONLY (PROPOSED) — raporda belgelendi.
  5. GÜÇ ÇAPRAZ-REFERANSI (PROPOSED): k_eff aralığı → Test B ilk-adım
     gücü aralığı. σ/δ/n/family DEĞİŞTİRİLMEDİ — yalnız k_eff varyasyonu.

KATI KURALLAR: ileri-getiri OKUNMAZ (yalnız flip ts/sembol/yön); YALNIZ
dev_core (Aşama A flip listesi — donmuş motor + 31.857 yeniden üretim
kapısı); holdout MÜHÜRLÜ; bağımsızlık varsayımıyla örneklem büyütme
YASAK (raporda açık); deterministik tohum.

Koşum: /usr/bin/python3 canary_research/random_entry/
ess_sensitivity_20261207.py --out <json>  (numpy 1.26 user-site; -I KULLANMA)
"""
import argparse
import datetime
import json
import math
import os

import numpy as np

FLIPS_JSON = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "live_chain_gap_flips_devcore_20261207.json")
FROZEN_COUNT_JSON = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "signal_count_only_20261207.json")
EXPECTED_FLIPS = 31857           # registry TC004 / K2 donmuş sayım
DAY_MS = 86_400_000
BAR_MS = 14_400_000
LAGS = [7, 14, 21, 28, 42]
SEED = 20261208

# donmuş A2 sabitleri (testb_power_realistic ile aynı; DEĞİŞTİRİLMEZ)
SIGMA = 16.737
Z0 = 2.2414
DELTA_C1 = 0.3023
DELTA_C2 = 0.4887


# ---- saf istatistik fonksiyonları (birim testli) ---------------------------
def autocorr(x, lag):
    """Merkezlenmiş otokorelasyon (deterministik, numpy)."""
    x = np.asarray(x, dtype=float)
    if len(x) <= lag:
        return 0.0
    xm = x - x.mean()
    denom = float((xm * xm).sum())
    if denom <= 0:
        return 0.0
    return float((xm[:-lag] * xm[lag:]).sum() / denom)


def sum_autocorr_firstneg(x, max_lag):
    """Görev 1 temel yöntemi: ilk NEGATIVE ρ'ya kadar toplam (≤ max_lag)."""
    s, k = 0.0, 1
    while k <= max_lag:
        r = autocorr(x, k)
        if r < 0:
            break
        s += r
        k += 1
    return s, k - 1


def sum_autocorr_rect(x, L):
    """Dikdörtgen kernel: lag 1..L TAM ağırlık (erken durdurma YOK)."""
    return sum(autocorr(x, k) for k in range(1, L + 1))


def sum_autocorr_bartlett(x, L):
    """Bartlett kernel: w_k = 1 − k/(L+1), k = 1..L."""
    return sum((1.0 - k / (L + 1.0)) * autocorr(x, k)
               for k in range(1, L + 1))


def k_eff(n_blocks, s):
    """N_eff = blok sayısı / (1 + 2·Σρ̂)."""
    return n_blocks / (1.0 + 2.0 * s)


def year_detrend(series, ids, epoch_unit_ms):
    """Yıl ortalaması çıkarılmış seri + yıl etiketleri."""
    years = np.array([datetime.datetime.fromtimestamp(
        i * epoch_unit_ms / 1000.0, datetime.timezone.utc).year
        for i in ids])
    out = np.array(series, dtype=float)
    for y in np.unique(years):
        m = years == y
        out[m] = out[m] - out[m].mean()
    return out, years


def stationary_block_bootstrap(x, mean_block, rng, n_rep, stat):
    """Politis-Romano durağan blok bootstrap (dairesel).

    Blok uzunlukları geometric(p = 1/mean_block); başlangıçlar rastgele.
    Gün-içi / blok-içi yapı (istatistiğin hesaplandığı birimlerin bütün
    kalması) KORUNUR — günler asla bölünmez.
    """
    n = len(x)
    x = np.asarray(x, dtype=float)
    p = 1.0 / float(mean_block)
    out = []
    for _ in range(n_rep):
        idx = []
        while len(idx) < n:
            start = rng.integers(0, n)
            L = rng.geometric(p)
            idx.extend((start + np.arange(L)) % n)
        idx = np.array(idx[:n])
        out.append(stat(x[idx]))
    return out


def quantiles(xs, qs=(0.05, 0.25, 0.5, 0.75, 0.95)):
    return {f"q{int(q * 100)}": round(float(np.quantile(xs, q)), 1)
            for q in qs}


def cond_sd(n, k):
    """Koşullu standart sapma (testb_power_realistic ile BİREBİR —
    küme/idio ağırlıkları 0.30/0.40, ölçüm hatası terimi 0.5/√n)."""
    return math.sqrt(SIGMA ** 2 * (0.30 / k + 0.40 / n) +
                     (0.5 / math.sqrt(n)) ** 2)


def first_step_power(delta, n, k):
    """Test B ilk-adım gücü (donmuş formül; testb_power_realistic ile
    aynı) — yalnız k varyasyonu, σ/δ/n DEĞİŞMEDİ."""
    return round(phi(delta / cond_sd(n, k) - Z0), 4)


def phi(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def load_flips():
    """Aşama A flip listesi (donmuş motor üretimi; sha256 + sayı kapıları)."""
    with open(FLIPS_JSON) as f:
        doc = json.load(f)
    gate = (doc["dev_core_flips_counted"] == EXPECTED_FLIPS
            == len(doc["flips"]))
    if not gate:
        raise SystemExit(
            f"ABORT: flip listesi kapısı FAIL ({doc['dev_core_flips_counted']}"
            f" / {len(doc['flips'])} != {EXPECTED_FLIPS})")
    with open(FROZEN_COUNT_JSON) as f:
        frozen = json.load(f)
    if frozen["cells"]["dev_core"]["raw_flips_total"] != EXPECTED_FLIPS:
        raise SystemExit("ABORT: donmuş sonuç JSON uyuşmaz")
    flips = [(s, int(t), int(d)) for s, t, d in doc["flips"]]
    return flips, doc["frozen_engine_sha256"]


def build_series(flips):
    """Günlük / 4h / haftalık küme serileri (+ yıl-detrend)."""
    day_counts = {}
    bar_counts = {}
    for _s, t, _d in flips:
        g = (t + BAR_MS) // DAY_MS                     # karar günü
        b = (t + BAR_MS) // BAR_MS                     # karar barı
        day_counts[g] = day_counts.get(g, 0) + 1
        bar_counts[b] = bar_counts.get(b, 0) + 1

    days = sorted(day_counts)
    d0, d1 = days[0], days[-1]
    T = d1 - d0 + 1
    cal = np.zeros(T)
    for g, c in day_counts.items():
        cal[g - d0] = c
    cal_det, _yrs = year_detrend(cal, range(d0, d1 + 1), DAY_MS)

    bars = sorted(bar_counts)
    b0, b1 = bars[0], bars[-1]
    TB = b1 - b0 + 1
    barcal = np.zeros(TB)
    for b, c in bar_counts.items():
        barcal[b - b0] = c
    barcal_det, _ = year_detrend(barcal, range(b0, b1 + 1), BAR_MS)

    # haftalık: d0'dan itibaren ardışık 7 günlük bloklar (tam haftalar;
    # artık günler atılır — belgeli). T=1941 → 277 tam hafta.
    n_weeks = T // 7
    weekly = cal[:n_weeks * 7].reshape(n_weeks, 7).sum(axis=1)
    weekly_det, _ = year_detrend(
        weekly, [d0 + 7 * w for w in range(n_weeks)], DAY_MS)

    return {
        "day_ids": days, "T_days": T, "k_days": len(days),
        "cal_raw": cal, "cal_detrend": cal_det,
        "TB_bars": TB, "k_bars": int((barcal > 0).sum()),
        "barcal_raw": barcal, "barcal_detrend": barcal_det,
        "n_weeks": n_weeks, "k_weeks": int((weekly > 0).sum()),
        "weekly_raw": weekly, "weekly_detrend": weekly_det,
    }


def kernel_grid(series_dict):
    """(agregasyon × kernel × lag) → Σρ̂ ve k_eff tablosu.

    k_eff paydası = BELİRGİN blok sayısı (flip taşıyan gün/bar/hafta) —
    Görev 1 tanımıyla aynı (k_eff = 1580/(1+2Σρ̂)); takvim sıfırları
    blok DEĞİLDİR. Takvim uzunluğu ayrı alanla taşınır."""
    n_blocks = {"daily": series_dict["k_days"],
                "4h": series_dict["k_bars"],
                "weekly": series_dict["k_weeks"]}
    cal_len = {"daily": series_dict["T_days"],
               "4h": series_dict["TB_bars"],
               "weekly": series_dict["n_weeks"]}
    series = {"daily": series_dict["cal_detrend"],
              "4h": series_dict["barcal_detrend"],
              "weekly": series_dict["weekly_detrend"]}
    raw = {"daily": series_dict["cal_raw"],
           "4h": series_dict["barcal_raw"],
           "weekly": series_dict["weekly_raw"]}
    out = {}
    for agg in ("daily", "4h", "weekly"):
        for ker in ("first_negative", "rectangular", "bartlett"):
            for L in LAGS:
                x = series[agg]
                if ker == "first_negative":
                    s, used = sum_autocorr_firstneg(x, L)
                elif ker == "rectangular":
                    s, used = sum_autocorr_rect(x, L), L
                else:
                    s, used = sum_autocorr_bartlett(x, L), L
                key = f"{agg}|{ker}|lag{L}"
                out[key] = {
                    "sum_autocorr": round(s, 4),
                    "k_eff": round(k_eff(n_blocks[agg], s), 1),
                    "truncation_used": used,
                    "n_blocks_distinct": int(n_blocks[agg]),
                    "calendar_length": int(cal_len[agg]),
                }
        # ham seri (yalnız first_negative, referans)
        s, used = sum_autocorr_firstneg(raw[agg], max(LAGS))
        out[f"{agg}|raw_first_negative|lag{max(LAGS)}"] = {
            "sum_autocorr": round(s, 4),
            "k_eff": round(k_eff(n_blocks[agg], s), 1),
            "truncation_used": used,
            "n_blocks_distinct": int(n_blocks[agg]),
            "calendar_length": int(cal_len[agg])}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    flips, frozen_sha = load_flips()
    sd = build_series(flips)

    # ---- 1+2+3: lag × kernel × agregasyon ızgarası ------------------------
    grid = kernel_grid(sd)
    # YENİDEN ÜRETİM KAPISI (fail-closed): Görev 1 tek-noktası —
    # günlük-detrend | ilk-negatif | lag14 → k_eff = 205 (±0,5)
    g1 = grid["daily|first_negative|lag14"]["k_eff"]
    if abs(g1 - 205.0) > 0.5:
        raise SystemExit(f"ABORT: Görev 1 yeniden üretimi FAIL — "
                         f"k_eff={g1} != 205±0.5")
    det_daily = [v["k_eff"] for k, v in grid.items()
                 if k.startswith("daily|") and "raw" not in k]
    all_keff = [v["k_eff"] for k, v in grid.items() if "raw" not in k]

    # ---- 4a: gün-blok / bar-blok durağan bootstrap ------------------------
    # Not: bootstrap'te payda SABİT (k_days=1580 / k_bars) — replikalar
    # yalnız Σρ̂ (bağımlılık yapısı) belirsizliğini değiştirir; aktif gün
    # oranı resample'da yaklaşık korunur (belgelendi).
    rng = np.random.default_rng(SEED)

    def stat_firstneg42(x):
        s, _ = sum_autocorr_firstneg(x, max(LAGS))
        return k_eff(sd["k_days"], s)

    def stat_firstneg42_bar(x):
        s, _ = sum_autocorr_firstneg(x, max(LAGS))
        return k_eff(sd["k_bars"], s)

    boot = {}
    for ell in (7, 14, 28):
        reps = stationary_block_bootstrap(
            sd["cal_detrend"], ell, rng, 2000, stat_firstneg42)
        boot[f"daily_block{ell}d"] = {
            "mean_block_days": ell, "n_rep": 2000,
            "k_eff_quantiles": quantiles(reps)}
    for ell in (6, 42):
        reps = stationary_block_bootstrap(
            sd["barcal_detrend"], ell, rng, 1000, stat_firstneg42_bar)
        boot[f"bar_block{ell}bars"] = {
            "mean_block_bars": ell,
            "block_meaning": "1 gün" if ell == 6 else "1 hafta",
            "n_rep": 1000, "k_eff_quantiles": quantiles(reps)}

    # ---- 4b: sembol-kümeli bootstrap (semboller yeniden örneklenir; her
    #      sembolün zaman serisi BÜTÜN kalır) --------------------------------
    by_symbol = {}
    for s, t, _d in flips:
        by_symbol.setdefault(s, []).append(t)
    syms = sorted(by_symbol)

    def symbol_boot(n_rep):
        out = []
        for _ in range(n_rep):
            pick = rng.choice(len(syms), size=len(syms), replace=True)
            day_c = {}
            for i in pick:
                for t in by_symbol[syms[i]]:
                    g = (t + BAR_MS) // DAY_MS
                    day_c[g] = day_c.get(g, 0) + 1
            days = sorted(day_c)
            T = days[-1] - days[0] + 1
            cal = np.zeros(T)
            for g, c in day_c.items():
                cal[g - days[0]] = c
            cal_d, _ = year_detrend(cal, range(days[0], days[-1] + 1),
                                    DAY_MS)
            s_, _u = sum_autocorr_firstneg(cal_d, max(LAGS))
            out.append(k_eff(len(days), s_))
        return out

    sym_reps = symbol_boot(500)
    boot["symbol_cluster"] = {
        "design": "semboller with-replacement; sembol-içi zaman serisi "
                  "bütün (zaman bağımlılığı KORUNUR); çapraz-sembol aynı-"
                  "gün korelasyonu KIRILIR — zaman-blok bootstrap'in "
                  "tamamlayıcısı",
        "n_rep": 500, "k_eff_quantiles": quantiles(sym_reps)}

    two_way_design = {
        "status": "PROPOSED (tasarım only — uygulanmadı)",
        "design": "İki yönlü küme yapısı (Cameron-Gelbach-Miller tarzı): "
                  "(1) ZAMAN katmanı: günler Politis-Romano bloklarıyla "
                  "yeniden örneklenir (gün-içi piyasa faktörü + günler-"
                  "arası bağımlılık korunur); (2) SEMBOL katmanı: sembol "
                  "başına flip ZAMAN DAMGALARI korunarak semboller "
                  "yeniden örneklenir. Tam iki yönlü sürüm her iki "
                  "katmanı iç içe örnekler (her replikada önce gün-"
                  "blokları, sonra sembol çekilişi) — çift sayım riski "
                  "nedeniyle varyans tahmini ayrı raporlanır. Amaç: "
                  "k_eff'in SEMBOL boyutu duyarsızlığını ölçmek.",
        "why_not_implemented": "hesap maliyeti (274 sembol × gün-blok "
                               "replikası) + yorum belirsizliği; tek "
                               "yönlü iki bootstrap (zaman-blok + sembol-"
                               "küme) aralığı zaten iki boyutu ayrı "
                               "ölçüyor",
    }

    # ---- 5: güç çapraz-başvurusu (PROPOSED; k YALNIZCA varyasyon) ---------
    n = len(flips)
    # Negatif Σρ̂ (anti-korelasyon; 1+2s < 0) k_eff ≤ 0 üretir — bu hücreler
    # güç hesabına GİRMEZ (fiziksel dışı etkin blok sayısı); ızgarada
    # görünür, burada açıkça dışlanır (uydurma/klamp YOK)
    positive_keff = [v for v in all_keff if v > 0]
    n_nonpositive = len(all_keff) - len(positive_keff)
    k_min = round(min(positive_keff), 1)
    k_max = round(max(positive_keff), 1)
    power_range = {
        "k_eff_min": k_min, "k_eff_max": k_max,
        "n_grid_cells_nonpositive_keff_excluded": n_nonpositive,
        "power_C1_at_kmin": first_step_power(DELTA_C1, n, k_min),
        "power_C1_at_kmax": first_step_power(DELTA_C1, n, k_max),
        "power_C2_at_kmin": first_step_power(DELTA_C2, n, k_min),
        "power_C2_at_kmax": first_step_power(DELTA_C2, n, k_max),
        "power_C1_at_205": first_step_power(DELTA_C1, n, 205),
        "power_C2_at_205": first_step_power(DELTA_C2, n, 205),
        "note": "σ/δ/n/family DEĞİŞMEDİ — yalnız k varyasyonu. Güç "
                "artırma girişimi DEĞİLDİR; donmuş A2 rapor sayıları "
                "korunur. Bağımsızlık varsayımıyla (k=1580) örneklem "
                "büyütme YASAK.",
    }

    out = {
        "date": "2026-12-08",
        "authority": "Talimat E §2.2 — ESS duyarlılık paketi (k_eff=205 "
                     "kesin sayı DEĞİL; duyarlılık aralığı)",
        "inputs": {
            "flips_source": FLIPS_JSON,
            "frozen_engine_sha256": frozen_sha,
            "n_flips": n,
            "reproduction_gate": "PASS (31.857; Aşama A + donmuş JSON)",
            "seed": SEED,
            "forward_returns_read": False,
            "scope": "YALNIZ dev_core; holdout MÜHÜRLÜ",
        },
        "series": {
            "T_calendar_days": sd["T_days"],
            "k_days_distinct": sd["k_days"],
            "TB_bars": sd["TB_bars"],
            "n_weeks_full": sd["n_weeks"],
        },
        "grid_kernel_lag_aggregation": grid,
        "k_eff_range": {
            "daily_detrended_only": [round(min(det_daily), 1),
                                     round(max(det_daily), 1)],
            "all_aggregations": [k_min, k_max],
            "note": "205 = günlük-detrend | first_negative | lag14 tek "
                    "nokta; ızgara bu sayının yöntem-duyarlılığını gösterir",
        },
        "bootstrap": boot,
        "two_way_cluster_design_PROPOSED": two_way_design,
        "power_cross_reference_PROPOSED": power_range,
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps({"k_eff_range": out["k_eff_range"],
                      "bootstrap_keys": {k: v.get("k_eff_quantiles")
                                         for k, v in boot.items()},
                      "power": power_range}, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
