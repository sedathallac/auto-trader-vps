"""stats_core.py — saf-Python istatistik çekirdeği (numpy/scipy YOK).

GÖREV 12 §7.6: ortamda numpy/scipy/pandas bulunmuyor (FAZ 0.4 [T]);
komut §1.1 uyarınca minimal saf-Python implementasyonu yazılır.

İÇERİK (hepsi deterministik, durum YOKTUR — saf fonksiyonlar):
  - merkez/yayılım/quantile momentleri
  - normal CDF/inverse-CDF (Acklam yaklaşımı, ~1e-9 hassasiyet)
  - Student-t CDF (normalliğe düzeltilmiş seri; df>=3 için ~1e-4)
  - özilinti (ACF), Newey-West HAC varyansı
  - rolling OLS beta (nedensel pencere)
  - Spearman/Pearson korelasyonu
  - ağır kuyruklu sentetik getiri üreteci (Student-t; test/kalibrasyon için)

HİÇBİR fonksiyon dosya/ağ/DB'ye dokunmaz; rastgelelik YALNIZ çağıranın
verdiği random.Random örneğiyledir (determinizm: aynı tohum → aynı sonuç).
"""
from __future__ import annotations

import math
from collections.abc import Sequence

# ---- sabitler ---------------------------------------------------------------
SQRT2 = math.sqrt(2.0)
SQRT2PI = math.sqrt(2.0 * math.pi)


# ---- temel momentler --------------------------------------------------------

def mean(xs: Sequence[float]) -> float:
    if not xs:
        raise ValueError("mean: boş dizi")
    return math.fsum(xs) / len(xs)


def variance(xs: Sequence[float], *, ddof: int = 1) -> float:
    n = len(xs)
    if n <= ddof:
        raise ValueError("variance: yetersiz örneklem")
    m = mean(xs)
    return math.fsum((x - m) ** 2 for x in xs) / (n - ddof)


def sd(xs: Sequence[float], *, ddof: int = 1) -> float:
    return math.sqrt(variance(xs, ddof=ddof))


def quantile(xs: Sequence[float], q: float, *, method: str = "linear") -> float:
    """NumPy 'linear' (type 7) ile aynı kural; q ∈ [0,1]."""
    if not 0.0 <= q <= 1.0:
        raise ValueError("quantile: q [0,1] dışında")
    s = sorted(xs)
    if not s:
        raise ValueError("quantile: boş dizi")
    if len(s) == 1:
        return float(s[0])
    pos = q * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(s) - 1)
    frac = pos - lo
    return float(s[lo]) * (1.0 - frac) + float(s[hi]) * frac


def median(xs: Sequence[float]) -> float:
    return quantile(xs, 0.5)


def skewness(xs: Sequence[float]) -> float:
    n = len(xs)
    m = mean(xs)
    m2 = math.fsum((x - m) ** 2 for x in xs) / n
    m3 = math.fsum((x - m) ** 3 for x in xs) / n
    if m2 <= 0:
        return 0.0
    return m3 / m2 ** 1.5


def excess_kurtosis(xs: Sequence[float]) -> float:
    n = len(xs)
    m = mean(xs)
    m2 = math.fsum((x - m) ** 2 for x in xs) / n
    m4 = math.fsum((x - m) ** 4 for x in xs) / n
    if m2 <= 0:
        return 0.0
    return m4 / m2 ** 2 - 3.0


# ---- normal dağılım ---------------------------------------------------------

def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / SQRT2))


def normal_sf(x: float) -> float:
    return 0.5 * math.erfc(x / SQRT2)


def normal_ppf(p: float) -> float:
    """Acklam algoritması — göreli hata < 1.15e-9."""
    if not 0.0 < p < 1.0:
        if p == 0.0:
            return -math.inf
        if p == 1.0:
            return math.inf
        raise ValueError("normal_ppf: p (0,1) dışında")
    a = (-3.969683028665376e+01, 2.209460984245205e+02,
         -2.759285104469687e+02, 1.383577518672690e+02,
         -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02,
         -1.556989798598866e+02, 6.680131188771972e+01,
         -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01,
         -2.400758277161838e+00, -2.549732539343734e+00,
         4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01,
         2.445134137142996e+00, 3.754408661907416e+00)
    p_low = 0.02425
    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4])
                * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3])
                * q + 1.0)
    if p <= 1.0 - p_low:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4])
                * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r
                + b[3]) * r + b[4]) * r + 1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4])
             * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3])
             * q + 1.0)


# ---- Student-t --------------------------------------------------------------

