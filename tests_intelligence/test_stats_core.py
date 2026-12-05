"""§8.4/§8.5 temel — stats_core doğrulamaları (bilinen cevaplı)."""
import math
import random

import pytest

from canary_intelligence import stats_core as sc


def test_moments_known_answers():
    assert sc.mean([1, 2, 3, 4]) == 2.5
    assert abs(sc.sd([2, 4, 4, 4, 5, 5, 7, 9]) - 2.138089935299395) < 1e-9
    assert sc.quantile([1, 2, 3, 4], 0.5) == 2.5
    assert sc.quantile([1, 2, 3, 4], 0.0) == 1.0
    assert sc.quantile([1, 2, 3, 4], 1.0) == 4.0
    assert sc.median([3, 1, 2]) == 2.0


def test_normal_cdf_ppf_roundtrip():
    for p in (0.001, 0.025, 0.05, 0.5, 0.95, 0.999):
        assert abs(sc.normal_cdf(sc.normal_ppf(p)) - p) < 1e-8


def test_t_cdf_matches_independent_integration():
    """Bağımsız sayısal entegrasyonla çapraz kontrol (trapez, ince ızgara)."""
    def t_cdf_num(x, df, n=20000):
        if x < 0:
            return 1 - t_cdf_num(-x, df, n)
        c = (math.lgamma((df + 1) / 2) - math.lgamma(df / 2)
             - 0.5 * math.log(df * math.pi))
        f = lambda t: math.exp(c - (df + 1) / 2 * math.log(1 + t * t / df))
        h = x / n
        s = 0.5 * (f(0) + f(x))
        for i in range(1, n):
            s += f(i * h)
        return 0.5 + s * h
    for df in (3, 5, 10, 100):
        for x in (0.5, 1.0, 2.0, 3.0):
            assert abs(sc.t_cdf(x, df) - t_cdf_num(x, df)) < 5e-5, (df, x)


def test_t_cdf_symmetry_and_limits():
    assert abs(sc.t_cdf(0, 5) - 0.5) < 1e-12
    assert abs(sc.t_cdf(2, 5) + sc.t_cdf(-2, 5) - 1.0) < 1e-9
    assert sc.t_cdf(1e9, 5) == 1.0
    with pytest.raises(ValueError):
        sc.t_cdf(1.0, 0)


def test_t_ppf_roundtrip():
    for p in (0.05, 0.25, 0.5, 0.75, 0.95):
        for df in (3, 5, 10, 50):
            assert abs(sc.t_cdf(sc.t_ppf(p, df), df) - p) < 1e-6


def test_student_t_returns_heavy_tail():
    r = sc.student_t_returns(random.Random(42), 20000, df=4, scale=0.02)
    assert sc.excess_kurtosis(r) > 1.0        # ağır kuyruk (t(4))


def test_garch_vol_clustering():
    r = sc.garch_like_returns(random.Random(7), 4000)
    acf_abs = sc.autocorr([abs(x) for x in r], 1)
    assert acf_abs > 0.3                      # kümelenme korunur


def test_common_factor():
    f, ids = sc.common_factor_returns(random.Random(9), 30, 1000,
                                      factor_scale=0.01, idio_scale=0.002)
    assert len(f) == 1000 and len(ids) == 30
    # faktör baskınsa seriler birbiriyle korele olmalı
    from canary_intelligence.stats_core import pearson
    a = [ids[0][t] + f[t] for t in range(1000)]
    b = [ids[1][t] + f[t] for t in range(1000)]
    assert pearson(a, b) > 0.8


def test_hac_variance_positive_and_lag_rule():
    r = sc.garch_like_returns(random.Random(3), 500)
    v = sc.hac_variance(r)
    assert v > 0
    assert sc.newey_west_lag(500) == max(1, int(4 * (5) ** (2 / 9)))


def test_rolling_ols_beta_causal_window():
    """Beta yalnız pencere içi veriyle — bilinen cevaplı doğrusal seri."""
    xs = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    ys = [2.0, 4.0, 6.0, 8.0, 10.0, 12.0]     # y = 2x
    betas = sc.rolling_ols_beta(ys, xs, 3)
    assert all(abs(b - 2.0) < 1e-9 for b in betas)


def test_spearman_ranks():
    assert abs(sc.spearman([1, 2, 3, 4], [10, 20, 30, 40]) - 1.0) < 1e-12
    assert abs(sc.spearman([1, 2, 3, 4], [40, 30, 20, 10]) + 1.0) < 1e-12
    # bağ (ties) ortalama sıra
    assert abs(sc.spearman([1, 1, 2], [1, 2, 3]) - 0.8660254038) < 1e-9
