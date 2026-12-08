#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Varyans-only pilot — Talimat F §3 (DEV-only, FILLED episode'lar).

Ön-kayıt: research_intelligence/variance_pilot_preregistration_20261208.md
(TC013 param_hash bileşeni). Episode kuralları §2 modülünden
(build_runs / split_run_by_exits / close_reason) — ayrı uygulama YOK.

YASAK (talimat §3): ortalama getiri, toplam kâr, PF, isabet oranı
(pozitif sayımı DAHİL), Sharpe, performans sıralaması. Seri merkezi
HİÇBİR çıktıda raporlanmaz; pozitif/negatif sayımı yapan kod yolu
YOKTUR (testler çıktı anahtarı taramasıyla güvence altına alır).

Kullanım:
  python3 variance_pilot_20261208.py \
      --brain-db REPLAY_BRAIN_DB --results-db REPLAY_RESULTS_DB \
      --run-id 1 --out variance_pilot.json
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

sys.path.insert(0, __file__.rsplit("/canary_research/", 1)[0])

from canary_research.random_entry.candidate_episodes_20261208 import (  # noqa: E402
    BAR_MS,
    DAY_MS,
    build_runs,
    close_reason,
    load_attempts,
    load_brain_records,
    load_candidates,
    load_trade_exits,
    split_run_by_exits,
)

SIGMA_OLD_FROZEN_PCT = 16.737     # Görev C V0 (n=12; A2.1 donmuş — DEĞİŞMEDİ)
BOOT_B = 2000
BOOT_SEED = 20261208
BLOCK_LENGTHS = (1, 2, 5, 10, 20, 40)
ACF_LAGS = 20
NW_WINDOWS = (5, 10, 20)
Z95 = 1.959963984540054


# ------------------------------------------------ Episode segmentasyonu (§2 uzlaşısı)

def episode_segments(cands, attempts, exits, grid_end_bar,
                     eval_bars, cand_dir_at):
    """§2 build_episodes ile BİREBİR segmentasyon; ek olarak her
    episode'un decision_id listesi ve giriş barı taşınır."""
    by_symbol = defaultdict(list)
    for symbol, direction, bar_ts, decision_id, _cycle_id in cands:
        by_symbol[symbol].append((bar_ts, direction, decision_id))
    episodes = []
    for symbol in sorted(by_symbol):
        ordered = sorted(by_symbol[symbol])
        for run in build_runs(ordered):
            boundaries = sorted(
                exits[did] for _b, _d, did in run
                if attempts[did][0] == "FILLED" and exits.get(did) is not None)
            segments = split_run_by_exits(run, boundaries)
            for idx, segment in enumerate(segments):
                if idx == len(segments) - 1:
                    reason = close_reason(
                        symbol, run[0][1], segment[-1][0], grid_end_bar,
                        eval_bars, cand_dir_at)
                else:
                    reason = "EXIT_SPLIT"
                episodes.append({
                    "symbol": symbol,
                    "direction": run[0][1],
                    "start_bar": segment[0][0],
                    "end_bar": segment[-1][0],
                    "close_reason": reason,
                    "decision_ids": [did for _b, _d, did in segment],
                })
    return episodes


# ------------------------------------------------ istatistik çekirdeği

def sample_variance(xs):
    """ddof=1 örneklem varyansı (merkez RAPORLANMAZ)."""
    n = len(xs)
    if n < 2:
        return None
    center = sum(xs) / n
    return sum((x - center) ** 2 for x in xs) / (n - 1)