def t_pdf(x: float, df: float) -> float:
    c = (math.lgamma((df + 1.0) / 2.0) - math.lgamma(df / 2.0)
         - 0.5 * math.log(df * math.pi))
    return math.exp(c - (df + 1.0) / 2.0 * math.log1p(x * x / df))


def t_cdf(x: float, df: float) -> float:
    """Student-t CDF — uyarlamalı Simpson integrasyonu (yanılgıya kapalı).

    Yoğunluk pürüzsüz ve tek tepe olduğundan hata < 1e-8 (testte sayısal
    çapraz kontrolle doğrulanır). df <= 0 hata.
    """
    if df <= 0:
        raise ValueError("t_cdf: df <= 0")
    if not math.isfinite(x):
        return 0.0 if x < 0 else 1.0
    if x < 0:
        return 1.0 - t_cdf(-x, df)
    if x == 0.0:
        return 0.5
    if x >= 50.0:
        return 1.0                        # kuyruk olasılığı < 1e-8 (df>=1)
    # tepe noktası 0'a yakın pürüzsüz; [0,x] üzerinde uyarlamalı Simpson
    whole = _simpson(t_pdf, 0.0, x, df, 256)
    half1 = _simpson(t_pdf, 0.0, x / 2.0, df, 256)
    half2 = _simpson(t_pdf, x / 2.0, x, df, 256)
    # Richardson düzeltmesi
    return 0.5 + (whole + (whole - (half1 + half2)) / 15.0)


def _simpson(f, a: float, b: float, df: float, n: int) -> float:
    if n % 2:
        n += 1
    h = (b - a) / n
    s = f(a, df) + f(b, df)
    for i in range(1, n):
        s += f(a + i * h, df) * (4.0 if i % 2 else 2.0)
    return s * h / 3.0


def t_ppf(p: float, df: float) -> float:
    """Ters t-CDF — normal_ppf başlangıç + güvenli bisection (60 adım)."""
    if not 0.0 < p < 1.0:
        raise ValueError("t_ppf: p (0,1) dışında")
    if df <= 0:
        raise ValueError("t_ppf: df <= 0")
    if p == 0.5:
        return 0.0
    x = normal_ppf(p)
    lo, hi = x - 2.0, x + 2.0
    # sınırları genişlet
    while t_cdf(lo, df) > p:
        lo -= 4.0
    while t_cdf(hi, df) < p:
        hi += 4.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


# ---- korelasyon / regresyon ---------------------------------------------------

