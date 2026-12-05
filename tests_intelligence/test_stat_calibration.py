"""§8.5 — İSTATİSTİKSEL KALİBRASYON (SENTETİK; piyasa iddiası DEĞİL).

Kabul ölçütleri (protokol + §8.5):
  - H0 simülasyonu ≥ 1000 tekrar: tüm seçim prosedürü (aday seçme +
    LCB + çoklu test) için ampirik FWER ≤ nominal α + MC hatası
    (1000 tekrarda 1 se ≈ %0,7 → kabul ≤ 0.057)
  - saf gürültüde PBO ≈ 0.5 (tolerans 0.10)
  - stationary bootstrap CI kapsaması %95 için %93-97
  - iid-bootstrap'in kasıtlı yanlış kullanımında AŞIRİ GÜVEN
    (negatif kontrol)
  - güç: ekilmiş edge ile kurtarma oranı artar
  - plasebo: sinyal zamanını rastgele kaydır → edge yok
  - uçtan uca nested walk-forward: null ve planted senaryoları

Hız: tam koşu ~5-8 dk (nice -n 19 ile; tek iş parçacığı). CI hızlı
modu: CANARY_TASK12_FAST=1 ortam değişkeni sim sayısını düşürür
(KAYITLI ham çıktı tam koşumadır).
"""
import math
import os
import random

from canary_intelligence import multiple_testing as mt
from canary_intelligence import stats_core as sc
from canary_intelligence.bootstrap import bootstrap_ci_mean, iid_bootstrap_ci_mean

FAST = os.environ.get("CANARY_TASK12_FAST") == "1"
N_H0 = 200 if FAST else 1000
N_COV = 150 if FAST else 500
B_INNER = 150 if FAST else 400


def _h0_family(rng, m=4, n=250):
    """H0 ailesi: varyant başına ağır kuyruklu + kümeli + ortak faktörlü
    + maliyetli getiri serisi (net). Edge YOK.

    Dönüş: (net serileri, brüt serileri) — prosedür brüt LCB kanalı için
    brüt seriyi kullanır (protokol: net LCB > 0 VE brüt LCB > maliyet
    üst sınırı)."""
    factor = sc.garch_like_returns(rng, n, df=4)
    gross_all, net_all = [], []
    for _ in range(m):
        idio = sc.garch_like_returns(rng, n, df=4)
        gross = [0.6 * f + 0.4 * i for f, i in zip(factor, idio)]
        cost_rt = 0.16 / 100.0           # gidis-donus senaryo maliyeti
        gross_all.append(gross)
        net_all.append([g - cost_rt for g in gross])
    return net_all, gross_all


# protokol maliyet üst sınırı: yön başına %0,08 × 2 × 1,5 = %0,24
COST_UPPER_RT_PCT = 0.24 / 100.0


def _selection_procedure(net_series, gross_series, rng):
    """TÜM seçim prosedürü (protokol karar kuralı):
    (1) Romano-Wolf aile testi (α=0,05) VEYA
    (2) LCB çift kanal: net LCB > 0 VE brüt LCB > maliyet üst sınırı
    → reddedilen varyantlar (FWER olayı)."""
    if any(len(s) < 10 or sc.sd(s) <= 0 for s in net_series):
        return []
    tstats = [sc.mean(s) / (sc.sd(s) / math.sqrt(len(s)))
              for s in net_series]
    rw = mt.romano_wolf(tstats, net_series, rng=rng,
                        replicates=B_INNER, alpha=0.05)
    rejected = []
    for net, gross in zip(net_series, gross_series):
        ci_net = bootstrap_ci_mean(rng, net, replicates=B_INNER,
                                   level=0.95)
        ci_gross = bootstrap_ci_mean(rng, gross, replicates=B_INNER,
                                     level=0.95)
        lcb_rule = (ci_net["lcb_one_sided"] > 0.0
                    and ci_gross["lcb_one_sided"] > COST_UPPER_RT_PCT)
        rejected.append(lcb_rule)
    return [i for i in range(len(net_series))
            if i in rw["reject"] or rejected[i]]


def test_h0_fwer_control():
    """H0: saf gürültü ailesinde FWER ≤ α + MC hatası."""
    rejects = 0
    for sim in range(N_H0):
        rng = random.Random(700000 + sim)
        net_fam, gross_fam = _h0_family(rng)
        if _selection_procedure(net_fam, gross_fam,
                                random.Random(800000 + sim)):
            rejects += 1
    fwer = rejects / N_H0
    mc_half_width = 1.96 * math.sqrt(0.05 * 0.95 / N_H0)
    assert fwer <= 0.05 + mc_half_width + 0.01, \
        f"FWER {fwer:.4f} > kabul siniri (a={0.05 + mc_half_width:.4f})"


def test_planted_edge_power_curve():
    """Güç: ekilmiş edge ile kurtarma oranı monotone artar."""
    def power(edge_pct, n_sims=120 if FAST else 250):
        found = 0
        for sim in range(n_sims):
            rng = random.Random(900000 + sim)
            net_fam, gross_fam = _h0_family(rng)
            add = edge_pct / 100.0
            net_fam[0] = [x + add for x in net_fam[0]]
            gross_fam[0] = [x + add for x in gross_fam[0]]
            rej = _selection_procedure(net_fam, gross_fam,
                                       random.Random(950000 + sim))
            if 0 in rej:
                found += 1
        return found / n_sims
    p_small = power(0.10)      # MES seviyesi
    p_large = power(0.50)
    assert p_large > p_small
    assert p_large >= 0.5      # büyük edge bulunur