def mad_scale(xs):
    """1,4826 ölçekli MAD (medyan RAPORLANMAZ)."""
    if not xs:
        return None
    xs_sorted = sorted(xs)
    n = len(xs_sorted)
    med = (xs_sorted[n // 2] if n % 2
           else (xs_sorted[n // 2 - 1] + xs_sorted[n // 2]) / 2)
    devs = sorted(abs(x - med) for x in xs)
    m = len(devs)
    mad = (devs[m // 2] if m % 2
           else (devs[m // 2 - 1] + devs[m // 2]) / 2)
    return 1.4826 * mad


def acf(xs, lag):
    """Merkezlenmiş seride lag-k otokorelasyon."""
    n = len(xs)
    if n <= lag:
        return None
    center = sum(xs) / n
    denom = sum((x - center) ** 2 for x in xs)
    if denom == 0:
        return None
    num = sum((xs[i] - center) * (xs[i + lag] - center)
              for i in range(n - lag))
    return num / denom


def ljung_box_q(xs, lags):
    """Ljung-Box Q istatistiği (p-değeri ÜRETİLMEZ; kritik değerle
    karşılaştırma raporlanır)."""
    n = len(xs)
    total = 0.0
    for k in range(1, lags + 1):
        rho = acf(xs, k)
        if rho is None:
            return None
        total += (rho * rho) / (n - k)
    return n * (n + 2) * total


def chi2_crit_approx(df, alpha):
    """Wilson-Hilferty yaklaşımıyla ki-kare kuantili (ETİKET: APPROX)."""
    z = _normal_quantile(1 - alpha)
    return df * (1 - 2 / (9 * df) + z * math.sqrt(2 / (9 * df))) ** 3


def _normal_quantile(p):
    """Acklam yaklaşımı — deterministik, bağımlılık YOK."""
    if p <= 0.0 or p >= 1.0:
        raise ValueError("p (0,1) aralığında olmalı")
    a = [-3.969683028665376e+01, 2.209460984245205e+02,
         -2.759285104469687e+02, 1.383577518672690e+02,
         -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02,
         -1.556989798598866e+02, 6.680131188771972e+01,
         -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01,
         -2.400758277161838e+00, -2.549732539343734e+00,
         4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01,
         2.445134137142996e+00, 3.754408661907416e+00]
    p_low = 0.02425
    if p < p_low:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4])
                * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3])
                               * q + 1)
    if p > 1 - p_low:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4])
                 * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3])
                                * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4])
            * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r
                                 + b[3]) * r + b[4]) * r + 1)


def variance_ci_chisquare(xs):
    """σ² için ki-kare CI (normallik varsayımı; APPROX kuantil)."""
    n = len(xs)
    s2 = sample_variance(xs)
    if s2 is None:
        return None
    return {
        "low": (n - 1) * s2 / chi2_crit_approx(n - 1, 0.025),
        "high": (n - 1) * s2 / chi2_crit_approx(n - 1, 0.975),
        "method": "chi-square (Wilson-Hilferty APPROX kuantil)",
    }


def _block_indices(n, block_len, rng):
    """Hareketli blok yeniden örnekleme indeksleri (tam bloklar)."""
    if block_len >= n:
        return list(range(n))
    starts = list(range(n - block_len + 1))
    out = []
    while len(out) < n:
        s = rng.choice(starts)
        out.extend(range(s, s + block_len))
    return out[:n]


def bootstrap_variance_ci(xs, block_len, b=BOOT_B, seed=BOOT_SEED):
    """s² için yüzde (2,5; 97,5) bootstrap CI — blok uzunluğu L."""
    n = len(xs)
    if n < 2:
        return None
    rng = random.Random(seed + block_len)
    stats = []
    for _ in range(b):
        idx = (_block_indices(n, block_len, rng) if block_len > 1
               else [rng.randrange(n) for _ in range(n)])
        s2 = sample_variance([xs[i] for i in idx])
        if s2 is not None:
            stats.append(s2)
    if not stats:
        return None
    stats.sort()
    def _pct(p):
        k = min(int(p * len(stats)), len(stats) - 1)
        return stats[k]
    return {"low": _pct(0.025), "high": _pct(0.975),
            "block_len": block_len, "b": len(stats)}