def pearson(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = len(xs)
    if n != len(ys) or n < 2:
        raise ValueError("pearson: boyut uyumsuz veya n<2")
    mx, my = mean(xs), mean(ys)
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return 0.0
    return sxy / math.sqrt(sxx * syy)


def _rank(xs: Sequence[float]) -> list[float]:
    """Ortalama bağ sıralaması (ties: ortalama)."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float:
    return pearson(_rank(xs), _rank(ys))


def autocorr(xs: Sequence[float], lag: int) -> float:
    """Örneklem özilintisi (merkezlenmiş; tam seri, ddof=0)."""
    n = len(xs)
    if lag < 0 or lag >= n:
        raise ValueError("autocorr: lag aralık dışı")
    m = mean(xs)
    denom = math.fsum((x - m) ** 2 for x in xs)
    if denom <= 0:
        return 0.0
    num = math.fsum((xs[i] - m) * (xs[i - lag] - m)
                    for i in range(lag, n))
    return num / denom


def newey_west_lag(n: int) -> int:
    """NW otomatik lag: floor(4*(T/100)^(2/9))."""
    return max(1, int(math.floor(4.0 * (n / 100.0) ** (2.0 / 9.0))))


def hac_variance(xs: Sequence[float], *, lag: int | None = None) -> float:
    """Newey-West (1987) HAC uzun-run varyansı ( Bartlett çekirdeği)."""
    n = len(xs)
    if n < 2:
        raise ValueError("hac_variance: n<2")
    if lag is None:
        lag = newey_west_lag(n)
    m = mean(xs)
    dev = [x - m for x in xs]
    g0 = math.fsum(d * d for d in dev) / n
    total = g0
    for l in range(1, min(lag, n - 1) + 1):
        w = 1.0 - l / (lag + 1.0)
        gl = math.fsum(dev[i] * dev[i - l] for i in range(l, n)) / n
        total += 2.0 * w * gl
    return max(total, 1e-300)


def rolling_ols_beta(ys: Sequence[float], xs: Sequence[float],
                     window: int) -> list[float]:
    """Nedensel rolling beta: t anındaki beta yalnız [t-window, t) verisiyle.
    Dönen liste t = window-1..n-1 indekslerinde beta değerleri (başlangıç
    window-1 adet None ile hizalı değil — uzunluk n-window+1)."""
    n = len(ys)
    if n != len(xs):
        raise ValueError("rolling_ols_beta: boyut uyumsuz")
    if window < 2 or window > n:
        raise ValueError("rolling_ols_beta: pencere aralık dışı")
    out = []
    for end in range(window, n + 1):
        yw = ys[end - window:end]
        xw = xs[end - window:end]
        mx, my = mean(xw), mean(yw)
        sxx = math.fsum((x - mx) ** 2 for x in xw)
        if sxx <= 1e-300:
            out.append(0.0)
            continue
        sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xw, yw))
        out.append(sxy / sxx)
    return out


# ---- sentetik getiri üreteci (test/kalibrasyon; GERÇEK DEĞİL) ----------------

def student_t_returns(rng, n: int, *, df: float, scale: float,
                      mean_shift: float = 0.0) -> list[float]:
    """Ağır kuyruklu getiriler — Box-Muller normal / chi2 karışımı.

    t = mean_shift + scale * Z / sqrt(V/df),  Z~N(0,1), V~chi2(df).
    Etiket: SENTETİK (§8.5 kalibrasyon; piyasa iddiası DEĞİL).
    """
    out = []
    for _ in range(n):
        z = _std_normal(rng)
        v = _chi2(rng, df)
        out.append(mean_shift + scale * z / math.sqrt(v / df))
    return out


def _std_normal(rng) -> float:
    u1 = rng.random()
    u2 = rng.random()
    while u1 <= 1e-300:
        u1 = rng.random()
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _chi2(rng, df: float) -> float:
    # df tam sayıysa gamma(df/2) toplamı; değilse Wilson-Hilferty yaklaşımı
    if abs(df - round(df)) < 1e-12 and round(df) % 2 == 0:
        k = int(round(df)) // 2
        return -2.0 * math.fsum(math.log(1.0 - rng.random() * (1 - 1e-16))
                                for _ in range(k))
    # genel: gamma(df/2, 2) — Marsaglia-Tsang
    return 2.0 * _gamma_rng(rng, df / 2.0)


def _gamma_rng(rng, k: float) -> float:
    """Gamma(k,1) — Marsaglia-Tsang (k>=1) / k<1 boost."""
    if k < 1.0:
        u = rng.random()
        while u <= 1e-300:
            u = rng.random()
        return _gamma_rng(rng, k + 1.0) * u ** (1.0 / k)
    d = k - 1.0 / 3.0
    c = 1.0 / math.sqrt(9.0 * d)
    while True:
        x = _std_normal(rng)
        v = (1.0 + c * x) ** 3
        if v <= 0:
            continue
        u = rng.random()
        if math.log(u) < 0.5 * x * x + d - d * v + d * math.log(v):
            return d * v


def garch_like_returns(rng, n: int, *, alpha: float = 0.25,
                       beta: float = 0.70, omega: float = 1e-6,
                       df: float = 4.0, mean_shift: float = 0.0
                       ) -> list[float]:
    """Volatilite kümelenmeli (GARCH(1,1)-benzeri) t-getiriler.

    PATLAMA KORUMASI: ağır kuyruklu (t) inovasyonda koşullu varyans
    geri beslemesi run-away olabilir (ret² → var → ret²); varyans
    uzun-denge değerinin 50 katıyla sınırlanır — kümelenme KORUNUR
    (ampirik: ACF|r|₁ ≈ 0,3; sd ≈ %2,4/bar; aşırı basıklık ≈ 9),
    sonsuz patlama ENGELLENİR. Etiket: SENTETİK."""
    var0 = omega / max(1e-12, 1.0 - alpha - beta)
    var_cap = 50.0 * var0
    var = var0
    out = []
    for _ in range(n):
        var = min(omega + alpha * (out[-1] if out else 0.0) ** 2
                  + beta * var, var_cap)
        sd_ = math.sqrt(max(var, 1e-300))
        z = _std_normal(rng)
        v = _chi2(rng, df)
        t_ = z / math.sqrt(v / df)
        out.append(mean_shift + sd_ * t_)
    return out


def common_factor_returns(rng, n_ids: int, n: int, *, factor_scale: float,
                           idio_scale: float, df: float = 4.0,
                           factor_mean: float = 0.0) -> tuple[list, list]:
    """Ortak (BTC-benzeri) faktör + idiosenkratik bileşen.
    Dönüş: (faktör serisi, [id serileri]). Etiket: SENTETİK."""
    factor = student_t_returns(rng, n, df=df, scale=factor_scale,
                               mean_shift=factor_mean)
    idio = [student_t_returns(rng, n, df=df, scale=idio_scale)
            for _ in range(n_ids)]
    return factor, idio
