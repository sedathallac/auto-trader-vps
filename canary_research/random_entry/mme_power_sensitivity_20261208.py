#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Talimat F §4 — MME ve Test B gücü: bileşen ayrımı + duyarlılık.

Bağlayıcı kurallar (talimat F §4 + §0):
  - ETH benchmark senaryosu AYRI raporlanır (donmuş A1 risk-eşleştirilmiş
    ölçüden; seçim kuralı BTC kalır).
  - C2 ve 0,5×C2 (SM) AYRI bileşenler olarak gösterilir; C2'nin gerçek
    belirsizliği temsil ettiği INSUFFICIENT → MME UNRESOLVED korunur.
  - Operatörün alıntıladığı "1,89335 %/işlem" yalnız PROPOSED etiketiyle
    kaydedilir; "~%2,6" ve "%3,88" önceden benimsenmiş eşik OLARAK
    KULLANILMAZ (repo içi birebir kaynakları da YOK — bkz. kanıt bölümü).
  - δ = μ_alt − MME ayrımı korunur; μ_alt operatör kararı gerektirir.
  - Yeni varyans pilotu (TC014) + episode örneklem büyüklüğü bilinse bile
    KESİN σ/δ/güç iddiası ÜRETİLMEZ — yalnız KOŞULLU duyarlılık ızgarası.
  - Hiçbir değer BENİMSENMEZ; resmi PASS/GO/NO-GO ÜRETİLMEZ.

Donmuş formül (A2.1 — değiştirilmez):
    sd²(n,k) = σ²·(0,30/k + 0,40/n) + (0,5/√n)²
    güç      = Φ(δ/sd − z0);  z0 = 2,2414 (Holm α/4);  z_β = 0,8416

Yeni bağımlılık modeli (TC014 episode pilotu): işlem-episode getirileri
bağımlı (ACF1=0,307 anlamlı; LB RED) → n_eff = Newey-West K5/K10/K20 =
155,3/145,0/151,8. Model B sd'si n_eff üzerinden kurulur.

