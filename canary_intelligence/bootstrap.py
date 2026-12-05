"""bootstrap.py — stationary (block) bootstrap + Politis-White blok uzunluğu.

GÖREV 12 §6.8/§7.6(e): Politis & Romano (1994) stationary bootstrap;
blok uzunluğu Politis & White (2004) + Patton, Politis & White (2009)
düzeltmesiyle otomatik. iid işlem bootstrap'i YASAK (yalnız §8.5'teki
negatif kontrol testinde KASITLI yanlış kullanım olarak gösterilir).

KURAL: tüm fonksiyonlar saf; rastgelelik çağıranın random.Random'ıyledir.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence

from .stats_core import mean

# ---- Politis-White otomatik blok uzunluğu -----------------------------------

def pw_block_length(xs: Sequence[float], *, c: float = 2.0) -> float:
    """Politis & White (2004) önerisi; Patton-Politis-White (2009)
    düzeltmeli rho kareleriyle. Dönüş: önerilen ortalama blok uzunluğu
    (float, >= 1). Seri çok kısaysa (n < 12) 1 döner.

    Yöntem (önceden kayıtlı — protokol §bootstrap):
      1) rho_k = örneklem özilintisi (merkezlenmiş, tam seri)
      2) ilk negatif k*'yı izleyen üç ardışık rho < 0 kuralı (m = k*..k*+2)
      3) b_hat = 2 * sum(rho_k^2) için k=1..m; son eklemde 0.5 rho^2
      4) blok = c * n^(1/3) * b_hat^(1/3)  (PPW: c=2 RR için; SPB'de b
         doğrudan ortalama blok uzunluğu tahminidir → SPB bloğu = b)
    """
    n = len(xs)
    if n < 12:
        return 1.0
    # 1) rho'lar
    m = mean(xs)
    dev = [x - m for x in xs]
    denom = math.fsum(d * d for d in dev)
    if denom <= 0:
        return 1.0
    max_lag = min(n - 3, 30)
    rho = []
    for k in range(1, max_lag + 1):
        num = math.fsum(dev[i] * dev[i - k] for i in range(k, n))
        rho.append(num / denom)
    # 2) ilk negatiften sonra 3 ardışık negatif
    cut = None
    for i, r in enumerate(rho):
        if r < 0:
            if all(rho[j] < 0 for j in range(i, min(i + 3, len(rho)))):
                cut = i  # k* = i+1 (1-tabanlı); m = k*+2 → indeks i+2
                break
    if cut is None:
        cut = len(rho) - 1
    mlag = min(cut + 2, len(rho) - 1)   # son dahil lag (0-tabanlı)
    # 3) G(b) tahmini
    g = math.fsum(r * r for r in rho[:mlag + 1])
    if mlag + 1 < len(rho):
        g -= 0.5 * rho[mlag + 1] ** 2
    g = max(g, 1e-12)
    # PPW (2009): SPB ortalama blok uzunluğu b = g^(1/3) * n^(1/3)
    b = (g ** (1.0 / 3.0)) * (n ** (1.0 / 3.0))
    return max(1.0, b)


# ---- stationary bootstrap ------------------------------------------------------

def stationary_bootstrap_indices(rng, n: int, mean_block: float) -> list[int]:
    """Stationary bootstrap indeks dizisi (geometrik blok uzunlukları).

    Politis-Romano: her blok başlangıcı serbest; blok uzunluğu ~ Geom(1/b).
    """
    if n <= 0:
        return []
    p = 1.0 / max(1.0, float(mean_block))
    out = []
    i = rng.randrange(n)
    while len(out) < n:
        out.append(i)
        if rng.random() < p:
            i = rng.randrange(n)          # yeni blok başlangıcı
        else:
            i = (i + 1) % n               # blok devamı
    return out[:n]


def stationary_bootstrap_sample(rng, xs: Sequence[float],
                                mean_block: float) -> list:
    """Bir stationary bootstrap kopyası (değer düzeyinde)."""
    idx = stationary_bootstrap_indices(rng, len(xs), mean_block)
    return [xs[i] for i in idx]


def bootstrap_ci_mean(rng, xs: Sequence[float], *, replicates: int = 2000,
                      block: float | None = None, level: float = 0.95,
                      stat: Callable[[Sequence[float]], float] = mean
                      ) -> dict:
    """stat fonksiyonu (varsayılan mean) için stationary bootstrap CI.

    Dönüş: {estimate, lo, hi, replicates, block, level, method}.
    Tek taraflı alt sınır (LCB) = lo (level=0.95 → 5. persentil).
    """
    n = len(xs)
    if n == 0:
        raise ValueError("bootstrap_ci_mean: boş seri")
    if block is None:
        block = pw_block_length(xs)
    est = stat(xs)
    stats = []
    for _ in range(int(replicates)):
        s = stationary_bootstrap_sample(rng, xs, block)
        try:
            stats.append(stat(s))
        except ValueError:
            continue          # stat tanımsızsa (ör. n<2) o kopya atlanır
    stats.sort()
    if not stats:
        raise ValueError("bootstrap_ci_mean: geçerli kopya yok")
    alpha = 1.0 - level
    def pct(q):
        pos = q * (len(stats) - 1)
        lo_i = int(math.floor(pos))
        hi_i = min(lo_i + 1, len(stats) - 1)
        frac = pos - lo_i
        return stats[lo_i] * (1 - frac) + stats[hi_i] * frac
    return {"estimate": est, "lo": pct(alpha / 2.0), "hi": pct(1 - alpha / 2.0),
            "lcb_one_sided": pct(1.0 - level),
            "replicates": len(stats), "block": round(float(block), 3),
            "level": level, "method": "stationary_bootstrap"}


def iid_bootstrap_ci_mean(rng, xs: Sequence[float], *,
                          replicates: int = 2000,
                          level: float = 0.95) -> dict:
    """İİD işlem bootstrap'i — YASAK yöntem; YALNIZ §8.5 negatif kontrol
    testinde aşırı güven göstermek için kasıtlı yanlış kullanım."""
    n = len(xs)
    est = mean(xs)
    stats = sorted(mean([xs[rng.randrange(n)] for _ in range(n)])
                   for _ in range(int(replicates)))
    alpha = 1.0 - level
    def pct(q):
        pos = q * (len(stats) - 1)
        lo_i = int(math.floor(pos))
        hi_i = min(lo_i + 1, len(stats) - 1)
        frac = pos - lo_i
        return stats[lo_i] * (1 - frac) + stats[hi_i] * frac
    return {"estimate": est, "lo": pct(alpha / 2.0), "hi": pct(1 - alpha / 2.0),
            "lcb_one_sided": pct(1.0 - level),
            "replicates": int(replicates), "method": "IID (YASAK — negatif kontrol)"}


def paired_stationary_bootstrap(rng, series_list: Sequence[Sequence[float]],
                                *, replicates: int = 2000,
                                stat: Callable[..., float]) -> list:
    """Çoklu serilerin AYNI indeks yeniden örneklemesiyle paired bootstrap
    (Romano-Wolf / SPA için: ortak zaman blokları korunur).

    stat(*samples) → değer. Dönüş: değer listesi (uzunluk ~replicates).
    """
    n = min(len(s) for s in series_list)
    if n == 0:
        return []
    # ortak blok uzunluğu: en uzun ortalama özilinti serisinden
    block = max(pw_block_length(s) for s in series_list)
    out = []
    for _ in range(int(replicates)):
        idx = stationary_bootstrap_indices(rng, n, block)
        samples = [[s[i] for i in idx] for s in series_list]
        try:
            out.append(stat(*samples))
        except ValueError:
            continue
    return out
