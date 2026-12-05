"""multiple_testing.py — çoklu test ve overfitting düzeltmeleri.

GÖREV 12 §7.6(d). Yöntemler (protokol §multiple_testing_methods):
  - BH (Benjamini-Hochberg 1995) ve BY (Benjamini-Yekutieli 2001) FDR
  - Romano-Wolf (2005) stepdown — aile düzeyi FWER, bootstrap tabanlı
  - Hansen SPA (2005) / White Reality Check (2000) — baseline'lara karşı
  - Deflated Sharpe Ratio (Bailey & López de Prado 2014)
  - PBO/CSCV (Bailey, Borwein, López de Prado, Zhu 2017)

Her yöntemin varsayımı ve yetersizliği raporda ayrıca yazılır; p-değeri
tek başına edge kanıtı DEĞİLDİR (protokol §alpha_and_corrections).
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from .bootstrap import pw_block_length, stationary_bootstrap_indices
from .stats_core import mean, normal_cdf, normal_ppf, sd, variance

# ---- FDR: Benjamini-Hochberg / Benjamini-Yekutieli ---------------------------

def bh_fdr(pvalues: Sequence[float], *, q: float = 0.05) -> dict:
    """BH prosedürü. Dönüş: {reject: [indisler], thresholds, n, q}."""
    n = len(pvalues)
    if n == 0:
        return {"reject": [], "thresholds": [], "n": 0, "q": q}
    order = sorted(range(n), key=lambda i: pvalues[i])
    reject = []
    thresholds = [None] * n
    k_max = 0
    for rank, i in enumerate(order, start=1):
        thr = rank * q / n
        thresholds[i] = thr
        if pvalues[i] <= thr:
            k_max = max(k_max, rank)
    if k_max > 0:
        # step-up: en küçük k'ya kadar tüm sıralı p'ler reddedilir
        reject = sorted(order[:k_max])
    return {"reject": reject, "thresholds": thresholds, "n": n, "q": q}


def _harmonic(n: int) -> float:
    return sum(1.0 / k for k in range(1, n + 1))


def by_fdr(pvalues: Sequence[float], *, q: float = 0.05) -> dict:
    """BY — bağımlılık için korumalı FDR (q / H(n) eşiğiyle BH)."""
    n = len(pvalues)
    if n == 0:
        return {"reject": [], "n": 0, "q": q, "correction": "BY"}
    c_n = _harmonic(n)
    res = bh_fdr(pvalues, q=q / c_n)
    res["correction"] = "BY"
    res["c_n"] = round(c_n, 6)
    return res


# ---- Romano-Wolf stepdown (bootstrap tabanlı FWER) ----------------------------

def romano_wolf(statistics: Sequence[float],
                series_list: Sequence[Sequence[float]],
                *, rng, replicates: int = 1000,
                alpha: float = 0.05) -> dict:
    """Romano-Wolf stepdown — çoklu test ailesi FWER kontrolü.

    Parametreler:
      statistics: her hipotez için gözlenen test istatistiği (büyük =
                  daha 'anlamlı'; ör. t-istatistiği)
      series_list: her hipotezin getiri serisi (aynı uzunluk; paired
                   stationary bootstrap ortak blokları korur)
    Yöntem: (1) istatistikleri sırala (büyükten küçüğe);
            (2) her adımda kalan hipotezlerin TÜM merkezlenmiş
                bootstrap istatistiklerinin maksimumumu ile eşik kur;
            (3) eşik altında kalan en büyük istatistikte dur.
    """
    m = len(statistics)
    if m == 0:
        return {"reject": [], "pvals_adj": [], "alpha": alpha,
                "replicates": replicates}
    n = min(len(s) for s in series_list)
    if n < 2:
        return {"reject": [], "pvals_adj": [None] * m, "alpha": alpha,
                "replicates": replicates, "reason": "n<2"}
    # merkezlenmiş seriler (H0: beklenen değer 0 — test istatistiği
    # mean/se şeklinde yeniden hesaplanır)
    def tstat(xs):
        if len(xs) < 2:
            return 0.0
        s = sd(xs)
        if s <= 1e-300:
            return 0.0
        return mean(xs) / (s / math.sqrt(len(xs)))

    obs = list(statistics)
    order = sorted(range(m), key=lambda i: -obs[i])
    block = max(pw_block_length(s) for s in series_list)
    # H0 merkezlenmiş seriler (bootstrap null dağılımı için)
    centered = [[x - mean(s) for x in s] for s in series_list]
    # bootstrap maksimumum dağılımı (adım adım daralan aile)
    pvals_adj = [None] * m
    reject = []
    remaining = list(order)
    while remaining:
        fam = remaining
        boot_max = []
        for _ in range(int(replicates)):
            idx = stationary_bootstrap_indices(rng, n, block)
            vals = []
            for h in fam:
                s = centered[h]
                vals.append(tstat([s[i] for i in idx]))
            boot_max.append(max(vals))
        boot_max.sort()
        k = len(boot_max)
        crit = boot_max[min(k - 1, int(math.ceil((1 - alpha) * k)) - 1)]
        best = fam[0]
        if obs[best] > crit:
            reject.append(best)
            pvals_adj[best] = _boot_pval(obs[best], boot_max)
            remaining = remaining[1:]
        else:
            # stepdown: bu en büyüğü bile geçemedi → kalan hepsi geçemedi
            for h in remaining:
                pvals_adj[h] = _boot_pval(obs[h], boot_max)
            remaining = []
    return {"reject": sorted(reject), "pvals_adj": pvals_adj,
            "alpha": alpha, "replicates": int(replicates),
            "method": "romano_wolf_stepdown"}


def _boot_pval(obs_val: float, boot_dist: Sequence[float]) -> float:
    """Bootstrap maksimumum dağılımından tek taraflı p-değeri."""
    if not boot_dist:
        return 1.0
    cnt = sum(1 for b in boot_dist if b >= obs_val)
    return (cnt + 1) / (len(boot_dist) + 1)


# ---- Hansen SPA / White Reality Check -----------------------------------------

def hansen_spa(candidate: Sequence[float],
               baselines: Sequence[Sequence[float]],
               *, rng, replicates: int = 2000) -> dict:
    """Hansen (2005) SPA — adayın baseline'lara karşı üstünlüğü.

    Avantaj serileri: d_b,t = r_c,t - r_b,t (aday lehine pozitif).
    H0: max_b E[d_b]/sd_b <= 0 (aday hiçbir baseline'dan üstün değil).
    İstatistik: V = max_b sqrt(n) * mean(d_b) / sd(d_b)  — büyük değer
    aday lehine. p-değeri: H0 merkezli stationary bootstrap'tan
    P(max_b V_b* >= V).

    candidate, baselines: aynı uzunlukta dönem getiri serileri.
    Dönüş: {spa_pval, best_baseline, v_stat, replicates, method}.

    KISIT (raporda yazılır): Hansen'in varyans-düzeltme terimi
    (ω̂², Eq. 9) basitleştirilmiştir — studentizasyon örneklem sd ile
    yapılmıştır; ağır kuyrukta p-değeri iyimser olabilir.
    """
    n = len(candidate)
    if n < 3 or not baselines:
        return {"spa_pval": None, "reason": "yetersiz veri",
                "method": "hansen_spa"}
    for b in baselines:
        if len(b) != n:
            raise ValueError("hansen_spa: seri uzunlukları eşit değil")
    # avantaj serileri (aday lehine pozitif)
    d = [[candidate[t] - b[t] for t in range(n)] for b in baselines]
    # gözlenen istatistik: max_b sqrt(n) mean/sd
    def _stat(series_list):
        best_v = None
        best_i = None
        for i, xs in enumerate(series_list):
            s2x = variance(xs) if len(xs) > 1 else 0.0
            if s2x <= 1e-300:
                continue
            v = math.sqrt(n) * mean(xs) / math.sqrt(s2x)
            if best_v is None or v > best_v:
                best_v, best_i = v, i
        return best_v, best_i
    v, best = _stat(d)
    if v is None:
        return {"spa_pval": 1.0, "best_baseline": None, "v_stat": 0.0,
                "method": "hansen_spa", "reason": "sifir varyans"}
    # H0 merkezli bootstrap (ortak indeksler — eşzamanlılık korunur)
    centered = [[val - mean(xser) for val in xser] for xser in d]
    block = max(pw_block_length(xser) for xser in d)
    cnt = 0
    for _ in range(int(replicates)):
        idx = stationary_bootstrap_indices(rng, n, block)
        samples = [[xser[i] for i in idx] for xser in centered]
        bv, _ = _stat(samples)
        if bv is not None and bv >= v:
            cnt += 1
    pval = (cnt + 1) / (int(replicates) + 1)
    return {"spa_pval": pval, "best_baseline": best, "v_stat": round(v, 6),
            "replicates": int(replicates), "method": "hansen_spa",
            "cross_check": "White Reality Check (2000) = aynı prosedur "
                           "H0 merkezlemesiz; raporda ayrıca raporlanır"}


# ---- Deflated Sharpe Ratio -----------------------------------------------------

def sharpe_ratio(returns: Sequence[float], *, periods_per_year: int = 6 * 365
                 ) -> float:
    """4h barlar için yıllıklandırılmış Sharpe (periyot sayısı config)."""
    if len(returns) < 2:
        return 0.0
    s = sd(returns)
    if s <= 1e-300:
        return 0.0
    return mean(returns) / s * math.sqrt(periods_per_year)


def expected_max_sharpe(n_trials: int, sr_var: float) -> float:
    """E[max SR] ≈ sqrt(sr_var) * ((1-γ)*Φ⁻¹(1-1/N) + γ*Φ⁻¹(1-1/(N·e)))
    γ = Euler-Mascheroni. N=1 → 0."""
    if n_trials <= 1:
        return 0.0
    gamma = 0.5772156649015329
    z1 = normal_ppf(1.0 - 1.0 / n_trials)
    z2 = normal_ppf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(max(sr_var, 0.0)) * ((1.0 - gamma) * z1 + gamma * z2)


def deflated_sharpe(observed_sr: float, n_obs: int, n_trials_eff: float,
                    *, sr_var: float | None = None,
                    skew: float = 0.0, kurtosis: float = 0.0
                    ) -> dict:
    """DSR (Bailey & López de Prado 2014).

    UYARI (birim): observed_sr PERİYOT-SR olmalıdır (yıllıklandırılmış
    DEĞİL — sr_per_period = mean/sd per bar). SR'ın kendi tahmini
    belirsizliği (Lo 2002, 3. moment düzeltmeli):
      var(SR) ≈ (1 - skew*SR + (kurtosis/4)*SR²) / (n-1)
    DSR = Φ( (SR_obs - SR₀) / sqrt(var(SR)) )
    SR₀ = E[max SR | N etkin deneme] (Bailey-LdP 2014, Eq. 4).
    """
    if n_obs < 2:
        return {"dsr": None, "reason": "n<2", "method": "DSR"}
    if sr_var is None:
        sr_var = max(1e-12, (1.0 - skew * observed_sr
                             + (kurtosis / 4.0) * observed_sr ** 2)
                     / (n_obs - 1))
    sr0 = expected_max_sharpe(max(1, int(round(n_trials_eff))), sr_var)
    denom = math.sqrt(max(sr_var, 1e-300))
    z = (observed_sr - sr0) / denom
    return {"dsr": normal_cdf(z), "sr0_max_expected": round(sr0, 8),
            "z": round(z, 6), "sr_var": sr_var, "n_obs": n_obs,
            "n_trials_eff": n_trials_eff, "method": "DSR"}


# ---- PBO / CSCV ----------------------------------------------------------------

def pbo_cscv(returns_matrix: Sequence[Sequence[float]], *, n_splits: int = 8,
             rng=None) -> dict:
    """Combinatorially Symmetric Cross-Validation PBO (López de Prado 2018
    §11 — Bailey et al. 2017).

    returns_matrix: (deneme × dönem) getiri matrisi (deneme başına ortalama
    dönem getiri serisi). n_splits çift olmalı (S). Her kombinasyon:
    matris satır/sütun bloklarına bölünür; yarısı IS, yarısı OOS;
    IS'te en iyi deneme seçilir, OOS'taki lig sırası logit ile ölçülür.
    PBO = IS-en-iyinin OOS alt yarıya düşme oranı. Saf gürültüde ≈ 0.5.

    Dönüş: {pbo, logits, n_combinations, n_splits, method}.
    """
    m = len(returns_matrix)
    n = len(returns_matrix[0]) if m else 0
    if m < 2 or n < 2 * n_splits:
        return {"pbo": None, "reason": "yetersiz boyut", "method": "PBO/CSCV"}
    if n_splits % 2:
        raise ValueError("pbo_cscv: n_splits cift olmali")
    # blok boyutu
    b = n // n_splits
    blocks = [list(range(i * b, (i + 1) * b)) for i in range(n_splits)]
    from itertools import combinations
    half = n_splits // 2
    logits = []
    for is_blocks in combinations(range(n_splits), half):
        oos_blocks = [i for i in range(n_splits) if i not in is_blocks]
        is_idx = [t for blk in is_blocks for t in blocks[blk]]
        oos_idx = [t for blk in oos_blocks for t in blocks[blk]]
        is_means = [mean([returns_matrix[i][t] for t in is_idx])
                    for i in range(m)]
        oos_means = [mean([returns_matrix[i][t] for t in oos_idx])
                     for i in range(m)]
        best_is = max(range(m), key=lambda i: is_means[i])
        # OOS sırası: en iyi = 1. sıra
        order = sorted(range(m), key=lambda i: -oos_means[i])
        rank = order.index(best_is) + 1
        # Bailey et al. (2017) kuralı: ω = KÖTÜ-UÇTAN göreli sıra
        # (rank=1 en kötü OOS). ω<0.5 (λ<0) = IS-en-iyi OOS alt yarıda.
        omega = (m + 1.0 - rank) / (m + 1.0)
        if omega <= 0.0 or omega >= 1.0:
            continue
        logits.append(math.log(omega / (1.0 - omega)))
    if not logits:
        return {"pbo": None, "reason": "gecerli kombinasyon yok",
                "method": "PBO/CSCV"}
    # PBO: logit < 0 (OOS alt yarı) oranı
    pbo = sum(1 for l in logits if l < 0.0) / len(logits)
    return {"pbo": pbo, "n_combinations": len(logits),
            "n_splits": n_splits, "logit_median": round(
                sorted(logits)[len(logits) // 2], 4),
            "method": "PBO/CSCV (Bailey-Borwein-LdP-Zhu 2017)"}