def ess_newey_west(xs, window):
    """Bartlett çekirdekli etkin örneklem: n/(1+2Σ(1−k/K)ρ_k)."""
    n = len(xs)
    if n < 2:
        return None
    total = 0.0
    for k in range(1, min(window, n - 1) + 1):
        rho = acf(xs, k)
        if rho is None:
            break
        total += (1 - k / (window + 1)) * rho
    denom = 1 + 2 * total
    if denom <= 0:
        return None
    return n / denom


def icc_one_way(values_by_group):
    """Tek-yol rastgele etkiler ICC (dengesiz kümeler)."""
    groups = [v for v in values_by_group.values() if len(v) >= 1]
    k = len(groups)
    n_total = sum(len(g) for g in groups)
    if k < 2 or n_total <= k:
        return None
    grand_center = sum(sum(g) for g in groups) / n_total
    msb = (sum(len(g) * (sum(g) / len(g) - grand_center) ** 2
               for g in groups)) / (k - 1)
    msw = (sum((x - sum(g) / len(g)) ** 2 for g in groups for x in g)
           ) / (n_total - k)
    if msb + msw == 0:
        return None
    m0 = (n_total - sum(len(g) ** 2 for g in groups) / n_total) / (k - 1)
    if msb + (m0 - 1) * msw == 0:
        return None
    return (msb - msw) / (msb + (m0 - 1) * msw)


def bartlett_test_homogeneity(values_by_group):
    """Bartlett K² varyans homojenlik testi (gruplar arası).
    p-değer ÜRETİLMEZ; istatistik + kritik değer (APPROX) raporlanır."""
    groups = [g for g in values_by_group.values() if len(g) >= 2]
    k = len(groups)
    if k < 2:
        return None
    n_total = sum(len(g) for g in groups)
    pooled = (sum((len(g) - 1) * sample_variance(g) for g in groups)
              / (n_total - k))
    if pooled <= 0:
        return None
    stat = ((n_total - k) * math.log(pooled)
            - sum((len(g) - 1) * math.log(sample_variance(g))
                  for g in groups))
    corr = (1 + (sum(1 / (len(g) - 1) for g in groups)
                 - 1 / (n_total - k)) / (3 * (k - 1)))
    stat_adj = stat / corr
    return {"statistic": stat_adj, "df": k - 1,
            "crit_050": chi2_crit_approx(k - 1, 0.05),
            "method": "Bartlett K^2 (APPROX kritik)"}


# ------------------------------------------------ veri yükleme

def load_trade_returns(conn, run_id):
    """FILLED işlem-episode getirileri (kapalı olanlar).

    Sansürlü işlemler (OPEN_AT_END) ÇIKARILIR — ön-kayıt §1. Veri
    kodlaması: sansürlünün exit_bar_ts grid sonuna taranmış, net
    alanları NULL'dır (2026-12-08; TC014 kaydı).

    Döndürür: (kayıt listesi, sansürlü sayısı). Kayıt:
    (decision_id, symbol, entry_bar_ts, exit_bar_ts, exit_reason,
     r_pct, k3_partial)
    """
    rows = []
    censored = 0
    for (decision_id, symbol, entry_bar_ts, exit_bar_ts, exit_reason,
         net_result, notional, k3_partial) in conn.execute(
            "SELECT decision_id, symbol, entry_bar_ts, exit_bar_ts,"
            " exit_reason, net_pnl, notional, k3_partial"
            " FROM replay_trades WHERE run_id = ?", (run_id,)):
        if exit_reason == "OPEN_AT_END":
            censored += 1
            continue
        if exit_bar_ts is None or net_result is None:
            raise SystemExit(
                f"KENDİNİ-KONTROL RED: kapalı işlemde boş alan "
                f"{decision_id} (exit/net)")
        if notional in (None, 0):
            raise SystemExit(
                f"KENDİNİ-KONTROL RED: notional geçersiz {decision_id}")
        rows.append((decision_id, symbol, int(entry_bar_ts),
                     int(exit_bar_ts), exit_reason,
                     100.0 * net_result / notional, int(k3_partial or 0)))
    rows.sort(key=lambda r: (r[2], r[0]))
    return rows, censored


