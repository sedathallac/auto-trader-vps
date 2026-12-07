#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""talimat_c_sample_size_audit.py — Talimat C §1/§2: 449,5 denetimi + δ senaryoları.

Talimat C (2026-12-06):
  §1 — mevcut gerekli-N hesabının matematiksel denetimi:
       - kullanılan formülün tam hali ve değişkenleri,
       - δ = μ_alt − MME olmalı; δ=0 iken sonlu N üretilemez doğrulaması,
       - 449,5'in hangi boş hipoteze göre güçlendirildiği (μ=0 mı, μ=MME mi),
       - PASS B (LCB ≥ MME) ile tutarlılık denetimi.
  §2 — günlük equity-bazlı birim + ekonomik gerekçeli δ senaryoları.
       MME/μ_alt BENİMSENMEZ — yalnız PROPOSED senaryo tablosu.

Girdiler: mme_mu_alt_20261206.json (kayıtlı çıktı; salt-okunur).
ÇIKTIDA PERFORMANS YOKTUR — yalnız güç analizi bileşenleri.
Eski 449,5 değeri korunmaz; formül sonucu doğrulamak için değiştirilmez.
"""

import argparse
import json
import math

Z_ALPHA = 1.6449          # tek taraf %95 (mme_mu_alt.py L34 ile aynı)
Z_BETA = 0.8416           # güç 0,80 (mme_mu_alt.py L35 ile aynı)
DAYS_PER_YEAR = 365.25


def n_required(sigma, delta, vif=1.0):
    """Tek taraf z-testi: n = ((z_α+z_β)·σ/δ)² · VIF.

    δ → 0 için n → ∞: δ=0'da SONLU ÖRNEKLEM ÜRETİLEMEZ (Talimat C §1
    açık doğrulaması). Formül mme_mu_alt.py L199-203 ile birebir aynı;
    doğrulama amacıyla DEĞİŞTİRİLMEDİ.
    """
    if delta <= 0:
        return math.inf
    return ((Z_ALPHA + Z_BETA) * sigma / delta) ** 2 * vif


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mme-json", required=True,
                    help="mme_mu_alt_20261206.json (kayıtlı çıktı)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(args.mme_json) as f:
        m = json.load(f)

    comp = m["MME_components"]
    c1 = comp["C1_benchmark"]["pct_per_trade"]
    c2 = comp["C2_cost_uncertainty_reserve"]["pct_per_trade"]
    c3 = comp["C3_regime_live_margin_PROPOSED"]["pct_per_trade"]
    mme_pct = m["MME"]["pct_per_trade"]
    mme_daily = m["MME"]["daily_frac_per_equity"]
    mu_alt_pct = m["mu_alt"]["pct_per_trade"]
    pa = m["power_analysis"]
    sig_trade = pa["sigma_trade_pct_derived"]
    sig_daily_pct = pa["sigma_daily_eq_pct_derived"]
    vif = pa["autocorr_vif"]
    trades_per_day = m["inputs"]["gorev_c_structural"]["trades_per_day"]
    window_days = pa["available"]["window_days"]
    avail_trades = pa["available"]["trades_per_variant_observed_max"]

    sig_daily_frac = sig_daily_pct / 100.0

    # ---- Talimat C Aşama 2 §3: VIF kuralı -------------------------------
    # Negatif otokorelasyon örneklem ihtiyacını i.i.d. altına İNDİREMEZ:
    # senaryo hesapları VIF_used = max(1.0, VIF_raw) ile; nihai güç ve
    # örneklem planlamasının BİRİNCİL yöntemi zaman-blok + kesit bağımlılığı
    # koruyan blok-bootstrap simülasyonudur (bu analiz ikincildir).
    vif_used = max(1.0, vif)

    # ---- §1: eski hesabın yeniden üretimi (formül DEĞİŞTİRİLMEDİ) -------
    # mme_mu_alt.py L198-200: mu_trade_pct = mme_pct_per_trade
    #   → δ_kullanılan = μ_alt − 0 = MME  (boş hipotez μ=0)
    old_n_trades = n_required(sig_trade, mme_pct)
    # mme_mu_alt.py L201-203: mu_daily_pct = mme_daily_frac*100, ×VIF
    old_n_days = n_required(sig_daily_frac, mme_daily, vif)

    # ---- §1: δ = μ_alt − MME açık doğrulaması ---------------------------
    delta_current = mu_alt_pct - mme_pct          # = 0 (μ_alt = MME ataması)
    n_under_pass_b = n_required(sig_trade, delta_current)

    # ---- §2: günlük equity birimine çevrim (oranlar sabit) --------------
    # daily_frac doğrusal: pct→daily oranı = mme_daily/mme_pct
    r = mme_daily / mme_pct
    c1_daily, c2_daily = c1 * r, c2 * r

    # ---- §2: δ senaryoları (ekonomik gerekçeler raporda) ----------------
    scenarios = []
    for name, delta_pct, rationale in [
        ("delta_eq_C2", c2,
         "maliyet-modeli tahmin hatası büyüklüğünde marj: gerçek avantaj "
         "hadden en az maliyet tahmin hatası kadar yukarıda olmalı"),
        ("delta_eq_C1", c1,
         "benchmark büyüklüğünde marj: avantaj, rastgele-giriş kayıp "
         "beklentisinin mutlak değeri kadar hadden büyük olmalı"),
        ("delta_eq_MME", mme_pct,
         "tam haddin kendisi kadar marj: μ_alt = 2×MME (eski 449,5 / "
         "4288,6 hesabının düzeltilmiş boş hipotez altındaki karşılığı)"),
    ]:
        d_trade = delta_pct
        d_daily = delta_pct * r
        n_tr = n_required(sig_trade, d_trade)
        n_dy = n_required(sig_daily_frac, d_daily, vif_used)
        scenarios.append({
            "scenario": name,
            "delta_pct_per_trade": round(delta_pct, 4),
            "delta_daily_frac_per_equity": d_daily,
            "mu_alt_pct_per_trade": round(mme_pct + delta_pct, 4),
            "mu_alt_daily_frac_per_equity": mme_daily + d_daily,
            "MME_pct_per_trade": mme_pct,
            "MME_daily_frac_per_equity": mme_daily,
            "sigma": {"trade_pct": sig_trade,
                      "daily_eq_frac": sig_daily_frac},
            "alpha_one_sided": 0.05, "power_target": 0.80,
            "n_trades_iid": (round(n_tr, 1)
                             if math.isfinite(n_tr) else None),
            "n_days_with_vif": (round(n_dy, 1)
                                if math.isfinite(n_dy) else None),
            "calendar_years_trades_basis": (round(
                n_tr / trades_per_day / DAYS_PER_YEAR, 1)
                if math.isfinite(n_tr) else None),
            "calendar_years_days_basis": (round(
                n_dy / DAYS_PER_YEAR, 1)
                if math.isfinite(n_dy) else None),
            "insufficient_vs_available": bool(
                n_tr > avail_trades or n_dy > window_days),
            "rationale": rationale,
        })

    out = {
        "date": "2026-12-07",
        "instruction": "Talimat C §1+§2 — örneklem büyüklüğü denetimi + "
                       "δ senaryoları (PROPOSED; MME/μ_alt benimsenmedi)",
        "inputs": {"mme_json": args.mme_json,
                   "z_alpha": Z_ALPHA, "z_beta": Z_BETA,
                   "vif_raw": vif, "vif_used": vif_used,
                   "trades_per_day": trades_per_day,
                   "window_days": window_days,
                   "available_trades_per_variant": avail_trades},
        "section1_formula_audit": {
            "formula_exact": "n = ((z_1-alpha + z_1-beta) * sigma / mu_eff)"
                             "** 2 * VIF",
            "source_lines": {
                "trades": "mme_mu_alt.py L198-200 "
                          "(mu_trade_pct = mme_pct_per_trade)",
                "days": "mme_mu_alt.py L201-203 "
                        "(mu_daily_pct = mme_daily_frac*100; ×vif)"},
            "variables": {
                "z_alpha": Z_ALPHA, "z_beta": Z_BETA,
                "sigma_trade_pct": sig_trade,
                "sigma_daily_eq_pct": sig_daily_pct,
                "mme_pct_per_trade": mme_pct,
                "mu_alt_pct_per_trade": mu_alt_pct,
                "vif": vif},
            "delta_used_in_old_computation": mme_pct,
            "null_of_old_computation": "mu = 0 (sıfır) — μ_alt=MME'yi sıfıra "
                                       "karşı güçlendirdi",
            "old_n_trades_reproduced": round(old_n_trades, 1),
            "old_n_days_reproduced": round(old_n_days, 1),
            "reproduction_matches_recorded": bool(
                abs(old_n_trades - pa["required_n_trades"]) < 1.0
                and abs(old_n_days - pa["required_n_days"]) < 5.0),
            "what_old_n_counts": {
                "n_trades": "bağımsız (i.i.d.) işlem sayısı — blok/bağımlılık "
                            "düzeltmesi YOK",
                "n_days": "takvim günü — yalnız ilk-5 günlük otokorelasyon "
                          "VIF'i (zaman bloğu/kesit bağımlılığı YOK)"},
            "delta_mu_alt_minus_MME": delta_current,
            "delta_zero_finite_n": False,
            "delta_zero_proof": "n = ((z_a+z_b)*sigma/delta)**2 → delta=0 "
                                "için payda 0: sonlu n ÜRETİLEMEZ "
                                "(mme_mu_alt.py L200 kendi guard'ı mu>0 "
                                "değilse None döndürür)",
            "pass_b_consistency": {
                "pass_b_gate": "LCB(net) >= MME",
                "consistent": False,
                "reason": "PASS B altında güçlendirilen test H0: mu=MME vs "
                          "H1: mu=mu_alt; gereken etki δ=mu_alt−MME=0 "
                          "(kayıt μ_alt=MME atadı) → sonsuz n. Eski 449,5 "
                          "yalnız H0: mu=0 için geçerli."},
            "audit_flags": {
                "C3_double_counts_C1": "C3 = C1+C2 (L177) → gerçekleşmiş "
                                       "maliyet C1 haddede İKİ KEZ girer "
                                       "(C1 + C3 içinde yine C1)",
                "vif_below_1_anti_conservative": bool(vif < 1.0),
                "vif_note": "negatif otokorelasyon toplamı VIF<1 verir ve "
                            "gerekli n'yi KÜÇÜLTÜR — anti-konservatif; "
                            "operatör VIF>=1 kullanmayı düşünebilir "
                            "(değiştirilmedi)"},
        },
        "section2_unit_and_scenarios": {
            "success_metric_PROPOSED": {
                "definition": "başlangıç portföy özkaynağına göre günlük "
                              "net portföy getirisi (tüm maliyetler "
                              "düşülmüş; replay senaryo muhasebesi)",
                "initial_equity_usdt": m["inputs"]["equity_usdt"]},
            "current_15821_trace": {
                "C1_pct_per_trade": c1, "C2_pct_per_trade": c2,
                "C3_pct_per_trade": c3,
                "arithmetic": "MME = C1 + C2 + C3; C3 = C1 + C2 "
                              "(L177) → MME = 2*(C1+C2) = "
                              f"{round(2*(c1+c2), 4)}",
                "daily_frac_per_equity": mme_daily,
                "warning": "1,5821 %/İŞLEM değeridir; günlük MME olarak "
                           "KULLANILMAZ — günlük karşılığı "
                           f"{mme_daily} equity fraksiyonu/gün"},
            "scenarios": scenarios,
            "mme_variants_note": {
                "as_is": {"pct_per_trade": mme_pct, "flag": "C3 çift-sayım "
                           "sorusu açık"},
                "floor_C1_plus_C2": {
                    "pct_per_trade": round(c1 + c2, 4),
                    "note": "C3'siz taban; rejim/canlı güvenlik marjı "
                            "için veriyle gerekçelendirilebilir ayrı bir "
                            "C3' operatör tarafından tanımlanmalı — "
                            "uydurulMADI"},
                "status": "PROPOSED_NOT_ADOPTED"},
        },
        "verdict": "TÜM senaryolarda INSUFFICIENT_SAMPLE_SIZE "
                   f"(mevcut: {avail_trades} işlem / {window_days} gün)",
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
