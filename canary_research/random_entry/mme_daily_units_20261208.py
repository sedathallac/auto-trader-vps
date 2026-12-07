#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Talimat E §3 — MME'nin GÜNLÜK NET PORTFÖY GETİRİSİ biriminde yeniden
kurulması.

Bağlayıcı kurallar (talimat §3 + §0):
  - MME = Benchmark Hurdle + C2 + SM;  SM = 0,5 × C2 (K3 başlangıç kuralı;
    revizyon yalnızca YUKARI).
  - UNRESOLVED girdilerde SAYI ÜRETİLMEZ (§0/14) — bu script MME'nin
    sayısal DEĞERİNİ üretmez; yalnızca (a) çözülmüş bileşenlerin birim
    dönüşümünü, (b) KOŞULLU duyarlılık ızgarasını (IF τ = x ANDIĞINDA)
    raporlar. Koşullu hücreler benimsenmiş MME DEĞİLDİR.
  - Resmi PASS / GO ÜRETİLMEZ.

Birim dönüşüm zinciri:
  İşlem-uzayı (donmuş):      MME_pt = H_pt + C2_pt + SM_pt   [%/işlem]
  Günlük portföy uzayı:      MME_gun = H_gun + (C2_pt + SM_pt)·τ·f
    H_gun = risk-eşleştirilmiş benchmark yıllık equity getirisi / 365,25
            [%/gün, equity]  — A1 donmuş JSON'dan ÇÖZÜLMÜŞ (PROPOSED)
    τ     = net giriş hızı [işlem/gün]  — UNRESOLVED (§2.1 aggregate
            bekleniyor; üst sınır: flip hızı 20,162/gün; Görev C
            gerçekleşen: 0,0721/gün, 12 dolgu — küçük örnek)
    f     = işlem başına equity kesri   — Görev C yapısal 0,8586 %
            (12 dolgu; PROPOSED)
  Yıllık equity uzayı:       MME_yil = MME_gun × 365,25