# ------------------------------------------------ özetleme

def _day_key(bar_ts):
    return datetime.fromtimestamp((bar_ts + BAR_MS) / 1000.0,
                                  tz=timezone.utc).date().isoformat()


def summarize_returns(trades):
    """A bölümü: getiri serisi istatistikleri (merkez RAPORLANMAZ)."""
    xs = [t[5] for t in trades]
    n = len(xs)
    s2 = sample_variance(xs)
    out = {
        "n_closed_trade_episodes": n,
        "variance_pct2": s2,
        "sd_pct": math.sqrt(s2) if s2 is not None else None,
        "mad_scale_pct": mad_scale(xs),
        "variance_ci_chisquare": variance_ci_chisquare(xs),
        "bootstrap_block_length_sensitivity": {
            f"L{L}": bootstrap_variance_ci(xs, L) for L in BLOCK_LENGTHS},
        "acf_lags": {str(k): acf(xs, k) for k in
                     range(1, ACF_LAGS + 1)},
        "bartlett_bands": {"half_width": Z95 / math.sqrt(n)} if n else None,
        "ljung_box": {},
        "ess_newey_west": {f"K{K}": ess_newey_west(xs, K)
                           for K in NW_WINDOWS},
    }
    for lb_lags in (5, 10, 20):
        q = ljung_box_q(xs, lb_lags)
        out["ljung_box"][f"lags{lb_lags}"] = {
            "q": q,
            "crit_050": chi2_crit_approx(lb_lags, 0.05),
        } if q is not None else None

    by_symbol = defaultdict(list)
    for t in trades:
        by_symbol[t[1]].append(t[5])
    icc = icc_one_way(by_symbol)
    sym_sizes = [len(v) for v in by_symbol.values()]
    m_bar = n / len(by_symbol) if by_symbol else None
    design_effect = (1 + (m_bar - 1) * icc) if (icc is not None
                                                and m_bar) else None
    out["symbol_clustering"] = {
        "n_symbols": len(by_symbol),
        "icc_one_way": icc,
        "mean_cluster_size": m_bar,
        "design_effect": design_effect,
        "k_eff_symbol": (n / design_effect) if design_effect else None,
        "max_trades_one_symbol": max(sym_sizes) if sym_sizes else 0,
        "bartlett_variance_homogeneity":
            bartlett_test_homogeneity(by_symbol),
    }

    day_counts = Counter(_day_key(t[2]) for t in trades)
    days = sorted(day_counts)
    counts = [day_counts[d] for d in days]
    mean_c = sum(counts) / len(counts) if counts else None
    disp = ((sample_variance(counts) / mean_c)
            if (mean_c and len(counts) > 1) else None)
    overlapping = sum(
        1 for i in range(len(trades) - 1)
        if trades[i + 1][2] < trades[i][3])
    same_symbol_adjacent = sum(
        1 for i in range(len(trades) - 1)
        if trades[i + 1][1] == trades[i][1])
    out["time_clustering"] = {
        "n_entry_days": len(days),
        "max_trades_one_day": max(counts) if counts else 0,
        "dispersion_index": disp,
        "overlapping_trade_pairs": overlapping,
        "adjacent_same_symbol_pairs": same_symbol_adjacent,
        "adjacent_pairs_total": max(len(trades) - 1, 0),
    }
    out["k3_partial_share"] = (
        sum(t[6] for t in trades) / n) if n else None
    out["exit_reason_counts"] = dict(Counter(t[4] for t in trades))
    return out


