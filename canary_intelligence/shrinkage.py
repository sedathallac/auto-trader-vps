"""shrinkage.py — hiyerarşik ampirik-Bayes shrinkage.

GÖREV 12 §7.6(b): coin ⊂ (vol/likidite kovası) ⊂ global.

Model (protokol §shrinkage — önceden kayıtlı):
  - Normal yaklaşımı (duyarlılık: Student-t df 3-5 raporlanır)
  - iki düzeyli moment tahmini (ampirik Bayes):
      global:   mu_g = tüm gözlemlerin ağırlıksız ortalaması
                s2_g  = kova ortalamaları arası varyans (düzeltilmiş)
      kova k:   mu_k = B_k * ortalama(kova) + (1-B_k) * mu_g
      coin i:   mu_i = B_i * ortalama(coin) + (1-B_i) * mu_{kova(i)}
    B = n / (n + kappa); kappa = öncelik örneklem gücü = s2_prior/s2_noise
  - kappa tahmini: kova/coin düzeyinde moment yöntemiyle
    kappa = max(0, (s2_between - s2_within) / s2_within * n_bar)
    (negatifse 0 → shrinkage yok, dürüst raporlanır)

Benimsenme testi (protokol): shrinkage'lı OOS tahmin kaybı (MSE) küçük
olmalıdır — değilse sıralamada KULLANILMAZ (adopted=False döner).

Ağır kuyruk duyarlılığı: Student-t negatif log-likelihood ile MAP
yaklaşımı yerine, burada robust istatistik (medyan/MAD temelli) ikinci
fırsat tahmini olarak döner ve karşılaştırmaya girer.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from .stats_core import mean, median, variance


def _moment_kappa(group_means: Sequence[float], group_ns: Sequence[int],
                  pooled_within_var: float) -> float:
    """Moment yöntemiyle öncelik gücü kappa (>= 0)."""
    m = len(group_means)
    if m < 2 or pooled_within_var <= 0:
        return 0.0
    gm = mean(group_means)
    between = math.fsum((g - gm) ** 2 for g in group_means) / (m - 1)
    n_bar = mean(group_ns)
    # between ≈ prior_var + within/n_bar  →  prior_var = between - within/n_bar
    prior_var = between - pooled_within_var / max(n_bar, 1.0)
    if prior_var <= 0:
        return 0.0
    return prior_var / pooled_within_var * max(n_bar, 1.0) / max(n_bar, 1.0) * n_bar


def hierarchical_shrinkage(observations: dict[str, Sequence[float]],
                           buckets: dict[str, str],
                           *, robust: bool = False) -> dict:
    """İki düzeyli hiyerarşik shrinkage.

    Parametreler:
      observations: {coin_id: getiri listesi (net, %)}
      buckets:      {coin_id: kova adı (vol/likidite kovası)}
      robust:       True → düzey ortalamaları medyan, yayılım MAD
                    (ağır kuyruk duyarluluk analizi)

    Dönüş (coin başına + küme istatistikleri):
      {coins: {id: {n, raw_mean, shrunk_mean, shrinkage_coef,
                    bucket, bucket_shrunk_mean}},
       global: {mu, prior_var, kappa_bucket, kappa_coin, n_total},
       adopted: bool | None,  # None → OOS testi yapılmadı (çağıran karar verir)
       method: str}
    """
    ids = sorted(observations)
    if not ids:
        raise ValueError("shrinkage: gözlem yok")
    for cid in ids:
        if cid not in buckets:
            raise ValueError(f"shrinkage: {cid} için kova tanımı yok")

    def _loc(xs):
        return median(xs) if robust else mean(xs)

    def _scale(xs):
        if robust:
            med = median(xs)
            mad = median([abs(x - med) for x in xs]) * 1.4826
            return mad ** 2 if mad > 0 else variance(xs) if len(xs) > 1 else 0.0
        return variance(xs) if len(xs) > 1 else 0.0

    # ---- global düzey
    coin_means = {cid: _loc(v) for cid, v in observations.items()}
    coin_ns = {cid: len(v) for cid, v in observations.items()}
    all_vals = [x for v in observations.values() for x in v]
    mu_g = _loc(all_vals)

    # ---- kova düzeyi
    bucket_ids = {}
    for cid in ids:
        bucket_ids.setdefault(buckets[cid], []).append(cid)
    bucket_means = {b: _loc([coin_means[c] for c in cs])
                    for b, cs in bucket_ids.items()}
    bucket_ns = {b: sum(coin_ns[c] for c in cs)
                 for b, cs in bucket_ids.items()}
    # kova-içi (coin ortalamaları düzeyinde) yayılım
    pooled_within_bucket = 0.0
    cnt = 0
    for b, cs in bucket_ids.items():
        if len(cs) > 1:
            for c in cs:
                pooled_within_bucket += (coin_means[c] - bucket_means[b]) ** 2
                cnt += 1
    pooled_within_bucket = pooled_within_bucket / max(cnt, 1)
    # coin gözlemlerinin örneklemler içi varyansı (gürültü tahmini)
    noise_var = mean([_scale(v) / max(len(v), 1)
                      for v in observations.values()]) if ids else 0.0
    noise_var = max(noise_var, 1e-12)

    kappa_bucket = _moment_kappa(list(bucket_means.values()),
                                 list(bucket_ns.values()),
                                 pooled_within_bucket) \
        if len(bucket_means) > 1 else 0.0
    bucket_shrunk = {}
    for b in bucket_means:
        n_b = bucket_ns[b]
        B_b = n_b / (n_b + max(kappa_bucket, 0.0)) if kappa_bucket > 0 else 0.0
        bucket_shrunk[b] = B_b * bucket_means[b] + (1.0 - B_b) * mu_g

    # ---- coin düzeyi
    kappa_coin = 0.0
    coin_pairs = []
    for b, cs in bucket_ids.items():
        for c in cs:
            coin_pairs.append((coin_means[c], bucket_means[b], coin_ns[c]))
    if len(coin_pairs) > 1:
        between = math.fsum((p[0] - p[1]) ** 2 for p in coin_pairs) \
            / max(len(coin_pairs), 1)
        n_bar = mean([p[2] for p in coin_pairs])
        prior_var = between - noise_var
        if prior_var > 0 and noise_var > 0:
            kappa_coin = prior_var / noise_var * n_bar

    coins_out = {}
    for cid in ids:
        n_i = coin_ns[cid]
        B_i = n_i / (n_i + kappa_coin) if kappa_coin > 0 else 0.0
        b = buckets[cid]
        shrunk = B_i * coin_means[cid] + (1.0 - B_i) * bucket_shrunk[b]
        coins_out[cid] = {
            "n": n_i,
            "raw_mean": round(coin_means[cid], 8),
            "shrunk_mean": round(shrunk, 8),
            "shrinkage_coef": round(1.0 - B_i, 8),   # 1 → tam önceliğe çekilme
            "bucket": b,
            "bucket_shrunk_mean": round(bucket_shrunk[b], 8),
        }
    return {
        "coins": coins_out,
        "global": {
            "mu": round(mu_g, 8),
            "kappa_bucket": round(kappa_bucket, 8),
            "kappa_coin": round(kappa_coin, 8),
            "n_total": len(all_vals),
            "n_buckets": len(bucket_ids),
            "n_coins": len(ids),
        },
        "adopted": None,
        "method": ("hierarchical_eb_moment_robust" if robust
                   else "hierarchical_eb_moment_normal"),
    }


def posterior_sd(observations: dict[str, Sequence[float]],
                 shrunk: dict, coin_id: str) -> float:
    """Normal-konjüge posterior standart sapması (raporlama alanı).

    posterior_sd ≈ sqrt(noise_var/n_i * B_i) (ampirik Bayes yaklaşımı).
    """
    v = observations[coin_id]
    n_i = len(v)
    if n_i < 2:
        return float("inf")
    s2 = variance(v)
    B_i = 1.0 - shrunk["coins"][coin_id]["shrinkage_coef"]
    return math.sqrt(max(s2 / n_i * max(B_i, 1e-12), 0.0))


def shrinkage_oos_adoption(train_obs: dict[str, Sequence[float]],
                           test_obs: dict[str, Sequence[float]],
                           buckets: dict[str, str]) -> dict:
    """Benimsenme testi (protokol): aynı coinler üzerinden train ile
    shrinkage tahmini, test ortalamaına MSE — shrinkage'siz (raw) ile
    karşılaştırılır. adopted=True yalnız MSE_shrunk < MSE_raw VE ikisi
    de anlamlı sayıda coinle hesaplanabildiyse.
    """
    common = sorted(set(train_obs) & set(test_obs))
    if len(common) < 3:
        return {"adopted": False, "reason": "yetersiz ortak coin",
                "mse_shrunk": None, "mse_raw": None, "n_common": len(common)}
    tr = {c: train_obs[c] for c in common}
    sh = hierarchical_shrinkage(tr, buckets)
    mse_s = 0.0
    mse_r = 0.0
    for c in common:
        tgt = mean(test_obs[c])
        mse_s += (sh["coins"][c]["shrunk_mean"] - tgt) ** 2
        mse_r += (sh["coins"][c]["raw_mean"] - tgt) ** 2
    mse_s /= len(common)
    mse_r /= len(common)
    return {"adopted": mse_s < mse_r, "mse_shrunk": round(mse_s, 10),
            "mse_raw": round(mse_r, 10), "n_common": len(common),
            "reason": ("shrinkage OOS kaybı daha kucuk" if mse_s < mse_r
                       else "shrinkage OOS kaybi daha buyuk — KULLANILMAZ")}
