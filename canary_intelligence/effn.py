"""effn.py — etkin örneklem (effective N) tahmini.

GÖREV 12 §7.6(e): bağımlılık kaynakları — LONG/SHORT ayna gözlemleri,
örtüşen pozisyonlar, zaman kümelenmesi, BTC faktörü, korelasyonlu
altcoinler, eşzamanlı sembollerde aynı strateji.

Yöntemler (protokolde sabit):
  1) özilinti tabanlı: N_eff = N / (1 + 2*sum(rho_k)) (k=1..K; ilk
     negatif kesme kuralıyla; üst sınır N)
  2) ortalama pairwise korelasyon tabanlı (deneme ailesi için):
     N_eff = N / (1 + (N-1)*rho_bar)   [DSR bağlamı; Bailey & López
     de Prado (2014)]
  3) küme sayımı: eşzamanlı/örtüşen gözlem kümeleri → N_eff = kümeler
     kuralıyla alt tahmin (kümeler arası bağımsız varsayımı YAZILIR)
"""
from __future__ import annotations

from collections.abc import Sequence

from .stats_core import autocorr, mean


def eff_n_autocorr(xs: Sequence[float], *, max_lag: int | None = None
                   ) -> dict:
    """Özilinti düzeltmeli etkin N (zaman kümelenmesi).

    rho toplamı ilk ardışık negatif çifte kadar alınır (aşırı tahmini
    önler); sonuç [1, N] aralığına kırpılır.
    """
    n = len(xs)
    if n < 3:
        return {"n": n, "eff_n": float(n), "rho_sum": 0.0, "method":
                "autocorr", "note": "n<3 — düzeltme yok"}
    if max_lag is None:
        max_lag = min(n // 4, 20)
    total = 0.0
    lags_used = 0
    for k in range(1, max_lag + 1):
        r = autocorr(xs, k)
        if r < 0 and k > 1:
            break
        total += r
        lags_used += 1
    denom = 1.0 + 2.0 * total
    eff = n / denom if denom > 0 else 1.0
    eff = max(1.0, min(float(n), eff))
    return {"n": n, "eff_n": eff, "rho_sum": round(total, 6),
            "lags_used": lags_used, "method": "autocorr_first_negative"}


def eff_n_pairwise(series_list: Sequence[Sequence[float]]) -> dict:
    """Aile düzeyi etkin deneme sayısı (ortalama pairwise Pearson).

    N_eff = N / (1 + (N-1)*rho_bar); rho_bar = |korelasyon| ortalaması
    DEĞİL, işaretli ortalama (protokol §trial_registry).
    """
    m = len(series_list)
    if m < 2:
        return {"n_series": m, "eff_n": float(m), "rho_bar": None,
                "method": "pairwise"}
    n = min(len(s) for s in series_list)
    rhos = []
    from .stats_core import pearson
    for i in range(m):
        for j in range(i + 1, m):
            a, b = list(series_list[i][-n:]), list(series_list[j][-n:])
            try:
                rhos.append(pearson(a, b))
            except ValueError:
                continue
    if not rhos:
        return {"n_series": m, "eff_n": float(m), "rho_bar": None,
                "method": "pairwise"}
    rho_bar = mean(rhos)
    denom = 1.0 + (m - 1) * rho_bar
    eff = m / denom if denom > 1e-12 else 1.0
    eff = max(1.0, min(float(m), eff))
    return {"n_series": m, "eff_n": eff, "rho_bar": round(rho_bar, 6),
            "n_pairs": len(rhos), "method": "pairwise_signed_mean"}


def eff_n_clusters(intervals: Sequence[tuple[int, int]]) -> dict:
    """Örtüşen zaman aralıklarından (start, end) küme sayımı.

    Aynı kümedeki gözlemler eşzamanlı/örtüşen kabul edilir; küme başına
    bir etkin gözlem sayılır (konservatif alt tahmin). Dönüş:
    {n_intervals, n_clusters, eff_n, max_overlap, method}.
    """
    if not intervals:
        return {"n_intervals": 0, "n_clusters": 0, "eff_n": 0.0,
                "max_overlap": 0, "method": "interval_cluster"}
    ivs = sorted((int(a), int(b)) for a, b in intervals)
    clusters = 0
    cur_end = None
    max_overlap = 1
    events = []
    for a, b in ivs:
        events.append((a, 1))
        events.append((b, -1))
    events.sort()
    depth = 0
    for _, d in events:
        depth += d
        max_overlap = max(max_overlap, depth)
    for a, b in ivs:
        if cur_end is None or a > cur_end:
            clusters += 1
            cur_end = b
        else:
            cur_end = max(cur_end, b)
    return {"n_intervals": len(ivs), "n_clusters": clusters,
            "eff_n": float(clusters), "max_overlap": max_overlap,
            "method": "interval_cluster"}