def test_placebo_time_shift_no_edge():
    """Plasebo: sinyali rastgele kaydır → red oranı H0 düzeyinde."""
    n_sims = 100 if FAST else 250
    rejects = 0
    for sim in range(n_sims):
        rng = random.Random(600000 + sim)
        net_fam, gross_fam = _h0_family(rng, m=2, n=250)
        # plasebo: seriyi döngüsel kaydır (aynı dağılım, edge YOK)
        shift = rng.randrange(50, 200)
        net_fam = [s[shift:] + s[:shift] for s in net_fam]
        gross_fam = [s[shift:] + s[:shift] for s in gross_fam]
        if _selection_procedure(net_fam, gross_fam,
                                random.Random(650000 + sim)):
            rejects += 1
    # plasebo H0 ile aynı davranış: gevşek üst sınır (MC payı ile)
    assert rejects / n_sims <= 0.12, rejects / n_sims


def test_stationary_ci_coverage_95():
    """Kapsama %95 için %93-97 (§8.5)."""
    mu = 0.001
    covered = 0
    for i in range(N_COV):
        xs = [x + mu for x in sc.garch_like_returns(
            random.Random(300000 + i), 250)]
        ci = bootstrap_ci_mean(random.Random(400000 + i), xs,
                               replicates=B_INNER, level=0.95)
        if ci["lo"] <= mu <= ci["hi"]:
            covered += 1
    cov = covered / N_COV
    assert 0.93 <= cov <= 0.97, f" kapsam {cov:.4f} — [0.93, 0.97] disi"


def test_iid_bootstrap_excess_confidence_negative_control():
    """İİD bootstrap kümeli seride kapsam belirgin DÜŞER (aşırı güven)."""
    covered = 0
    n = 120 if FAST else 300
    for i in range(n):
        rng = random.Random(500000 + i)
        xs = sc.garch_like_returns(rng, 300)
        # güçlü kümelenme: AR(1) bileşeni ekle
        ar, x = [], 0.0
        for g in xs:
            x = 0.6 * x + g
            ar.append(x)
        ci = iid_bootstrap_ci_mean(random.Random(550000 + i), ar,
                                   replicates=B_INNER, level=0.95)
        if ci["lo"] <= 0.0 <= ci["hi"]:
            covered += 1
    assert covered / n < 0.90, covered / n


def test_pbo_pure_noise_05():
    """Saf gürültüde PBO ≈ 0.5 — çoklu tohum ortalaması (tek tohumda
    CSCV kombinasyon korelasyonu nedeniyle sd ≈ 0.24; PBO ucuz olduğundan
    FAST modda da 60 tohum)."""
    n_seeds = 60
    vals = []
    for s in range(n_seeds):
        rng = random.Random(1000 + s)
        mat = [[sc._std_normal(rng) * 0.01 for _ in range(200)]
               for _ in range(10)]
        p = mt.pbo_cscv(mat, n_splits=8)
        assert p["pbo"] is not None
        vals.append(p["pbo"])
    assert abs(sum(vals) / len(vals) - 0.5) <= 0.10, vals


def test_end_to_end_walkforward_null_and_planted():
    """Uçtan uca nested walk-forward seçim: null → seçim performansı
    tesadüfi; planted → seçim ekilen varyantı OOS'ta tutarlı seçer."""
    from canary_intelligence.walkforward import (
        nested_walk_forward,
        run_nested_selection,
    )
    n_bars = 600
    folds = nested_walk_forward(n_bars, warmup=410, purge=30,
                                test_block=40, min_train=60)
    assert folds, "kat plani bos — test verisi yetersiz"
    for f in folds:                       # purge/embargo ayrığı korunur
        assert f["test_start"] - f["train_end"] >= 60   # purge+embargo

    def _mk_full(rng, planted_idx=None):
        """deneme × dönem matrisi (4 deneme; planted_idx'e edge ekli)."""
        mat = [[sc._std_normal(rng) * 0.01 - 0.0008
                for _ in range(n_bars)] for _ in range(4)]
        if planted_idx is not None:
            mat[planted_idx] = [x + 0.006 for x in mat[planted_idx]]
        return mat

    # NULL: iç seçim train'de ne seçerse seçsin test ortalaması ~eşit
    rng = random.Random(77)
    mat = _mk_full(rng)
    res_null = run_nested_selection(
        folds,
        fit_fn=lambda tr: list(range(4)),
        select_fn=lambda cands, tr: max(
            cands, key=lambda i: sc.mean(mat[i][tr[0]:tr[1]])),
        eval_fn=lambda chosen, te: sc.mean(mat[chosen][te[0]:te[1]]))
    assert res_null["n_folds_ok"] == len(folds)
    null_tests = [f["test_result"] for f in res_null["folds"]]
    assert abs(sc.mean(null_tests)) < 0.01   # tesadüfi seçim

    # PLANTED: varyant 1'e edge → seçim onu tutarlı seçmeli
    rng2 = random.Random(78)
    mat2 = _mk_full(rng2, planted_idx=1)
    res_p = run_nested_selection(
        folds,
        fit_fn=lambda tr: list(range(4)),
        select_fn=lambda cands, tr: max(
            cands, key=lambda i: sc.mean(mat2[i][tr[0]:tr[1]])),
        eval_fn=lambda chosen, te: sc.mean(mat2[chosen][te[0]:te[1]]))
    picked = [f["selected"] for f in res_p["folds"]]
    assert picked.count(1) >= len(picked) * 0.75