Deterministik (raslantı YOK). Kapı ihlali → SystemExit (fail-closed).
"""
import json
import math
import os

OUT_JSON = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/mme_daily_units_20261208.json")
BENCH_JSON = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "benchmark_hurdle_risk_matched_20261207.json")
MU_ALT_JSON = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/mme_mu_alt_20261206.json")

# donmuş sabitler (kaynak JSON'larla birebir — değiştirilmez)
H_PT_BTC = 0.7029               # %/işlem — risk-eşleştirilmiş BTC karşılığı
H_ANNUAL_EQ_BTC = 0.158761      # %/yıl — risk-eşleştirilmiş equity getirisi
C2_PT = 0.4887                  # %/işlem — maliyet-model belirsizlik yedeki
SM_MULT = 0.5                   # K3: SM = 0,5 × C2 (yalnız yukarı revizyon)
DAYS_PER_YEAR = 365.25
TAU_GOREV_C = 0.072072          # işlem/gün — Görev C gerçekleşen (12 dolgu)
TAU_FLIP_UPPER = 31857 / 1580   # flip/gün — K2 count-only ÜST SINIR
F_GOREV_C = 29.9456 / 3490.0    # equity kesri — Görev C yapısal
N_FLIPS = 31857
K_DAYS = 1580
EQUITY_USDT = 3490.0


# ---- saf dönüşüm fonksiyonları (birim testli) -------------------------------
def hurdle_day_from_annual(annual_pct):
    """Yıllık % → günlük % (basit ölçek; bileşik DEĞİL — eşik ölçüsü
    birim uyumu için, getiri tahmini değil)."""
    return annual_pct / DAYS_PER_YEAR


def mme_per_trade(h_pt, c2_pt, sm_mult=SM_MULT):
    """İşlem-uzayı MME bileşimi: Hurdle + C2 + SM."""
    return h_pt + c2_pt + sm_mult * c2_pt


def mme_day(h_day, c2_pt, tau, f, sm_mult=SM_MULT):
    """Günlük net portföy getirisi biriminde MME.

    MME_gun = H_gun + (C2 + SM)·τ·f  — maliyet terimleri her NET giriş
    işlem-kesri üzerinden günlük portföy getirisine taşınır.
    """
    if tau is None or f is None:
        return None                       # UNRESOLVED → sayı ÜRETME
    return h_day + (1.0 + sm_mult) * c2_pt * tau * f


def sensitivity_grid(h_day, c2_pt, taus, fs, sm_mult=SM_MULT):
    """KOŞULLU duyarlılık ızgarası — 'EĞER τ=x VE f=y İDİYSE' hücreleri.
    Benimsenmiş MME DEĞİL; τ çözülmeden hiçbir hücre eşik OLAMAZ."""
    rows = []
    for tau in taus:
        for f in fs:
            v = mme_day(h_day, c2_pt, tau, f, sm_mult)
            day_pub = round(v, 6) if v is not None else None
            rows.append({
                "tau_per_day": tau, "f_equity_fraction": round(f, 6),
                "mme_day_pct_IF": day_pub,
                # yıl değeri YAYINLANAN gün değerinden türetilir (okuyucu
                # hücreyi yeniden hesaplayabilmeli — dahili tutarlılık)
                "mme_year_pct_IF": (round(day_pub * DAYS_PER_YEAR, 4)
                                    if day_pub is not None else None)})
    return rows


# ---- donmuş girdi okuma + kapılar -------------------------------------------
def load_frozen_inputs():
    with open(BENCH_JSON) as fh:
        bench = json.load(fh)
    with open(MU_ALT_JSON) as fh:
        mu_alt = json.load(fh)
    btc = bench["benchmarks"]["btc"]
    # kapılar — donmuş değerler birebir (değişmişse ABORT)
    if abs(btc["risk_matched"]["per_trade_equivalent_pct"]
           - H_PT_BTC) > 1e-9:
        raise SystemExit("ABORT: H_pt kapısı FAIL (benchmark JSON)")
    if abs(btc["risk_matched"]["benchmark_equity_return_pct_per_year"]
           - H_ANNUAL_EQ_BTC) > 1e-6:
        raise SystemExit("ABORT: H_annual kapısı FAIL (benchmark JSON)")
    if abs(mu_alt["MME_components"]["C2_cost_uncertainty_reserve"]
           ["pct_per_trade"] - C2_PT) > 1e-9:
        raise SystemExit("ABORT: C2 kapısı FAIL (mme_mu_alt JSON)")
    if mu_alt["inputs"]["gorev_c_structural"]["trades_per_day"] != TAU_GOREV_C:
        raise SystemExit("ABORT: τ(Görev C) kapısı FAIL (mme_mu_alt JSON)")
    if abs(mu_alt["inputs"]["gorev_c_structural"]["avg_notional_usdt"]
           / EQUITY_USDT - F_GOREV_C) > 1e-12:
        raise SystemExit("ABORT: f kapısı FAIL (mme_mu_alt JSON)")
    return bench, mu_alt


def main():
    bench, mu_alt = load_frozen_inputs()

    h_day = hurdle_day_from_annual(H_ANNUAL_EQ_BTC)
    mme_pt_symbolic = mme_per_trade(H_PT_BTC, C2_PT)   # 1,4360 %/işlem

    unresolved = {
        "tau_net_entries_per_day": {
            "status": "UNRESOLVED",
            "why": "net giriş hızı §2.1 tam-zincir aggregate'ine bağlı "
                   "(koşum sürüyor); flip üst sınırı 20,162/gün giriş "
                   "DEĞİL; Görev C 0,0721/gün yalnız 12 dolguluk örnek",
            "bounds_for_context_only": {
                "flip_rate_upper": round(TAU_FLIP_UPPER, 3),
                "gorev_c_realized_small_sample": TAU_GOREV_C}},
        "c2_represents_real_uncertainty": {
            "status": "INSUFFICIENT",
            "why": "slippage senaryo sınırları + funding P90 üst-tahmin "
                   "kurulumu; gerçek maliyet-model hatası dağılımı "
                   "ölçülmedi (canlı-replay fark verisi YOK)"},
        "operator_risk_declaration": {
            "status": "EMPTY (K3 alanları)",
            "fields": ["minimum yıllık net getiri",
                       "maksimum kabul edilebilir düşüş",
                       "öğrenme bütçesi"],
            "why": "MME benimseme kapısı bu alanlar dolmadan BLOKE"},
        "benchmark_hurdle_adoption": {
            "status": "PROPOSED",
            "why": "risk-eşleştirilmiş A1 ölçüsü benimsenmedi; rejim "
                   "bağımlılığı sürüyor (2022 gibi yıllarda hurdle "
                   "negatif → nakit seçim kuralı)"},
    }

    grid = sensitivity_grid(
        h_day, C2_PT,
        taus=[TAU_GOREV_C, 0.5, 1.0, 5.0, round(TAU_FLIP_UPPER, 3)],
        fs=[F_GOREV_C, 0.02, 0.05])

    doc = {
        "authority": "Talimat E §3 — MME günlük net portföy getirisi "
                     "biriminde yeniden kurulum; SAYI ÜRETİLMEZ, resmi "
                     "PASS/GO ÜRETİLMEZ",
        "date": "2026-12-08",
        "labels": {
            "unit_conversion": "VERIFIED (donmuş girdilerden deterministik)",
            "mme_value": "UNRESOLVED — sayı ÜRETİLMEDİ (§0/14)",
            "sensitivity_grid": "KOŞULLU (IF τ=x) — benimsenmedi, eşik "
                                "DEĞİL",
            "official_pass_go": "ÜRETİLMEDİ (talimat §3 yasağı)",
        },
        "formula": {
            "per_trade_space": "MME_pt = H_pt + C2_pt + SM_pt; "
                               "SM_pt = 0,5×C2_pt",
            "daily_space": "MME_gun = H_gun + (C2_pt + SM_pt)·τ·f",
            "annual_space": "MME_yil = MME_gun × 365,25",
            "h_day_definition": "H_gun = risk-eşleştirilmiş benchmark "
                                "yıllık equity getirisi / 365,25",
            "note_on_consistency": "H_pt (0,7029) Görev C'nin Little-yasası "
                                   "parametreleriyle (λ=0,3604) türetilmiş "
                                   "işlem-uzayı karşılıktır; τ çözüldüğünde "
                                   "hurdle'ın işlem-uzayı karşılığı AYNI "
                                   "τ ile YENİDEN türetilmelidir (çift "
                                   "sayım önlemi) — bu belge günlük-uzay "
                                   "H_gun'unu doğrudan kullanır",
        },
        "resolved_components": {
            "H_day_pct_equity": round(h_day, 8),
            "H_annual_pct_equity_PROPOSED": H_ANNUAL_EQ_BTC,
            "H_pt_pct_per_trade_PROPOSED": H_PT_BTC,
            "C2_pt_pct_per_trade": C2_PT,
            "SM_pt_pct_per_trade": round(SM_MULT * C2_PT, 4),
            "MME_pt_symbolic_pct_per_trade_PROPOSED": round(
                mme_pt_symbolic, 4),
            "f_gorev_c_equity_fraction": round(F_GOREV_C, 6),
            "source_hashes_note": "girdi JSON'ları load kapılarıyla "
                                  "doğrulandı (değer birebir)",
        },
        "unresolved_inputs": unresolved,
        "sensitivity_grid_CONDITIONAL": {
            "rows": grid,
            "reading": "her hücre 'EĞER τ ve f bu değerlerde olsaydı' "
                       "koşullu hesaptır; τ UNRESOLVED olduğu için "
                       "hiçbiri eşik olarak KULLANILAMAZ",
        },
        "decision_rule_link": "decision_rule_mme_unresolved_20261207.md "
                              "§2 (PASS/FAIL/INSUFFICIENT/INVALID) — "
                              "değiştirilmedi; MME beyanı koşumdan ÖNCE "
                              "operatör yazılı kararıyla",
    }
    with open(OUT_JSON, "w") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    print(f"[ok] {OUT_JSON}")
    print(f"[mme] MME SAYISI ÜRETİLMEDİ (UNRESOLVED korunur)")
    print(f"[mme] çözülmüş: H_gun={h_day:.8f} %/gün | MME_pt (sembolik, "
          f"PROPOSED) = {mme_pt_symbolic:.4f} %/işlem")


if __name__ == "__main__":
    main()