def summarize_episode_stream(episodes):
    """B bölümü: TÜM episode'lar — sayım düzeyi bağımlılık (getiri YOK)."""
    day_counts = Counter(_day_key(e["start_bar"]) for e in episodes)
    counts = list(day_counts.values())
    total = sum(counts)
    k_eff_day = ((total * total) / sum(c * c for c in counts)
                 if counts else None)
    mean_c = total / len(counts) if counts else None
    disp = ((sample_variance(counts) / mean_c)
            if (mean_c and len(counts) > 1) else None)
    per_symbol = Counter(e["symbol"] for e in episodes)
    hhi = sum((c / total) ** 2 for c in per_symbol.values()) if total else None
    return {
        "n_episodes_total": len(episodes),
        "n_days_with_episodes": len(counts),
        "daily_count_dispersion_index": disp,
        "k_eff_day_episodes": k_eff_day,
        "herfindahl_symbol": hhi,
        "effective_n_symbols": (1 / hhi) if hhi else None,
        "ref_flip_stream_k_eff_day": 205,   # Görev 1 (karşılaştırma)
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Varyans-only pilot (Talimat F §3)")
    parser.add_argument("--brain-db", required=True)
    parser.add_argument("--results-db", required=True)
    parser.add_argument("--run-id", type=int, default=1)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    conn_res = sqlite3.connect(f"file:{args.results_db}?mode=ro", uri=True)
    conn_brain = sqlite3.connect(f"file:{args.brain_db}?mode=ro", uri=True)

    cands = load_candidates(conn_res, args.run_id)
    attempts = load_attempts(conn_res, args.run_id)
    exits = load_trade_exits(conn_res, args.run_id)
    (eval_bars, cand_dir_at, _cand_bar_of, _rej, _rej_empty,
     _n_rej) = load_brain_records(conn_brain)

    grid_end_bar = max(c[2] for c in cands)
    episodes = episode_segments(cands, attempts, exits, grid_end_bar,
                                eval_bars, cand_dir_at)
    trades, censored = load_trade_returns(conn_res, args.run_id)

    # kendi-kendini kontrol: her kapalı işlem bir episode'un içinde
    did_to_episode = {}
    for ep_idx, ep in enumerate(episodes):
        for did in ep["decision_ids"]:
            if did in did_to_episode:
                raise SystemExit(
                    f"KENDİNİ-KONTROL RED: aday iki episode'ta {did}")
            did_to_episode[did] = ep_idx
    orphan = [t[0] for t in trades if t[0] not in did_to_episode]
    if orphan:
        raise SystemExit(
            f"KENDİNİ-KONTROL RED: episodesuz işlem {orphan[:3]}")

    report = {
        "meta": {
            "preregistration": ("research_intelligence/"
                                "variance_pilot_preregistration_20261208.md"),
            "scope": "DEV (TC006 run_id; holdout mühürlü)",
            "run_id": args.run_id,
            "variance_only": True,
            "bootstrap_b": BOOT_B,
            "bootstrap_seed": BOOT_SEED,
            "n_censored_excluded": censored,
        },
        "returns_series": summarize_returns(trades),
        "episode_stream": summarize_episode_stream(episodes),
        "sigma_old_vs_new_separate": {
            "sigma_old_frozen": {
                "value_pct": SIGMA_OLD_FROZEN_PCT,
                "n": 12,
                "source": "Görev C V0 (A2.1 donmuş; DEĞİŞTİRİLMEDİ)",
                "unit_note": ("birim-koşullu karşılaştırma — getiri tabanı "
                              "Görev C teslimatında tanımlı"),
            },
            "sigma_new_estimate_pct": (
                math.sqrt(sample_variance([t[5] for t in trades]))
                if trades else None),
            "benimsenme": "YOK — yalnız kestirim (talimat §4)",
        },
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, sort_keys=True, indent=2, ensure_ascii=False)
    conn_res.close()
    conn_brain.close()
    print(f"OK trades={len(trades)} episodes={len(episodes)} "
          f"out={args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
