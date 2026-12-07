#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Talimat E §2.3 — Güç varsayım denetimi.

Bileşenler:
  1. Varsayım denetimi (A1-A8): donmuş Test B ilk-adım güç formülünün her
     örtük/açık varsayımı listelenir, dayanağı etiketlenir
     (FROZEN / MEASURED / ASSUMPTION / SIMULATED-denetim).
  2. k_eff duyarlılıklı güç tablosu: §2.2 çıktısındaki k_eff değerlerinde
     (ızgara uçları + bootstrap quantile'ları) donmuş formülle güç.
  3. Blok-bootstrap güç simülasyonu (SIMULATED): Monte Carlo, gerçek
     getiri OKUMADAN varsayımları tek tek gevşeterek güç sonucunun
     yönünü ölçer.
  4. FAIL/INSUFFICIENT öncelik çakışmayan karar ağacı: her kapı TAM OLARK
     bir etiket alır; FAIL ile INSUFFICIENT asla aynı kapıda birleşmez.

YASAKLAR (bağlayıcı — talimat §2.3): σ, δ, korelasyon, n, aile (family),
MME parametreleri DÜŞÜRÜLMEDİ ve değiştirilmedi. Bu script güç ARTIRMA
girişimi DEĞİLDİR; donmuş A2 rapor sayıları korunur.

Simülasyon modeli (yorum — PROPOSED; gerçek forward-return OKUNMAZ):
    r_ij = δ + u_i + e_ij + m_ij
      u_i  gün şoku:        Var = σ²·0.30  (AR(1), φ kalibreli)
      e_ij işlem-içi şok:   Var = σ²·0.40  (iid)
      m_ij ölçüm hatası:    Var = 0.25     (iid)
  Donmuş koşullu sd formülünün üç terimi bu modele birebir karşılık
  gelir: cond_sd²(n,k) = σ²·0.30/k + σ²·0.40/n + 0.25/n.
  Küme boyutları (gün başına flip sayısı) AMPİRİK diziden gelir
  (yalnız zaman damgaları — getiri OKUNMAZ); senaryolarda Politis-Romano
  blok bootstrap ile yeniden örneklenir (aktivite otokorelasyonu korunur).

Deterministik: senaryo başına sabit tohum (seed). Çıktı JSON + exit 0;
kapı ihlali → SystemExit (fail-closed).
"""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from canary_research.random_entry.ess_sensitivity_20261207 import (  # noqa: E402
    BAR_MS, DAY_MS, DELTA_C1, DELTA_C2, SIGMA, Z0,
    autocorr, build_series, cond_sd, first_step_power, load_flips, phi,
    sum_autocorr_firstneg)

OUT_JSON = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/power_assumptions_20261207.json")
ESS_JSON = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/ess_sensitivity_20261207.json")

# donmuş tasarım sabitleri (testb_power_realistic_20261207.json ile aynı)
N_TRADES = 31857            # K2 count-only ÜST SINIR (brain filtreleri hariç)
K_DAYS = 1580               # belirgin gün kümesi (Görev 1)
K_EFF = 205                 # Görev 1 ESS noktası
SUM_RHO_TARGET = 3.3547     # Görev 1: Σρ̂ (günlük, yıl-detrend, ilk-negatif)
POWER_MIN = 0.50            # "yeterli güç" eşiği (A2: güç < 0,50 → yetersiz)
V_U = SIGMA ** 2 * 0.30     # gün-şok varyansı (formül terimi 1)
V_E = SIGMA ** 2 * 0.40     # işlem-içi şok varyansı (formül terimi 2)
V_M = 0.25                  # ölçüm hatası varyansı (formül terimi 3)
N_REP = 4000                # Monte Carlo replikası (senaryo başına)
BLOCK_DAYS = 14             # blok-bootstrap ortalama blok uzunluğu (gün)
SIZE_CORR = 0.30            # aktivite-oynaklık bağlantısı senaryosu (SIMULATED)
SEED = 20261208


# ---- 1. varsayım denetimi --------------------------------------------------
def assumption_audit():
    """Donmuş güç formülünün varsayımları — statik kayıt (sayı ÜRETMEZ)."""
    return [
        {"id": "A1", "assumption": "z-test normallik: istatistik ~ Normal "
         "(ilk-adım, tek eşik Z0)", "basis": "ASSUMPTION",
         "audit": "istatistik fiilen gün-şok toplamına dayanır (u terimi "
         "sd'si 0,643; e terimi 0,059; m terimi 0,003) → CLT ~k_eff şok "
         "üzerinden; S5 senaryosunda t(5) innovation ile SIMULATED denetlenir"},
        {"id": "A2", "assumption": "Varyans ayrışması sabitleri 0.30 / 0.40 "
         "/ 0.5 (küme-içi/idio/ölçüm)", "basis": "FROZEN (A2.1 yerleşik "
         "tasarım; testb_power_realistic ile birebir)",
         "audit": "değiştirilmez — talimat §2.3 YASAK (korelasyon düşürme); "
         "simülasyon modeline birebir yorumlanır (PROPOSED)"},
        {"id": "A3", "assumption": "k (küme sayısı) bilinen sabit",
         "basis": "AUDITED (§2.2)",
         "audit": "k_eff yöntem-duyarlı: ızgara [128.9 - 1939.4], günlük-"
         "detrend [204.9 - 644.8]; güç tablosu tüm aralığı tarar"},
        {"id": "A4", "assumption": "δ sabitleri C1=0.3023 / C2=0.4887",
         "basis": "FROZEN-PROPOSED (hiçbiri benimsenmedi)",
         "audit": "değiştirilmez; tablolar her iki δ için ayrı raporlanır"},
        {"id": "A5", "assumption": "Z0=2.2414 (Holm ilk-adım eşiği); tek "
         "bakış — ardışık/izleme düzeltmesi yok", "basis": "FROZEN",
         "audit": "değiştirilmez; izleme düzeltmesi EKLENMEZ (ek, gücü "
         "daha da düşütürdüğü için yön açısından gereksiz)"},
        {"id": "A6", "assumption": "n = 31857 (count-only üst sınır)",
         "basis": "AUDITED (yön biliniyor)",
         "audit": "brain kalite/maliyet filtreleri ve kapasite-2 DAHİL "
         "DEĞİL → gerçek aday n ≤ 31857 → gerçek güç ≤ tablo değeri "
         "(güç n'de artan); §2.1 aggregate nihai aday sayısını verince "
         "ara değer not edilir — üst sınır kullanımı kararı KORUR"},
        {"id": "A7", "assumption": "eşit küme boyutları (0.40/n terimi "
         "örtük)", "basis": "ASSUMPTION",
         "audit": "ampirik gün başına flip dağılımı (cv, uç günler) S2/S3 "
         "senaryolarında SIMULATED denetlenir; trade_mean tahmincisinde "
         "e terimi boyutlardan bağımsız TAM, u terimi cv² ile şişer"},
        {"id": "A8", "assumption": "gün kümeleri bağımsız (k=1580 kullanımı)",
         "basis": "ASSUMPTION → AUDITED (Görev 1)",
         "audit": "günlük seri Σρ̂=3.3547 ölçüldü (k_eff=205); AR(1) gün "
         "şoku senaryosu (φ kalibre) ile SIMULATED denetlenir"},
    ]


# ---- 2. k_eff duyarlılıklı güç tablosu -------------------------------------
def keff_power_table():
    """§2.2 k_eff değerlerinde donmuş formülle güç + karar sütunu.

    'method_valid' = blok birimi GÜN olan noktalar (günlük agregasyon,
    gün-blok bootstrap, sembol-küme). 4h agregasyonunun k_eff'i
    (maks. 1939.4) gün-içi ortak faktörü blok SAYMADIĞI için yöntem
    açısından geçersiz üst sınırdır (§2.2 rapor notu) — tabloda ayrı
    işaretlenir, karar dışı bırakılır.
    """
    k_points = [
        ("ızgara minimum (tüm agregasyonlar)", 128.9, "mixed"),
        ("sembol-kümeli bootstrap q5", 193.7, "daily"),
        ("Görev 1 noktası (205)", 205.0, "daily"),
        ("gün-blok bootstrap q50 (28g)", 236.2, "daily"),
        ("gün-blok bootstrap q50 (14g)", 266.4, "daily"),
        ("gün-blok bootstrap q50 (7g)", 336.2, "daily"),
        ("günlük-detrend ızgara maksimum", 644.8, "daily"),
        ("tüm ızgara maksimum (4h — yöntem-geçersiz üst sınır)",
         1939.4, "4h-invalid-unit"),
    ]
    rows = []
    for label, k, agg in k_points:
        p1 = first_step_power(DELTA_C1, N_TRADES, k)
        p2 = first_step_power(DELTA_C2, N_TRADES, k)
        rows.append({
            "k_eff_point": label, "k": k, "aggregation": agg,
            "power_C1": p1, "power_C2": p2,
            "verdict_C1": ("YETERSIZ_GUC" if p1 < POWER_MIN
                           else "esik_ustu"),
            "verdict_C2": ("YETERSIZ_GUC" if p2 < POWER_MIN
                           else "esik_ustu")})
    return {
        "rows": rows,
        "robust_C1_all_points": all(r["power_C1"] < POWER_MIN
                                    for r in rows),
        "robust_C2_method_valid_points": all(
            r["power_C2"] < POWER_MIN for r in rows
            if r["aggregation"] != "4h-invalid-unit"),
        "c2_threshold_crossing_note":
            "C2 yalnız 4h uç noktasında (k=1939.4 → 0.5065) eşiğin hemen "
            "üstüne çıkar; bu agregasyon blok birimi gün OLMADIĞI için "
            "yöntem-geçersizdir (§2.2). Tüm yöntem-geçerli noktalarda "
            "C2 < 0.50 (maks. 0.1826 @ k=644.8).",
        "note": "σ/δ/n/aile donmuş; yalnız k varyasyonu. C1 tüm noktalarda "
                "< 0.50 (maks. 0.1991 @ k=1939.4)"}


# ---- 3. simülasyon çekirdeği ------------------------------------------------
def load_day_sizes():
    """Ampirik gün başına flip sayıları (yalnız zaman damgaları)."""
    flips, _engine_sha = load_flips()
    series = build_series(flips)
    # yalnız BELİRGİN günler (flip taşıyan) — takvim sıfırları blok değil
    # (Görev 1 / §2.2 tanımıyla aynı)
    sizes = np.array(series["cal_raw"], dtype=float)
    sizes = sizes[sizes > 0]
    if int(sizes.sum()) != N_TRADES:
        raise SystemExit(
            f"ABORT: gün boyutları kapısı FAIL (toplam {int(sizes.sum())}"
            f" != {N_TRADES})")
    if len(sizes) != K_DAYS:
        raise SystemExit(
            f"ABORT: gün sayısı kapısı FAIL ({len(sizes)} != {K_DAYS})")
    return sizes, series


def calibrate_phi(target_sum_rho=SUM_RHO_TARGET, max_lag=14, n=200_000,
                  seed=1):
    """AR(1) φ'sini Σρ̂(ilk-negatif, ≤max_lag) hedefine kalibre et.

    AR(1)'de ρ_k = φ^k > 0 (φ>0) → ilk-negatif kesim tetiklenmez,
    Σρ̂ = φ(1−φ^max_lag)/(1−φ). Bisection ile ters çözülür.
    """
    def sum_rho(phi_):
        eta = np.random.default_rng(seed).standard_normal(n)
        eta *= math.sqrt(1.0 - phi_ ** 2)
        u = np.empty(n)
        u[0] = eta[0]
        for t in range(1, n):
            u[t] = phi_ * u[t - 1] + eta[t]
        s, _used = sum_autocorr_firstneg(u, max_lag)
        return s

    lo, hi = 0.5, 0.95                    # Σρ̂(0.5)≈0.99 < 3.35 < Σρ̂(0.95)≈18
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if sum_rho(mid) < target_sum_rho:
            lo = mid
        else:
            hi = mid
    phi_star = 0.5 * (lo + hi)
    achieved = sum_rho(phi_star)
    if abs(achieved - target_sum_rho) > 0.05:
        raise SystemExit(
            f"ABORT: φ kalibrasyonu FAIL (Σρ̂={achieved:.4f} vs hedef "
            f"{target_sum_rho})")
    return phi_star, achieved


def resample_blocks(x, mean_block, rng):
    """Politis-Romano dairesel blok yeniden örnekleme — bir seri üretir
    (ess_sensitivity.stationary_block_bootstrap ile AYNI blok mantığı)."""
    n = len(x)
    p = 1.0 / float(mean_block)
    idx = []
    while len(idx) < n:
        start = rng.integers(0, n)
        length = rng.geometric(p)
        idx.extend((start + np.arange(length)) % n)
    return x[np.array(idx[:n])]


def normalize_sizes(raw):
    """Yeniden örneklenen boyutları toplamı tam n yapan şekilde ölçekle
    (n etkisini izole etmek için — dağılım/düzen etkisi KALIR).
    Invariant: çıktı ≥ 1 ve toplamı TAM N_TRADES (negatif/0 boyut
    imkânsız — day_mean bölmesi güvenli)."""
    s = float(raw.sum())
    scaled = np.maximum(np.round(raw * (N_TRADES / s)).astype(int), 1)
    diff = N_TRADES - int(scaled.sum())
    if diff > 0:
        scaled[int(np.argmax(scaled))] += diff
    elif diff < 0:
        # eksikliği en büyük elemanlardan, 1'in altına DÜŞMEDEN düş
        need = -diff
        for idx in np.argsort(-scaled):
            if need == 0:
                break
            take = min(int(scaled[idx]) - 1, need)
            if take > 0:
                scaled[idx] -= take
                need -= take
        if need != 0:                       # kapasite: Σ(sᵢ−1) ≥ eksik
            raise SystemExit("ABORT: boyut normalizasyonu çözülemedi")
    assert int(scaled.sum()) == N_TRADES and scaled.min() >= 1
    return scaled.astype(float)


def ar1_shocks(n_rep, k, phi_, rng, innov="normal"):
    """(n_rep, k) duraklı AR(1) gün şokları; Var(u) = V_U."""
    if innov == "normal":
        eta = rng.standard_normal((n_rep, k))
    elif innov == "t5":
        eta = rng.standard_t(5, (n_rep, k)) * math.sqrt(3.0 / 5.0)
    else:
        raise ValueError(innov)
    eta *= math.sqrt(V_U * (1.0 - phi_ ** 2))
    u = np.empty((n_rep, k))
    u[:, 0] = eta[:, 0]
    for t in range(1, k):
        u[:, t] = phi_ * u[:, t - 1] + eta[:, t]
    return u


def simulate_scenario(name, sizes_src, phi_, estimator="trade_mean",
                      innov="normal", size_corr=0.0, n_rep=N_REP, seed=None):
    """Bir senaryo: δ=0 çekirdek çizimleri x̄_0 → tüm (k_se, δ) hücreleri.

    Model: r_ij = δ + u_i + e_ij + m_ij; tahminci x̄ (trade_mean veya
    day_mean); z = x̄/cond_sd(n, k_se); red: z > Z0.
    Normallik altında e/m terimleri TAM toplanır (CLT taklidi değil,
    kesin dağılım); u terimi gerçek AR(1) dizisinden gelir.
    """
    k = K_DAYS
    global EMP_SIZES
    if EMP_SIZES is None:
        EMP_SIZES = load_day_sizes()[0]
    rng = np.random.default_rng(seed if seed is not None else
                                abs(hash(name)) % (2 ** 32))
    # gün boyutları: sabit ampirik dizi VEYA replika başına blok örneği
    if sizes_src == "empirical":
        sizes = np.tile(EMP_SIZES, (n_rep, 1))
        per_rep_sizes = False
    elif sizes_src == "equal":
        sizes = np.full((n_rep, k), N_TRADES / k)
        per_rep_sizes = False
    else:                                   # "blockboot"
        sizes = np.empty((n_rep, k))
        for r in range(n_rep):
            sizes[r] = normalize_sizes(resample_blocks(EMP_SIZES,
                                                       BLOCK_DAYS, rng))
        per_rep_sizes = True

    u = ar1_shocks(n_rep, k, phi_, rng, innov)
    if size_corr > 0.0:
        # aktivite-oynaklık bağlantısı (SIMULATED): corr(u, z_size) = c
        z_size = (sizes - sizes.mean(axis=1, keepdims=True)) / \
            sizes.std(axis=1, keepdims=True)
        u = math.sqrt(1.0 - size_corr ** 2) * u + \
            size_corr * math.sqrt(V_U) * z_size

    if estimator == "trade_mean":
        # x̄ = δ + Σ n_i u_i / n + e-agg + m-agg   (e/m TAM toplanır)
        u_term = (sizes * u).sum(axis=1) / N_TRADES
        e_term = rng.standard_normal(n_rep) * math.sqrt(V_E / N_TRADES)
        m_term = rng.standard_normal(n_rep) * math.sqrt(V_M / N_TRADES)
    else:                                    # day_mean
        # x̄ = δ + mean(u) + (1/k)Σ N(0, V_E/n_i) + (1/k)Σ N(0, V_M/n_i)
        u_term = u.mean(axis=1)
        if per_rep_sizes:
            e_term = (rng.standard_normal((n_rep, k)) /
                      np.sqrt(sizes)).mean(axis=1) * math.sqrt(V_E)
            m_term = (rng.standard_normal((n_rep, k)) /
                      np.sqrt(sizes)).mean(axis=1) * math.sqrt(V_M)
        else:
            e_term = rng.standard_normal(n_rep) * math.sqrt(
                V_E * float((1.0 / sizes[0]).sum()) / k ** 2)
            m_term = rng.standard_normal(n_rep) * math.sqrt(
                V_M * float((1.0 / sizes[0]).sum()) / k ** 2)
    x0 = u_term + e_term + m_term           # δ=0 çekirdeği

    cells = []
    for k_se in (K_DAYS, K_EFF):
        se = cond_sd(N_TRADES, k_se)
        z0 = x0 / se                         # δ=0 z-istatistiği
        for d_label, delta in (("H0_size", 0.0),
                               ("C1", DELTA_C1), ("C2", DELTA_C2)):
            rej = float(((z0 + delta / se) > Z0).mean())
            mc_se = math.sqrt(max(rej * (1.0 - rej), 1e-12) / n_rep)
            cells.append({
                "scenario": name, "k_se": k_se, "delta": d_label,
                "empirical_reject_rate": round(rej, 4),
                "mc_se": round(mc_se, 4),
                "formula_power": (round(phi(delta / se - Z0), 4)
                                  if delta else round(1.0 - phi(Z0), 4)),
                "diff_emp_minus_formula": round(rej - (
                    phi(delta / se - Z0) if delta else 1.0 - phi(Z0)), 4)})
    return cells


# ---- 4. karar ağacı ---------------------------------------------------------
def classify_gate(inputs_resolvable, threshold_met, power_ok):
    """FAIL/INSUFFICIENT öncelik ÇAKIŞMAYAN karar ağacı.

    Sıra (bağlayıcı): (1) değerlendirilebilirlik → (2) eşik → (3) güç.
    Çıktı KÜMESİ tek etikettir; FAIL ile INSUFFICIENT yapısal olarak
    aynı kapıda birleşemez (ilk soru değerlendirilebilirliktir).
    """
    if not inputs_resolvable:
        return "INSUFFICIENT"                # girdi UNRESOLVED → sayı yok
    if threshold_met is None:
        return "INSUFFICIENT"                # ölçüm yok → karar yok
    if not threshold_met:
        return "FAIL"                        # ölçüldü, eşik sağlanmadı
    if power_ok is False:
        return "PASS_INSUFFICIENT_POWER"     # eşik sağlandı ama güç < 0.50
    return "PASS"


def aggregate_verdict(children):
    """Alt kapı etiketlerinden üst etiket — öncelik: FAIL > INSUFFICIENT
    > PASS_INSUFFICIENT_POWER > PASS. Gerekçe: kesin negatif kanıt (FAIL)
    'sonuçlanamıyor'tan (INSUFFICIENT) daha bilgilendirici; hiçbir alt
    kapı çift etiket taşıyamaz (classify_gate garantisi)."""
    order = ["FAIL", "INSUFFICIENT", "PASS_INSUFFICIENT_POWER", "PASS"]
    for label in order:
        if label in children:
            return label
    return "PASS"


def current_gate_applications(power_table):
    """Karar ağacının 2026-12-08 itibarıyla bilinen kapılara uygulanması
    (resmi GO/NO-GO ÜRETMEZ — yalnızca sınıflandırma kanıtı)."""
    power_threshold_met = not (
        power_table["robust_C1_all_points"]
        and power_table["robust_C2_method_valid_points"])
    return [
        {"gate": "guc_kapisi (A2 güç ≥ 0.50)",
         "inputs_resolvable": True,
         "threshold_met": power_threshold_met,
         "power_ok": None,
         "verdict": classify_gate(True, power_threshold_met, None),
         "evidence": "C1 tüm k noktalarında < 0.50; C2 tüm yöntem-geçerli "
                     "(gün-birim) noktalarda < 0.50 (§2.2 + §2.3 tablosu); "
                     "tek eşik aşımı 4h yöntem-geçersiz uç noktasında "
                     "(0.5065) → eşik sağlanmadı, ölçüldü → FAIL (robust)"},
        {"gate": "mme_kapisi (MME ≥ Benchmark Hurdle)",
         "inputs_resolvable": False,
         "threshold_met": None, "power_ok": None,
         "verdict": classify_gate(False, None, None),
         "evidence": "girdiler UNRESOLVED (Talimat E §3; talimat §0/14: "
                     "sayı ÜRETİLMEZ) → INSUFFICIENT"},
        {"gate": "edge_kapisi (Görev C LCB > maliyet)",
         "inputs_resolvable": True,
         "threshold_met": False, "power_ok": None,
         "verdict": classify_gate(True, False, None),
         "evidence": "4/4 varyant LCB_BELOW_COST (2026-12-05) → FAIL"},
        {"gate": "testnet_kapisi (C5 credential doğrulaması)",
         "inputs_resolvable": False,
         "threshold_met": None, "power_ok": None,
         "verdict": classify_gate(False, None, None),
         "evidence": "testnet credential UNRESOLVED → INSUFFICIENT"},
        {"gate": "placebo_kalibrasyonu (K1)",
         "inputs_resolvable": True,
         "threshold_met": True, "power_ok": True,
         "verdict": classify_gate(True, True, True),
         "evidence": "TC003 PASS (FWER üst=0.0513 ≤ 0.055) → PASS"},
    ]


# ---- main -------------------------------------------------------------------
EMP_SIZES = None                             # load_day_sizes doldurur


def main():
    global EMP_SIZES
    emp, series = load_day_sizes()
    EMP_SIZES = emp
    cv = float(emp.std() / emp.mean())
    phi_star, achieved = calibrate_phi()

    # senaryolar — her biri varsayım(ı) gevşetir; GERÇEK VERİ OKUNMAZ
    scenarios = []
    scenarios += simulate_scenario(
        "S1_esit_boyut_bagimsiz", "equal", 0.0, seed=SEED + 1)
    scenarios += simulate_scenario(
        "S1b_esit_boyut_ar1_kalibre", "equal", phi_star, seed=SEED + 7)
    scenarios += simulate_scenario(
        "S2_ampirik_boyut_bagimsiz", "empirical", 0.0, seed=SEED + 2)
    scenarios += simulate_scenario(
        "S3_blokbootstrap_boyut_ar1", "blockboot", phi_star, seed=SEED + 3)
    scenarios += simulate_scenario(
        "S4_blokbootstrap_ar1_gunort_tahminci", "blockboot", phi_star,
        estimator="day_mean", seed=SEED + 4)
    scenarios += simulate_scenario(
        "S5_blokbootstrap_ar1_t5_innovation", "blockboot", phi_star,
        innov="t5", seed=SEED + 5)
    scenarios += simulate_scenario(
        "S6_blokbootstrap_ar1_boyut_korelasyonu", "blockboot", phi_star,
        size_corr=SIZE_CORR, seed=SEED + 6)

    table = keff_power_table()
    gates = current_gate_applications(table)

    # güvenlik özürü: her kapıda TEK etiket (ağaç invariantsı)
    for g in gates:
        assert g["verdict"] in ("FAIL", "INSUFFICIENT", "PASS",
                                "PASS_INSUFFICIENT_POWER")

    doc = {
        "authority": "Talimat E §2.3 — güç varsayım denetimi (güç artırma "
                     "girişimi DEĞİL; σ/δ/korelasyon/n/aile/MME donmuş)",
        "date": "2026-12-08",
        "labels": {
            "assumption_audit": "VERIFIED (kayıt) / SIMULATED (denetim "
                                "hücreleri)",
            "keff_power_table": "VERIFIED (donmuş formül, deterministik)",
            "simulation": "SIMULATED — Monte Carlo model senaryoları; "
                          "gerçek forward-return OKUNMADI; strateji "
                          "yeterlilik kanıtı DEĞİL",
            "decision_tree": "PROPOSED (talimat §16 sınıflandırma "
                             "sözleşmesiyle uyumlu)",
            "official_go_no_go": "ÜRETİLMEDİ — talimat §2.3 bunu yasaklar",
        },
        "frozen_constants": {
            "sigma": SIGMA, "Z0": Z0, "delta_C1": DELTA_C1,
            "delta_C2": DELTA_C2, "n_trades_upper_bound": N_TRADES,
            "k_days": K_DAYS, "k_eff_gorev1": K_EFF,
            "variance_terms": {"V_U": V_U, "V_E": V_E, "V_M": V_M},
            "power_min_threshold": POWER_MIN,
        },
        "empirical_day_sizes": {
            "k_days": K_DAYS, "total_flips": int(emp.sum()),
            "mean": round(float(emp.mean()), 2),
            "sd": round(float(emp.std()), 2), "cv": round(cv, 3),
            "min": int(emp.min()), "max": int(emp.max()),
            "source": "live_chain_gap_flips_devcore_20261207.json "
                      "(yalnız zaman damgaları)",
        },
        "ar1_calibration": {
            "target_sum_rho": SUM_RHO_TARGET, "achieved": round(achieved, 4),
            "phi_star": round(phi_star, 4),
            "note": "AR(1) yalnız Σρ̂ üzerinden kalibre (k_eff=205 ile "
                    "tutarlı); ölçülen ρ1=0.64'ten implications farkı "
                    "vardır — senaryo, tahmin DEĞİL",
        },
        "assumption_audit": assumption_audit(),
        "keff_power_table": table,
        "simulation_SIMULATED": {
            "n_rep_per_scenario": N_REP, "block_days": BLOCK_DAYS,
            "size_corr_scenario": SIZE_CORR, "seed": SEED,
            "cells": scenarios,
            "reading_guide": "S1 (bağımsızlık) formülle yalnız k_se=1580 "
                             "hücresinde birebir; k_se=205 hücresi aşırı-"
                             "düzeltme (muhafazakâr). S1b (AR(1) kalibre) "
                             "k_se=205 hücresiyle birebir — k_eff düzeltmesi "
                             "hedef bağımlılık altında testi kalibre eder. "
                             "S2-S6 varsayım gevşetmeler. diff < 0 → formül "
                             "iyimser (gerçek güç DAHA düşük); diff > 0 → "
                             "formül kötümser / boyut şişmesi (k_se hücre-"
                             "lerinde izlenir)",
        },
        "decision_tree": {
            "classify_rules": [
                "1) girdiler çözülemez → INSUFFICIENT",
                "2) ölçüm yok → INSUFFICIENT",
                "3) eşik sağlanmıyor → FAIL",
                "4) eşik sağlandı + güç < 0.50 → PASS_INSUFFICIENT_POWER",
                "5) eşik + güç → PASS",
            ],
            "non_conflict_proof": "classify_gate tek soru sırasıyla tek "
                                  "etiket üretir; FAIL ∧ INSUFFICIENT "
                                  "aynı kapıda imkânsız (ilk dallar "
                                  "ayrık)",
            "aggregate_precedence": ["FAIL", "INSUFFICIENT",
                                     "PASS_INSUFFICIENT_POWER", "PASS"],
            "current_applications": gates,
            "aggregate_now": aggregate_verdict([g["verdict"]
                                                for g in gates]),
        },
    }
    with open(OUT_JSON, "w") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(f"[ok] {OUT_JSON}")
    print(f"[guc] C1 tüm noktalar < 0.50: "
          f"{table['robust_C1_all_points']}; C2 yöntem-geçerli "
          f"noktalar < 0.50: {table['robust_C2_method_valid_points']}")
    for g in gates:
        print(f"[gate] {g['gate']:42s} -> {g['verdict']}")


if __name__ == "__main__":
    main()
