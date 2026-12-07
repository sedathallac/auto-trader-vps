#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_family_fwer_calibration_20261207.py — Talimat C Aşama 2 §2:

TEST A v2 — aile-geneli FWER kalibrasyonu (düzeltilmiş yöntem) + TEST B v2.

ÖN-KAYITLI PARAMETRELER (koşumdan önce sabitlendirilmiştir; bu dosyanın
commit'i koşum logundan ÖNCE gedilir):
  - Doğrulayıcı aile: 4 varyant (Model B birincil; Model A sensitivity
    ANALİZİDİR, aileye DAHİL DEĞİLDİR — Model A doğrulayıcı yapılırsa
    8 karşılaştırma için YENİ kalibrasyon gerekir).
  - Aile alfa = 0,05 (gevşetilMEZ). Düzeltme: HOLM step-down (Bonferroni
    yerine gerekçe: aynı keyfi FWER garantisi, katı daha güçlü).
  - p-değeri yöntemi: EŞLEŞTİRİLMİŞ RANDOM-ENTRY AMPİRİK NULL —
    gözlemlenen varyant istatistiği, AYNI piyasa koşullarından (paylaşılan
    slot havuzu) çekilmiş 4.999 kontrol çekimiyle karşılaştırılır:
    p = (1 + #{kontrol >= gözlem}) / 5000. H0 altında gözlem kontrollerle
    değişebilir → p üstte-tekdüze (exact). Bu, gelecekteki gerçek
    prosedürün birebir taklididir (RandomEntryHarness 5.000 sim hazır
    ayarı; her çekim = tam bir eşleştirilmiş random-entry replay).
  - Bağımlılık koruması (DGP): paylaşılan piyasa faktörü M0 (semboller
    arası eşzamanlı hareket), zaman-küme faktörleri f_t (örtüşen
    sinyaller/blok bağımlılığı), yuva-düzeyi idio w_s; kontrol çekimleri
    zaman-kümelenmiş seçim yapar (3'lü kümeler). Gözlem ve kontroller
    AYNI havuzdan çekilir → piyasa düzeyi p'de iptal olur, bağımlılık
    yapısı korunur.
  - Aşama ayrımı: GELİŞTİRME 5.000 aile (seed 20261207; yalnız yöntem
    sağlaması, PASS hükmü VERİLMEZ) + BAĞIMSIZ DOĞRULAMA 50.000 aile
    (seed 20261208; TEK ATIŞ; PASS hükmü YALNIZ burada).
  - Hedef MC belirsizliği: Wilson %95 yarı-genişlik <= 0,002
    (p=0,05, n=50.000'de ~0,0019).
  - KABUL (doğrulama): FWER_nokta ∈ [0,020; 0,050] VE Wilson_üst <=
    0,055. Alt sınır 0,020 eski toleransın alt sınırıdır (gevşetilMe);
    üst sınır 0,050 nominal alfanın kendisidir (eski 0,085'ten SIKI).
    Başarısızsa PASS ilan EDİLMEZ; aynı veride yöntem ayarlanMAZ.

TEST B v2 — düzeltilmiş prosedürle güç (aynı karar zinciri: p → Holm):
  - Sentetik alternatif: +5,0 %/işlem (BENİMSİNMEDİ; MME/μ_alt DEĞİL),
    n=102 işlem/varyant (34 küme×3), 200 aile, seed 20261209.
  - Birincil hedef: AİLE-düzeyi güç (>=1 varyant red) >= 0,80.
    Varyant-başına güç ikincil raporlanır (aile düzeltmesi α/4'te çalıştığı
    için tek-varyant gücü kaçınılmaz olarak düşüktür — dürüst raporlanır).
  - DGP varsayımları: σ_işlem=16,737 % (Görev C); slot varyans payları
    piyasa %30 / küme %30 / idio %40; uygulama gürültüsü 0,5 %/işlem;
    kümeler içinde 3 yuva; çekimler havuzdan geri-koymalı.

BU ÇALIŞMA SENTETİK KALİBRASYON SİMÜLASYONUDUR — strateji performans
keşfi DEĞİLDİR; gerçek veri OKUNMAZ; sonuçlar canlı başarı kanıtı DEĞİLDİR.

Koşum: /usr/bin/python3 -m unittest tests.test_family_fwer_calibration_
20261207 -v  (numpy 1.26 gerektirir; venv'te numpy YOKTUR).
"""
import math
import unittest

import numpy as np

# ---- önceden sabitlenmiş parametreler (yukarıdaki ön-kayıt) --------------
ALPHA_FAMILY = 0.05
N_VARIANTS = 4
M_CONTROLS = 4999                 # +1 gözlem = 5000 çekim (harness hazır ayarı)
DRAWS = M_CONTROLS + 1
SIGMA_TRADE_PCT = 16.737          # Görev C σ (bildirilmiş girdi)
A_MKT = math.sqrt(0.30)           # piyasa faktörü payı
B_CLS = math.sqrt(0.30)           # zaman-küme payı
C_IDO = math.sqrt(0.40)           # yuva idio payı
EXEC_NOISE_PCT = 0.5              # uygulama gürültüsü %/işlem (varsayım)
SLOTS_PER_CLUSTER = 3

DEV_REPLICATES = 5_000
DEV_SEED = 20261207
VAL_REPLICATES = 50_000
VAL_SEED = 20261208
FWER_POINT_RANGE = (0.020, 0.050)
FWER_WILSON_UPPER_MAX = 0.055
WILSON_HALFWIDTH_TARGET = 0.002

# Test A yapısı: 12 işlem = 4 küme × 3 yuva; havuz 20 küme
K_CLUSTERS_A = 4
POOL_CLUSTERS_A = 20

# Test B yapısı: 102 işlem = 34 küme × 3; havuz 60 küme
K_CLUSTERS_B = 34
POOL_CLUSTERS_B = 60
DELTA_PCT = 5.0
TB_FAMILIES = 200
TB_SEED = 20261209
POWER_TARGET_FAMILY = 0.80


def wilson_ci(k, n, z=1.959963985):
    """Wilson %95 güven aralığı (oran k/n)."""
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return centre - half, centre + half


def _chunk_size(k_clusters):
    """Bellek sınırı: çekim başına toplama ~2M elemanı aşmasın."""
    return max(1, int(2_000_000 / (DRAWS * k_clusters)))


def _pvals(rng, n_fam, k_clusters, pool_clusters, delta_pct=0.0):
    """(n_fam, N_VARIANTS) ampirik-null p-değerleri.

    DGP: yuva değeri = σ·(a·M0 + b·f_t + c·w_s). Her çekim k küme seçer
    (geri koymalı; her kümenin 3 yuvası alınır) → istatistik = seçilen
    işlem getirilerinin ortalaması + uygulama gürültüsü. Gözlem (çekim 0)
    H0 altında kontrollerle değişilebilir; delta_pct > 0 ise yalnız
    gözleme etki eklenir (Test B alternatifi).
    """
    n_trades = k_clusters * SLOTS_PER_CLUSTER
    out = np.empty((n_fam, N_VARIANTS))
    chunk = _chunk_size(k_clusters)
    for start in range(0, n_fam, chunk):
        f = min(chunk, n_fam - start)
        m0 = rng.standard_normal((f, 1))                     # piyasa
        ft = rng.standard_normal((f, pool_clusters))         # zaman kümeleri
        ws = rng.standard_normal((f, pool_clusters * SLOTS_PER_CLUSTER))
        ft_flat = ft.reshape(-1)
        ws_flat = ws.reshape(-1)
        fam_off_e = np.arange(f)[:, None, None] * pool_clusters
        fam_off_w = np.arange(f)[:, None, None, None] \
            * (pool_clusters * SLOTS_PER_CLUSTER)
        exec_sd = EXEC_NOISE_PCT / math.sqrt(n_trades)
        for v in range(N_VARIANTS):
            idx = rng.integers(0, pool_clusters,
                               (f, DRAWS, k_clusters))
            e_pick = ft_flat[fam_off_e + idx]                # (f,D,k)
            widx = idx[..., None] * SLOTS_PER_CLUSTER \
                + np.arange(SLOTS_PER_CLUSTER)               # (f,D,k,S)
            w_pick = ws_flat[(fam_off_w + widx).reshape(-1)] \
                .reshape(f, DRAWS, k_clusters, SLOTS_PER_CLUSTER)
            e_mean = e_pick.mean(axis=2)                     # (f,D)
            w_mean = w_pick.mean(axis=(2, 3))                # (f,D)
            comp = (A_MKT * m0[:, :, None]                   # (f,1,1)
                    + B_CLS * e_mean[:, :, None]
                    + C_IDO * w_mean[:, :, None])            # (f,D,1)
            stat = (SIGMA_TRADE_PCT * comp
                    + rng.normal(0.0, exec_sd,
                                 (f, DRAWS, 1)))[:, :, 0]    # (f,D)
            if delta_pct:
                stat[:, 0] += delta_pct
            obs = stat[:, 0]
            out[start:start + f, v] = (
                1.0 + (stat[:, 1:] >= obs[:, None]).sum(axis=1)) / DRAWS
    return out


def _holm(p):
    """Holm step-down, aile alfa. Dönüş: (aile_red, varyant_başı_red)."""
    m = p.shape[1]
    order = np.argsort(p, axis=1)
    ps = np.take_along_axis(p, order, axis=1)
    thr = ALPHA_FAMILY / (m - np.arange(m))
    ok = ps <= thr
    nrej = np.cumprod(ok, axis=1).sum(axis=1)
    fam = nrej > 0
    rank = np.empty_like(order)
    rows = np.arange(p.shape[0])[:, None]
    rank[rows, order] = np.arange(m)[None, :]
    per = rank < nrej[:, None]
    return fam, per


class TestANullFWER(unittest.TestCase):
    """Sentetik null altında aile FWER'i nominalle uyumlu olmalı."""

    def test_null_fwer_dev_then_validation(self):
        # ---- GELİŞTİRME aşaması (PASS hükmü VERİLMEZ) -------------------
        rng = np.random.default_rng(DEV_SEED)
        p_dev = _pvals(rng, DEV_REPLICATES, K_CLUSTERS_A, POOL_CLUSTERS_A)
        fam_dev, per_dev = _holm(p_dev)
        print(f"\n[Test A v2 GELİŞTİRME] aile={DEV_REPLICATES} "
              f"FWER={fam_dev.mean():.4f} "
              f"varyant-FPR={per_dev.mean():.4f} "
              f"(red: {int(fam_dev.sum())} aile / "
              f"{int(per_dev.sum())} hipotez)")

        # ---- BAĞIMSIZ DOĞRULAMA (tek atış; PASS hükmü burada) -----------
        rng = np.random.default_rng(VAL_SEED)
        p = _pvals(rng, VAL_REPLICATES, K_CLUSTERS_A, POOL_CLUSTERS_A)
        fam, per = _holm(p)
        n_fam_rej = int(fam.sum())
        n_hyp_rej = int(per.sum())
        fwer = n_fam_rej / VAL_REPLICATES
        fpr = n_hyp_rej / (VAL_REPLICATES * N_VARIANTS)
        lo, hi = wilson_ci(n_fam_rej, VAL_REPLICATES)
        half = (hi - lo) / 2.0
        print(f"\n[Test A v2 DOĞRULAMA] aile={VAL_REPLICATES} "
              f"kontrol/çekim={DRAWS} varyant={N_VARIANTS} "
              f"Holm alfa={ALPHA_FAMILY}")
        print(f"  aile-red sayısı: {n_fam_rej}; varyant-red sayısı: "
              f"{n_hyp_rej}")
        print(f"  FWER={fwer:.4f}  Wilson95=[{lo:.4f}, {hi:.4f}] "
              f"yarı-genişlik={half:.4f} (hedef <= "
              f"{WILSON_HALFWIDTH_TARGET})")
        print(f"  varyant-başı FPR={fpr:.4f}")
        print(f"  kabul aralığı: FWER ∈ {FWER_POINT_RANGE}, "
              f"Wilson_üst <= {FWER_WILSON_UPPER_MAX}")
        self.assertGreaterEqual(fwer, FWER_POINT_RANGE[0],
                                "aşırı-konservatif: prosedür boş")
        self.assertLessEqual(fwer, FWER_POINT_RANGE[1],
                             "FWER nominal alfa üzeri: kontrol YOK")
        self.assertLessEqual(hi, FWER_WILSON_UPPER_MAX,
                             "Wilson üst sınırı kabul eşiğini aşıyor")
        self.assertLessEqual(half, WILSON_HALFWIDTH_TARGET,
                             "MC belirsizliği hedefi aşıyor")


class TestBPower(unittest.TestCase):
    """Düzeltilmiş prosedürle sentetik alternatif gücü (Test A sonrası)."""

    def test_power_family(self):
        rng = np.random.default_rng(TB_SEED)
        p = _pvals(rng, TB_FAMILIES, K_CLUSTERS_B, POOL_CLUSTERS_B,
                   delta_pct=DELTA_PCT)
        fam, per = _holm(p)
        fam_power = fam.mean()
        per_power = per.mean()
        lo, hi = wilson_ci(int(fam.sum()), TB_FAMILIES)
        print(f"\n[Test B v2] aile={TB_FAMILIES} δ=+{DELTA_PCT} %/işlem "
              f"n={K_CLUSTERS_B * SLOTS_PER_CLUSTER} işlem/varyant")
        print(f"  aile-düzeyi güç={fam_power:.4f} "
              f"Wilson95=[{lo:.4f}, {hi:.4f}] (hedef >= "
              f"{POWER_TARGET_FAMILY})")
        print(f"  varyant-başı Holm gücü={per_power:.4f} (ikincil; aile "
              f"düzeltmesi α/{N_VARIANTS} eşiğinde çalışır)")
        self.assertGreaterEqual(fam_power, POWER_TARGET_FAMILY)


if __name__ == "__main__":
    unittest.main(verbosity=2)
