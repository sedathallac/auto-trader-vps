"""§8.5 — çoklu test yöntemlerinin boyut/güç doğrulamaları."""
import math
import os
import random

from canary_intelligence import multiple_testing as mt
from canary_intelligence import stats_core as sc


def test_bh_fdr_known_answer():
    pv = [0.01, 0.02, 0.3, 0.5, 0.04]
    r = mt.bh_fdr(pv, q=0.05)
    assert r["reject"] == [0, 1]           # p=0.01, 0.02 reddedilir
    r5 = mt.bh_fdr([0.5] * 5, q=0.05)
    assert r5["reject"] == []


def test_by_more_conservative_than_bh():
    pv = [0.02, 0.03, 0.04, 0.05, 0.06]
    bh = mt.bh_fdr(pv)["reject"]
    by = mt.by_fdr(pv)["reject"]
    assert len(by) <= len(bh)


def test_fdr_control_under_independence():
    """H0 altında BH FDR ≤ q (simülasyonla)."""
    rng = random.Random(11)
    n_sims, disc = 300, 0
    for _ in range(n_sims):
        pvs = [rng.random() for _ in range(20)]
        if mt.bh_fdr(pvs, q=0.05)["reject"]:
            disc += 1
    fwer = disc / n_sims
    assert fwer <= 0.10, fwer              # FDR ≤ FWER; MC payı


def test_romano_wolf_size_and_power():
    """H0: red oranı ≤ α; ekili edge: red EDİLMELİ."""
    # güç
    rng = random.Random(7)
    series = [[sc._std_normal(rng) * 0.01 for _ in range(300)]
              for _ in range(5)]
    series[0] = [x + 0.005 for x in series[0]]
    tstats = [sc.mean(s) / (sc.sd(s) / math.sqrt(len(s))) for s in series]
    rw = mt.romano_wolf(tstats, series, rng=random.Random(8),
                        replicates=300)
    assert 0 in rw["reject"]
    # boyut
    rng2 = random.Random(10)
    s0 = [[sc._std_normal(rng2) * 0.01 for _ in range(300)]
          for _ in range(5)]
    t0 = [sc.mean(s) / (sc.sd(s) / math.sqrt(len(s))) for s in s0]
    rw0 = mt.romano_wolf(t0, s0, rng=random.Random(11), replicates=300)
    assert rw0["reject"] == []


def test_hansen_spa_power_and_size():
    rng = random.Random(20)
    cand = [sc._std_normal(rng) * 0.01 + 0.002 for _ in range(400)]
    base = [sc._std_normal(rng) * 0.01 for _ in range(400)]
    spa = mt.hansen_spa(cand, [base], rng=random.Random(21),
                        replicates=500)
    assert spa["spa_pval"] < 0.05          # gerçek üstünlük tespit
    spa0 = mt.hansen_spa(base, [list(base)],
                          rng=random.Random(22), replicates=500)
    assert spa0["spa_pval"] > 0.5          # H0 → red yok


def test_dsr_deflates_with_trials():
    """Aynı SR, daha çok deneme → daha düşük DSR."""
    d1 = mt.deflated_sharpe(0.05, 500, 1)
    d100 = mt.deflated_sharpe(0.05, 500, 100)
    assert d100["dsr"] < d1["dsr"]
    assert 0.0 <= d100["dsr"] <= 1.0


def test_pbo_pure_noise_near_half():
    """Saf gürültüde PBO ≈ 0.5 (tolerans ±0.10; protokol).

    Tek tohumda CSCV kombinasyonları güçlü koreleli olduğundan tohum
    başına sd ≈ 0.24 — çoklu tohum ortalaması gerekir (60 tohumda
    SE ≈ 0.03; 120 tohumluk yan çalışması: ortalama 0.4949 ± 0.022).
    """
    n_seeds = 20 if os.environ.get("CANARY_TASK12_FAST") == "1" else 60
    vals = []
    for s in range(n_seeds):
        rng = random.Random(1000 + s)
        mat = [[sc._std_normal(rng) * 0.01 for _ in range(200)]
               for _ in range(10)]
        p = mt.pbo_cscv(mat, n_splits=8)
        assert p["pbo"] is not None
        vals.append(p["pbo"])
    assert abs(sum(vals) / len(vals) - 0.5) <= 0.10, vals


def test_pbo_perfect_overfit_extreme():
    """Kusursuz IS-uyum (işaret tersten simetrik) → PBO yüksek,
    logit medyanı negatif (IS-en-iyi OOS'ta alt yarıda)."""
    rng = random.Random(44)
    n = 160
    # deneme k: IS yarısında +k*0.01 ortalama, OOS yarısında -k*0.01
    mat = []
    for k in range(1, 9):
        row = [sc._std_normal(rng) * 0.01 + (0.01 * k if i < n // 2
                                             else -0.01 * k)
               for i in range(n)]
        mat.append(row)
    p = mt.pbo_cscv(mat, n_splits=4)
    # sinyal/kuyruk oranı ~6σ (blok ort. se ≈ 0.0016 << 0.01·k)
    assert p["logit_median"] < 0.0
    assert p["pbo"] >= 0.5


def test_expected_max_sharpe_monotone_in_trials():
    assert mt.expected_max_sharpe(2, 0.01) < mt.expected_max_sharpe(
        100, 0.01)
    assert mt.expected_max_sharpe(1, 0.01) == 0.0
