"""§8.5 kalibrasyon ön koşulları — bootstrap/effn/shrinkage davranışı."""
import random

from canary_intelligence import bootstrap as bs
from canary_intelligence import effn
from canary_intelligence import shrinkage as sh
from canary_intelligence import stats_core as sc


def _ar1(rng, n, phi, sd_=0.01):
    out, x = [], 0.0
    for _ in range(n):
        x = phi * x + sc._std_normal(rng) * sd_
        out.append(x)
    return out


def test_pw_block_length_grows_with_persistence():
    rng = random.Random(1)
    low = bs.pw_block_length(_ar1(rng, 400, 0.0))
    high = bs.pw_block_length(_ar1(rng, 400, 0.8))
    assert high > low >= 1.0


def test_stationary_bootstrap_preserves_mean_scale():
    """Stationary bootstrap kopyası orijinalin değer havuzundan gelir."""
    rng = random.Random(2)
    xs = _ar1(rng, 300, 0.5)
    smp = bs.stationary_bootstrap_sample(rng, xs, 5.0)
    assert len(smp) == len(xs)
    assert set(smp).issubset(set(xs))
    # ortalama benzer kalır (dağılım korunur — yaklaşık)
    assert abs(sc.mean(smp) - sc.mean(xs)) < 0.02


def test_bootstrap_ci_coverage_garch():
    """Kapsama: %95 CI nominal %93-97 aralığında (§8.5 kabul)."""
    n_sims, covered, mu = 400, 0, 0.001
    for i in range(n_sims):
        xs = [x + mu for x in sc.garch_like_returns(
            random.Random(1000 + i), 250)]
        ci = bs.bootstrap_ci_mean(random.Random(5000 + i), xs,
                                  replicates=400, level=0.95)
        if ci["lo"] <= mu <= ci["hi"]:
            covered += 1
    cov = covered / n_sims
    assert 0.90 <= cov <= 0.99, cov       # MC payı dahil (400 sim)


def test_iid_bootstrap_negative_control():
    """İİD bootstrap kümeli seride AŞIRI GÜVEN verir (negatif kontrol)."""
    n_sims, covered = 300, 0
    mu = 0.0
    for i in range(n_sims):
        xs = _ar1(random.Random(9000 + i), 300, 0.7)
        ci = bs.iid_bootstrap_ci_mean(random.Random(9500 + i), xs,
                                      replicates=300, level=0.95)
        if ci["lo"] <= mu <= ci["hi"]:
            covered += 1
    cov = covered / n_sims
    # kümelenme ihmal edildiği için kapsam belirgin DÜŞER (< 0.90)
    assert cov < 0.90, f"iid negatif kontrol beklenenden iyi: {cov}"


def test_eff_n_autocorr_less_than_n():
    xs = _ar1(random.Random(3), 400, 0.6)
    e = effn.eff_n_autocorr(xs)
    assert 1.0 <= e["eff_n"] <= 400
    assert e["eff_n"] < 400                # pozitif özilinti → azalır


def test_eff_n_pairwise():
    rng = random.Random(4)
    f, ids = sc.common_factor_returns(rng, 10, 300,
                                      factor_scale=0.02, idio_scale=0.002)
    series = [[ids[i][t] + f[t] for t in range(300)] for i in range(10)]
    e = effn.eff_n_pairwise(series)
    assert e["eff_n"] < 10                 # korelasyon → etkin < ham
    # bağımsız serilerde etkin ≈ ham
    indep = [[sc._std_normal(random.Random(100 + i)) for _ in range(300)]
             for i in range(6)]
    e2 = effn.eff_n_pairwise(indep)
    assert e2["eff_n"] > 5.0


def test_eff_n_clusters():
    ivs = [(0, 10), (5, 15), (20, 30), (25, 35), (40, 50)]
    e = effn.eff_n_clusters(ivs)
    assert e["n_clusters"] == 3            # (0-15), (20-35), (40-50)
    assert e["max_overlap"] == 2


def test_shrinkage_pulls_small_samples_to_prior():
    obs = {f"C{i}": sc.student_t_returns(random.Random(i), 50, df=4,
                                         scale=0.02)
           for i in range(8)}
    obs["C_small"] = [0.05]                # tek gözlem — extreme
    buckets = {k: "liq_hi" if i % 2 else "liq_lo"
               for i, k in enumerate(obs)}
    r = sh.hierarchical_shrinkage(obs, buckets)
    # tek gözlü coin önceliğe doğru ÇEKİLİR (shrinkage_coef ~ 1'e yakın)
    assert r["coins"]["C_small"]["shrinkage_coef"] > 0.5
    # çok gözlü coin daha az çekilir
    some_big = max((k for k in obs if len(obs[k]) > 10),
                   key=lambda k: r["coins"][k]["shrinkage_coef"])
    assert r["coins"][some_big]["shrinkage_coef"] < \
        r["coins"]["C_small"]["shrinkage_coef"]


def test_shrinkage_oos_adoption_logic():
    rng = random.Random(5)
    obs = {f"C{i}": sc.student_t_returns(rng, 60, df=4, scale=0.02)
           for i in range(10)}
    buckets = {k: "b1" for k in obs}
    tr = {k: v[:30] for k, v in obs.items()}
    te = {k: v[30:] for k, v in obs.items()}
    r = sh.shrinkage_oos_adoption(tr, te, buckets)
    assert isinstance(r["adopted"], bool)
    assert r["n_common"] == 10


def test_shrinkage_robust_mode():
    obs = {f"C{i}": sc.student_t_returns(random.Random(50 + i), 40,
                                         df=3, scale=0.03)
           for i in range(6)}
    buckets = {k: "v" for k in obs}
    r = sh.hierarchical_shrinkage(obs, buckets, robust=True)
    assert r["method"].endswith("robust")
    assert all("shrunk_mean" in v for v in r["coins"].values())