Deterministik (raslantı YOK). Kapı ihlali → SystemExit (fail-closed).
"""
import json
import math
import os
import sys

DEFAULT_BENCH = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "benchmark_hurdle_risk_matched_20261207.json")
DEFAULT_MU_ALT = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/mme_mu_alt_20261206.json")
DEFAULT_VARIANCE = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "variance_pilot_20261208/variance_pilot_20261208_v2.json")
DEFAULT_POWER = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "testb_power_realistic_20261207.json")
DEFAULT_OUT = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "mme_power_sensitivity_20261208/mme_power_sensitivity_20261208.json")

# donmuş sabitler (kaynak JSON'larla birebir — değiştirilmez)
Z0_HOLM = 2.2414               # Holm ilk adım eşiği (A2.1 donmuş)
Z_BETA = 0.8416                # güç 0,80 karşılığı (mme_mu_alt donmuş)
SIGMA_OLD_FROZEN = 16.737      # %/işlem — Görev C V0 (n=12; A2.1 donmuş)
C1_BENCHMARK = 0.3023          # %/işlem — PROPOSED (mme_mu_alt)
C2_PT = 0.4887                 # %/işlem — PROPOSED üst-tahmin
SM_MULT = 0.5                  # K3 kuralı: SM = 0,5×C2
C2_ALT_50PCT = 0.1512          # senaryo — operatör onayı olmadan nihai DEĞİL
H_PT_BTC = 0.7029              # %/işlem — risk-eşleştirilmiş BTC (A1)
H_PT_ETH = 1.1603              # %/işlem — risk-eşleştirilmiş ETH (A1)
N_OLD = 12                     # σ_eski örneklemi (Görev C V0)
N_PILOT = 268                  # TC014 kapalı işlem-episode
K_DAYS_PILOT = 226             # TC014 farklı giriş günü
N_EPISODES_TOTAL = 21031       # TC012A DEV episode (sayım — sonuç YOK)
N_FILLED_EPISODES = 268        # TC012A FILLED (2 sansürlü hariç)
N_CAPACITY_BLOCKED = 20761     # TC012A kapasite-engelli episode


# ---- saf fonksiyonlar (birim testli) ----------------------------------------
def sd_cluster(n, k, sigma_pct):
    """A2.1 donmuş küme formülü: sd(n,k) [%/işlem]."""
    return math.sqrt(sigma_pct ** 2 * (0.30 / k + 0.40 / n)
                     + (0.5 / math.sqrt(n)) ** 2)


def sd_eff(n_eff, sigma_pct):
    """Model B (TC014 bağımlılık): etkin örneklem üzerinden sd.

    sd² = σ²/n_eff + (0,5/√n_eff)² — küme terimi n_eff içinde eritilmiş
    kabul edilir (Newey-West uzun-erişim varyansı bağımlılığı taşır).
    """
    return math.sqrt(sigma_pct ** 2 / n_eff
                     + (0.5 / math.sqrt(n_eff)) ** 2)


def normal_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def power_first_step(delta_pct, sd_pct, z0=Z0_HOLM):
    """Holm ilk-adım gücü: Φ(δ/sd − z0)."""
    return normal_cdf(delta_pct / sd_pct - z0)


def required_n_cluster(n_eff, n_total, sigma_pct, delta_pct,
                       z0=Z0_HOLM, z_beta=Z_BETA):
    """Güç 0,80 için gerekli n (Model B, KAPALI biçim).

    n_req = ρ·σ²·(z0+zβ)²/δ²;  ρ = n_eff/n (bağımlılık yoğunluğu).
    (0,5/√n)² ölçüm-gürültü terimi kapalı çözümden ÇIKARILDI (yaklaşık;
    hücre KOŞULLU duyarlılıktır, kesin iddia değil).
    """
    if delta_pct <= 0:
        return None
    rho = n_eff / n_total
    return rho * sigma_pct ** 2 * (z0 + z_beta) ** 2 / delta_pct ** 2


# ---- donmuş girdi okuma + kapılar -------------------------------------------
def load_frozen_inputs(bench_path, mu_alt_path, variance_path):
    with open(bench_path) as fh:
        bench = json.load(fh)
    with open(mu_alt_path) as fh:
        mu_alt = json.load(fh)
    with open(variance_path) as fh:
        var = json.load(fh)
    eth = bench["benchmarks"]["eth"]["risk_matched"]
    btc = bench["benchmarks"]["btc"]["risk_matched"]
    # kapılar — donmuş değerler birebir (değişmişse ABORT)
    if abs(eth["per_trade_equivalent_pct"] - H_PT_ETH) > 1e-6:
        raise SystemExit("ABORT: ETH H_pt kapısı FAIL (benchmark JSON)")
    if abs(btc["per_trade_equivalent_pct"] - H_PT_BTC) > 1e-6:
        raise SystemExit("ABORT: BTC H_pt kapısı FAIL (benchmark JSON)")
    comp = mu_alt["MME_components"]
    if abs(comp["C1_benchmark"]["pct_per_trade"] - C1_BENCHMARK) > 1e-9:
        raise SystemExit("ABORT: C1 kapısı FAIL (mme_mu_alt JSON)")
    if abs(comp["C2_cost_uncertainty_reserve"]["pct_per_trade"]
           - C2_PT) > 1e-9:
        raise SystemExit("ABORT: C2 kapısı FAIL (mme_mu_alt JSON)")
    if abs(comp["C2_cost_uncertainty_reserve"]["ALTERNATIVE_50pct_scenario"]
           ["pct_per_trade"] - C2_ALT_50PCT) > 1e-9:
        raise SystemExit("ABORT: C2 50pct senaryo kapısı FAIL")
    if mu_alt["MME"]["pct_per_trade"] != mu_alt["mu_alt"]["pct_per_trade"]:
        raise SystemExit("ABORT: μ_alt=MME kapısı FAIL (δ=0 yapımı)")
    rs = var["returns_series"]
    if rs["n_closed_trade_episodes"] != N_PILOT:
        raise SystemExit("ABORT: n pilot kapısı FAIL (variance JSON)")
    sigma_new = rs["sd_pct"]
    mad_new = rs["mad_scale_pct"]
    ess = rs["ess_newey_west"]
    return eth, btc, mu_alt, sigma_new, mad_new, ess


def verify_against_frozen_power(power_path):
    """testb_power_realistic JSON ile BİREBİR doğrulama (Model A)."""
    with open(power_path) as fh:
        ref = json.load(fh)
    sd = sd_cluster(102, 34, SIGMA_OLD_FROZEN)
    checks = []
    for row in ref["power_table"][:3]:          # yerleşik tasarım satırları
        delta = row["delta_pct_per_trade"]
        got = power_first_step(delta, sd)
        if abs(got - row["first_step_power"]) > 1e-3:
            raise SystemExit(
                f"ABORT: güç birebirlik FAIL (δ={delta}: {got} vs "
                f"{row['first_step_power']})")
        checks.append({"delta_pct": delta,
                       "power_computed": round(got, 4),
                       "power_frozen_json": row["first_step_power"]})
    if abs(sd - 1.8902) > 5e-4:
        raise SystemExit("ABORT: sd(102,34) birebirlik FAIL")
    return {"sd_102_34": round(sd, 4), "checks": checks,
            "status": "BIREBIR (A2.1 + testb_power JSON)"}


# ---- duyarlılık ızgaraları (KOŞULLU — benimsenme YOK) -----------------------
def build_models(ess):
    """Bağımlılık modelleri: A donmuş küme; A-formül yeni sayım; B NW n_eff."""
    return [
        {"model": "A_YERLESIK_KUME", "kind": "cluster",
         "n": 102, "k": 34,
         "note": "A2.1 donmuş tasarım (Test B v2 yerleşik)"},
        {"model": "A_FORMULA_NEW_COUNT", "kind": "cluster",
         "n": N_PILOT, "k": K_DAYS_PILOT,
         "note": "donmuş formül, TC014 sayımlarıyla (bağımsızlık varsayımı "
                 "hâlâ içeride — pilot ACF1=0,307 bunu çürütür)"},
        {"model": "B_NW_EFF_K5", "kind": "eff",
         "n_eff": ess["K5"],
         "note": "TC014 Newey-West K5 (n_eff=155,3)"},
        {"model": "B_NW_EFF_K10", "kind": "eff",
         "n_eff": ess["K10"],
         "note": "TC014 Newey-West K10 (n_eff=145,0 — en muhafazakâr)"},
        {"model": "B_NW_EFF_K20", "kind": "eff",
         "n_eff": ess["K20"],
         "note": "TC014 Newey-West K20 (n_eff=151,8)"},
    ]


def sigma_scenarios(sigma_new, mad_new):
    return [
        {"scenario": "SIGMA_ESKI_FROZEN", "sigma_pct": SIGMA_OLD_FROZEN,
         "n_source": N_OLD,
         "label": "Görev C V0 donmuş (n=12) — DEĞİŞTİRİLMEDİ"},
        {"scenario": "SIGMA_YENI_S", "sigma_pct": sigma_new,
         "n_source": N_PILOT,
         "label": "TC014 s kestirimi — PROPOSED; ağır kuyruk + birim-"
                  "koşullu (notional tabanlı %; σ_eski ile taban farkı "
                  "doğrulanamıyor)"},
        {"scenario": "SIGMA_YENI_MAD", "sigma_pct": mad_new,
         "n_source": N_PILOT,
         "label": "TC014 MAD merkez-kütle ölçeği — İLLÜSTRATİF; ortalamaya "
                  "çıkarım için doğru dağılım ölçeği DEĞİL (s↔MAD 16× fark)"},
    ]


def delta_scenarios():
    return [
        {"scenario": "C1_BENCHMARK_MARGIN", "delta_pct": C1_BENCHMARK,
         "label": "PROPOSED bileşen marjı — δ DEĞİLDİR"},
        {"scenario": "C2_COST_RESERVE", "delta_pct": C2_PT,
         "label": "PROPOSED üst-tahmin — δ DEĞİLDİR"},
        {"scenario": "ETH_HURDLE_PT", "delta_pct": H_PT_ETH,
         "label": "ETH risk-eşleştirilmiş işlem-başı karşılık — senaryo; "
                  "δ DEĞİLDİR"},
    ]


def power_grid(models, sigmas, deltas):
    rows = []
    for m in models:
        for sg in sigmas:
            for dl in deltas:
                if m["kind"] == "cluster":
                    sd = sd_cluster(m["n"], m["k"], sg["sigma_pct"])
                    neff_disp = None
                else:
                    sd = sd_eff(m["n_eff"], sg["sigma_pct"])
                    neff_disp = m["n_eff"]
                rows.append({
                    "model": m["model"], "sigma_scenario": sg["scenario"],
                    "sigma_pct": round(sg["sigma_pct"], 4),
                    "delta_scenario": dl["scenario"],
                    "delta_pct": dl["delta_pct"],
                    "sd_pct": round(sd, 4),
                    "power_first_step_CONDITIONAL": round(
                        power_first_step(dl["delta_pct"], sd), 4),
                    "n_eff_used": neff_disp,
                })
    return rows


def required_n_grid(sigmas, deltas, ess, n_total=N_PILOT):
    rows = []
    for sg in sigmas:
        for dl in deltas:
            n_req = required_n_cluster(ess["K10"], n_total,
                                       sg["sigma_pct"], dl["delta_pct"])
            rows.append({
                "sigma_scenario": sg["scenario"],
                "sigma_pct": round(sg["sigma_pct"], 4),
                "delta_scenario": dl["scenario"],
                "delta_pct": dl["delta_pct"],
                "rho_dependency": round(ess["K10"] / n_total, 4),
                "n_required CONDITIONAL": (round(n_req, 1)
                                           if n_req else None),
                "n_available_closed_outcomes": N_PILOT,
                "note": "kapalı biçim (0,5/√n terimi hariç); KOŞULLU — "
                        "kesin gerekli-n iddiası DEĞİL",
            })
    return rows


# ---- ana akış ---------------------------------------------------------------
def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    out = DEFAULT_OUT
    if "--out" in argv:
        out = argv[argv.index("--out") + 1]

    eth, btc, mu_alt, sigma_new, mad_new, ess = load_frozen_inputs(
        DEFAULT_BENCH, DEFAULT_MU_ALT, DEFAULT_VARIANCE)
    verification = verify_against_frozen_power(DEFAULT_POWER)

    models = build_models(ess)
    sigmas = sigma_scenarios(sigma_new, mad_new)
    deltas = delta_scenarios()
    p_grid = power_grid(models, sigmas, deltas)
    rn_grid = required_n_grid(sigmas, deltas, ess)

    doc = {
        "authority": "Talimat F §4 — MME ve Test B gücü duyarlılık; kesin "
                     "σ/δ/güç iddiası ÜRETİLMEZ, hiçbir değer benimsenmez",
        "date": "2026-12-08",
        "labels": {
            "frozen_formula_verification": "VERIFIED (A2.1 + testb_power "
                                           "JSON ile birebir)",
            "components": "PROPOSED (C1/C2/SM/C3 — benimsenmedi)",
            "power_grid": "KOŞULLU duyarlılık — benimsenmedi, karar GİRİŞİ "
                          "DEĞİL",
            "required_n_grid": "KOŞULLU duyarlılık — benimsenmedi",
            "mme_value": "UNRESOLVED — sayı ÜRETİLMEDİ (K3 operatör risk "
                         "beyanı alanları BOŞ)",
            "delta_value": "UNRESOLVED — δ = μ_alt − MME; μ_alt operatör "
                           "kararı (mme_mu_alt'ta μ_alt=MME → δ=0 yapım "
                           "gereği; bileşen marjları δ DEĞİLDİR)",
            "adoption": "NONE",
        },
        "formula_frozen": {
            "sd_cluster": "sd²(n,k) = σ²(0,30/k + 0,40/n) + (0,5/√n)²",
            "sd_eff_model_b": "sd² = σ²/n_eff + (0,5/√n_eff)²",
            "power": "Φ(δ/sd − 2,2414)",
            "z0_holm": Z0_HOLM, "z_beta_power_080": Z_BETA,
        },
        "verification_birebir": verification,
        "eth_benchmark_scenario": {
            "status": "PROPOSED — senaryo olarak ayrı raporlanır "
                      "(talimat §4); seçim kuralı değişmez: hurdle = "
                      "max(nakit, BTC B&H)",
            "eth": {
                "annualized_net_pct_dev": 84.7631,
                "risk_matched_annual_pct_equity": eth[
                    "benchmark_equity_return_pct_per_year"],
                "per_trade_equivalent_pct": eth[
                    "per_trade_equivalent_pct"],
                "lambda_exposure": eth["avg_concurrent_positions_lambda"],
                "exposure_pct": eth["exposure_pct"] * 100.0,
            },
            "btc_reference": {
                "annualized_net_pct_dev": 51.3452,
                "per_trade_equivalent_pct": btc[
                    "per_trade_equivalent_pct"],
            },
            "regime_dependency": "ETH yıllık kırılım −72,6 % (2019 kısmi) "
                                  "ile +468,9 % (2020) arasında — hurdle "
                                  "rejime BAĞLIDIR; ayı yıllarda negatif "
                                  "(nakit kuralı)",
        },
        "c2_components_separate": {
            "C2_pct_per_trade_PROPOSED": C2_PT,
            "C2_provenance": "INSUFFICIENT — üst-tahmin (slip senaryo "
                             "sınırları + funding P90); gerçek belirsizlik "
                             "dağılımı ölçülmedi",
            "SM_rule": f"SM = 0,5×C2 = {round(SM_MULT * C2_PT, 4)} "
                       "%/işlem (K3 kural; revizyon YALNIZ yukarı)",
            "C2_alternative_50pct_scenario": C2_ALT_50PCT,
            "C1_benchmark_PROPOSED": C1_BENCHMARK,
            "C3_regime_margin_PROPOSED": mu_alt["MME_components"][
                "C3_regime_live_margin_PROPOSED"]["pct_per_trade"],
            "mme_mu_alt_composition_frozen_input": mu_alt["MME"][
                "pct_per_trade"],
            "mme_daily_units_symbolic_PROPOSED": 1.4360,
            "note": "mme_mu_alt (1,5821) ve mme_daily_units (1,4360) İKİ "
                    "FARKLI donmuş bileşimdir; ikisi de benimsenmedi; "
                    "MME sayısal değeri UNRESOLVED kalır",
        },
        "operator_quoted_values_NOT_ADOPTED": {
            "quoted_1_89335_pct_per_trade": {
                "value": 1.89335, "mandated_label": "PROPOSED",
                "repo_provenance": "INSUFFICIENT — repo (research_"
                                   "intelligence/*.md, canary_research/**)"
                                   "ve kanıt dizinlerinde birebir eşleşme "
                                   "YOK (2026-12-08 araması); en yakın donmuş "
                                   "değer sd(102,34)=1,8902 (KOŞULLU sd — "
                                   "eşik veya σ DEĞİL)",
                "use": "eşik olarak KULLANILMAZ; yeni veri + bağımlılık "
                       "modeliyle yeniden hesap gereklidir"},
            "quoted_approx_2_6_pct": {
                "value_approx": 2.6,
                "repo_provenance": "INSUFFICIENT — birebir eşleşme YOK; en "
                                   "yakın SM ızgarası hücresi MME "
                                   "SM_0.5×C2 = 2,6837 (PROPOSED, "
                                   "benimsenmedi)",
                "use": "eşik olarak KULLANILMAZ"},
            "quoted_3_88_pct": {
                "value_approx": 3.88,
                "repo_provenance": "INSUFFICIENT — repo ve kanıt "
                                   "dizinlerinde karşılık YOK",
                "use": "eşik olarak KULLANILMAZ"},
        },
        "dependency_models": {
            "models": models,
            "model_B_evidence": "TC014: ACF1=0,307 / ACF2=0,174 (Bartlett "
                                "bandı ±0,120 dışı); Ljung-Box RED; n_eff "
                                "NW K5/K10/K20 = 155,3/145,0/151,8",
            "implication": "Model A'nın bağımsızlık/bağımlılık yapısı "
                           "episode serisinde geçerli DEĞİL — donmuş formül "
                           "yalnız doğrulama amaçlı korunur",
        },
        "power_sensitivity_CONDITIONAL": {
            "rows": p_grid,
            "reading": "her hücre 'EĞER model=... VE σ=... VE δ=... İDİYSE' "
                       "koşullu hesaptır; σ_yeni birim-koşullu (notional "
                       "tabanlı), MAD ortalamaya çıkarım ölçeği DEĞİL; "
                       "hiçbiri güç KARARI DEĞİLDİR",
        },
        "required_n_for_power_080_CONDITIONAL": {
            "rows": rn_grid,
            "sample_size_context": {
                "n_closed_trade_outcomes": N_PILOT,
                "n_filled_episodes_including_censored":
                    N_FILLED_EPISODES + 2,
                "n_episodes_total_count_only": N_EPISODES_TOTAL,
                "n_capacity_blocked_episodes": N_CAPACITY_BLOCKED,
                "holdout": "MÜHÜRLÜ — §0 değişmezi",
                "note": "21.031 episode SAYIMDIR (sonuç değişkeni YOK); "
                        "sonuç taşıyan birim yalnız 268 kapalı işlem-"
                        "episode (kapasite politikasıyla seçilmiş)"},
        },
        "unresolved_gates": {
            "operator_risk_declaration": "BOŞ (minimum yıllık net getiri / "
                                         "maks düşüş / öğrenme bütçesi) → "
                                         "MME UNRESOLVED",
            "mu_alt_definition": "operatör benchmark/marj kararı bekleniyor",
            "sigma_unit_reconciliation": "σ_eski (n=12) ile σ_yeni "
                                         "(notional-%) tabanları farklı "
                                         "olabilir — operatör kararı",
            "heavy_tail": "s↔MAD 16× fark; bootstrap s² CI geniş "
                          "(L40 [290; 12.736]) — tek nokta σ iddiası "
                          "üretilemez",
        },
    }
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    print(f"[ok] {out}")
    print("[§4] KESİN σ/δ/GÜÇ İDDİASI ÜRETİLMEDİ; MME UNRESOLVED; "
          "benimsenme YOK")
    n_rows = len(p_grid)
    print(f"[§4] duyarlılık ızgarası: {n_rows} koşullu güç hücresi "
          f"({len(models)} model × {len(sigmas)} σ × {len(deltas)} δ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
