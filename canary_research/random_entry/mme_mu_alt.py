#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mme_mu_alt.py — §8: üç bileşenli MME + μ_alt + gerekli etkin N.

Talimat 2026-12-06 §8:
  - MME = (1) benchmark başlangıç equity başına günlük net getirisi
          (2) model maliyetinin gerçek maliyetten sapması için
              konservatif belirsizlik rezervi (makul ÜST hata tahmininden
              türetilir; +%50 senaryosu ALTERNATİF olarak sunulur —
              operatör onayı olmadan NİHAİ DEĞİL)
          (3) rejim ve canlı performans bozulması güvenlik marjı
  - 0,323 %/işlem DOĞRUDAN MME KABUL EDİLMEZ (yalnız C1 girdisi).
  - μ_alt ekonomik anlamına göre: MME'ye EŞİT (piyasalanabilir en küçük
    avantaj); N'yi azaltmak için KÜÇÜLTÜLMEZ.
  - Normalizasyon: risk birimi (işlem başına notional yüzdesi) VE
    başlangıç equity başına günlük net getiri.
  - Gerekli N karşılanmıyorsa INSUFFICIENT_SAMPLE_SIZE raporlanır.

Girdiler: pilot_variance çıktısı (σ), Görev C V0 artefaktı (YALNIZ yapısal
alanlar: FILLED girişim sayısı/notional/hold_bars + maliyet sütunları —
getiri/PnL sütunları OKUNMAZ), delist funding verisi (maliyet girdisi
istatistiği). Getiri düzeyi HİÇBİR yerde üretilmez/okunmaz.

ÇIKTIDA PERFORMANS YOKTUR — yalnız maliyet/varyans/güç bileşenleri.
"""

import argparse
import json
import math
import os
import sqlite3
import statistics

Z_ALPHA = 1.6449          # tek taraf %95
Z_BETA = 0.8416           # güç 0,80
E0_USDT = 3490.0          # üretim başlangıç equity (Görev C kaydı)
BAR_MS = 4 * 3600 * 1000
BARS_PER_DAY = 6
# Görev C V0-V3 doğrulama penceresinde varyant başına gözlenen en fazla
# işlem sayısı (yapısal) — gerekli-N karşılaştırması bu kayıtlı sınıra
# karşı yapılır (sihirli sayı DEĞİL)
AVAILABLE_TRADES_PER_VARIANT = 16

# maliyet modeli sabitleri (brain_replay senaryosu — DEĞİŞMEDİ)
SLIP_SIDE_PCT = 0.03
TAKER_FEE_PCT = 0.05
FUNDING_FLOOR_PER_BAR = 0.005
SPREAD_BASE_PCT = 0.06
SPREAD_WIDE_PCT = 0.18


def gorev_c_structural(results_db):
    """Görev C V0 run'ından YAPISAL alanlar (getiri/PnL OKUNMAZ).

    - FILLED girişim sayısı + notional (boyut eşleştirme girdisi)
    - hold_bars dağılımı (süre — yapısal)
    - işlem başına senaryo maliyeti (%) = (slip+comm+funding)/notional
      (maliyet muhasebesi — getiri DEĞİL)
    """
    db = sqlite3.connect(f"file:{results_db}?mode=ro", uri=True)
    try:
        row = db.execute(
            "SELECT run_id FROM replay_runs ORDER BY run_id DESC"
        ).fetchone()
        if row is None:
            raise SystemExit(f"run yok: {results_db}")
        run_id = row[0]
        att = db.execute(
            "SELECT COUNT(*), AVG(notional) FROM replay_entry_attempts"
            " WHERE run_id=? AND result='FILLED'", (run_id,)).fetchone()
        n_filled = int(att[0])
        avg_notional = (float(att[1]) if att[1] is not None else None)
        tr = db.execute(
            "SELECT hold_bars, slippage_cost, commission_cost,"
            " funding_cost, notional FROM replay_trades WHERE run_id=?",
            (run_id,)).fetchall()
        window = db.execute(
            "SELECT MIN(bar_ts), MAX(bar_ts) FROM replay_entry_attempts"
            " WHERE run_id=?", (run_id,)).fetchone()
    finally:
        db.close()
    if window[0] is None or window[1] is None or n_filled == 0:
        raise SystemExit(
            f"girişim/FILLED yok (run {run_id}) — μ_alt türetilemez, "
            "UYDURMA YOK")
    holds = [int(r[0]) for r in tr if r[0] is not None]
    costs = [100.0 * (r[1] + r[2] + r[3]) / r[4] for r in tr
             if r[4] and r[1] is not None]
    span_days = (window[1] - window[0]) / (BAR_MS * BARS_PER_DAY)
    return {
        "run_id": run_id, "n_filled": n_filled,
        "avg_notional_usdt": round(avg_notional, 4),
        "median_hold_bars": statistics.median(holds) if holds else None,
        "median_cost_pct_per_trade": round(statistics.median(costs), 4)
        if costs else None,
        "window_days": round(span_days, 2),
        "trades_per_day": round(n_filled / span_days, 6) if span_days
        else None,
        "note": "yalnız yapısal+maliyet alanları; getiri/PnL OKUNMADI",
    }


def funding_stats(funding_dirs):
    """Delist funding verisinden |rate| dağılımı (8h öde; maliyet GİRDİSİ)."""
    rates = []
    for d in funding_dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".json") or fn.startswith("_"):
                continue
            with open(os.path.join(d, fn)) as f:
                rates.extend(abs(v) for v in json.load(f).values())
    if not rates:
        return None

    def q(p):
        s = sorted(rates)
        pos = p * (len(s) - 1)
        lo = int(pos)
        hi = min(lo + 1, len(s) - 1)
        return round((s[lo] * (1 - (pos - lo)) + s[hi] * (pos - lo))
                     * 100.0, 6)   # yüzdeye çevrilmiş

    return {"n_obs": len(rates), "p50_pct_per_8h": q(0.5),
            "p75_pct_per_8h": q(0.75), "p90_pct_per_8h": q(0.9),
            "p95_pct_per_8h": q(0.95)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pilot", required=True,
                    help="pilot_variance çıktısı (σ kaynakları)")
    ap.add_argument("--results-db", required=True,
                    help="Görev C trial_V0 replay_results.db")
    ap.add_argument("--funding-dir", action="append", default=[])
    ap.add_argument("--out", required=True)
    ap.add_argument("--equity-usdt", type=float, default=E0_USDT)
    args = ap.parse_args()

    with open(args.pilot) as f:
        pilot = json.load(f)
    gc = gorev_c_structural(args.results_db)
    fs = funding_stats(args.funding_dir)

    sigma_4h_pct = pilot["pooled"]["sigma_4h_pct"]["median"]
    sigma_daily_pct = pilot["pooled"]["sigma_daily_pct"]["median"]
    hold_bars = gc["median_hold_bars"] or 57
    trades_per_day = gc["trades_per_day"]
    notional = gc["avg_notional_usdt"] or 99.0
    cost_base_pct = gc["median_cost_pct_per_trade"] or 0.323

    # ---- C1: benchmark günlük net getiri (mekanik: rastgele giriş
    #      bekleyişi = −maliyet; Görev 11.1 yön-çifti aynası) ----------
    c1_pct_per_trade = cost_base_pct
    c1_daily_frac = (c1_pct_per_trade / 100.0) * trades_per_day \
        * (notional / args.equity_usdt)

    # ---- C2: maliyet belirsizlik rezervi (makul ÜST hata tahmini) ----
    # slippage: taban 0,03/yön = base spread yarısı; üst = wide spread
    # (0,18) yarısı → +0,06/yön → +0,12/işlem
    slip_upper_add_pct = 2 * (SPREAD_WIDE_PCT / 2.0 - SLIP_SIDE_PCT)
    # funding: taban 0,005/bar; üst = |rate| P90 (8h) → 0,5·P90/bar
    if fs:
        funding_upper_per_bar = fs["p90_pct_per_8h"] / 2.0
    else:
        funding_upper_per_bar = 0.015
    funding_base_pct = FUNDING_FLOOR_PER_BAR * hold_bars
    funding_upper_pct = funding_upper_per_bar * hold_bars
    c2_pct_per_trade = slip_upper_add_pct + (funding_upper_pct
                                             - funding_base_pct)
    c2_daily_frac = (c2_pct_per_trade / 100.0) * trades_per_day \
        * (notional / args.equity_usdt)
    alt50_pct_per_trade = 0.5 * cost_base_pct   # ALTERNATİF senaryo

    # ---- C3: rejim/canlı bozulma güvenlik marjı (ÖNERİ) --------------
    c3_pct_per_trade = c1_pct_per_trade + c2_pct_per_trade
    c3_daily_frac = c1_daily_frac + c2_daily_frac

    mme_pct_per_trade = c1_pct_per_trade + c2_pct_per_trade \
        + c3_pct_per_trade
    mme_daily_frac = c1_daily_frac + c2_daily_frac + c3_daily_frac

    # ---- σ türetimi (pilot; n=12 KABUL EDİLMEDİ) ----------------------
    sigma_trade_pct = sigma_4h_pct * math.sqrt(hold_bars)
    # strateji equity günlük σ: beklenen eşzamanlı pozisyon sayısıyla
    avg_concurrent = trades_per_day * (hold_bars / BARS_PER_DAY)
    exposure_frac = math.sqrt(max(avg_concurrent, 1e-9)) \
        * (notional / args.equity_usdt)
    sigma_daily_eq_pct = exposure_frac * sigma_daily_pct

    # otokorelasyon VIF (günlük getiri otokorelasyonları, pilot)
    ac = pilot["pooled"].get("autocorr_daily", {})
    rho = [v for v in ac.values() if v is not None]
    vif = 1.0 + 2.0 * sum(rho[:5]) if rho else 1.0

    # ---- güç analizi ---------------------------------------------------
    mu_trade_pct = mme_pct_per_trade
    n_req_trade = ((Z_ALPHA + Z_BETA) * sigma_trade_pct
                   / mu_trade_pct) ** 2 if mu_trade_pct > 0 else None
    mu_daily_pct = mme_daily_frac * 100.0
    n_req_day = ((Z_ALPHA + Z_BETA) * sigma_daily_eq_pct
                 / mu_daily_pct) ** 2 * vif if mu_daily_pct > 0 else None

    # Görev C kaydı: doğrulama penceresinde varyant başına 10-16 işlem
    # (V0-V3; yapısal sayım) — gerekli N bunu AŞARSA örneklem yetersiz
    available = {
        "trades_per_variant_observed_max":
            AVAILABLE_TRADES_PER_VARIANT,
        "trades_per_variant_source":
            "Görev C V0-V3 gerçek-veri koşusu (yapısal sayım; "
            "2026-12-05 raporu)",
        "window_days": gc["window_days"],
    }
    insufficient = bool(
        (n_req_trade and n_req_trade > AVAILABLE_TRADES_PER_VARIANT)
        or (n_req_day and n_req_day > gc["window_days"]))

    out = {
        "date": "2026-12-06",
        "instruction": "Talimat B §8 — üç bileşenli MME + μ_alt + gerekli N",
        "status": "PROPOSED_NOT_ADOPTED — operatör benimsemesi gerekir",
        "inputs": {
            "gorev_c_structural": gc,
            "funding_stats": fs,
            "pilot_sigma_4h_pct_median": sigma_4h_pct,
            "pilot_sigma_daily_pct_median": sigma_daily_pct,
            "equity_usdt": args.equity_usdt,
            "cost_constants": {"slip_side_pct": SLIP_SIDE_PCT,
                               "taker_fee_pct": TAKER_FEE_PCT,
                               "funding_floor_per_bar":
                                   FUNDING_FLOOR_PER_BAR,
                               "spread_base_pct": SPREAD_BASE_PCT,
                               "spread_wide_pct": SPREAD_WIDE_PCT},
        },
        "MME_components": {
            "C1_benchmark": {
                "pct_per_trade": round(c1_pct_per_trade, 4),
                "daily_frac_per_equity": c1_daily_frac,
                "basis": "mekanik: rastgele-giriş bekleyişi = −maliyet "
                         "(Görev 11.1 aynası) + Görev C ölçülmüş senaryo "
                         "maliyet medyanı"},
            "C2_cost_uncertainty_reserve": {
                "pct_per_trade": round(c2_pct_per_trade, 4),
                "daily_frac_per_equity": c2_daily_frac,
                "derivation": {
                    "slippage_upper_add_pct_per_trade":
                        round(slip_upper_add_pct, 4),
                    "funding_base_pct_per_trade":
                        round(funding_base_pct, 4),
                    "funding_upper_pct_per_trade":
                        round(funding_upper_pct, 4),
                    "funding_upper_per_bar_pct":
                        funding_upper_per_bar},
                "ALTERNATIVE_50pct_scenario": {
                    "pct_per_trade": round(alt50_pct_per_trade, 4),
                    "note": "operatör onayı olmadan NİHAİ DEĞİL"}},
            "C3_regime_live_margin_PROPOSED": {
                "pct_per_trade": round(c3_pct_per_trade, 4),
                "daily_frac_per_equity": c3_daily_frac,
                "basis": "C1+C2'nin %100'ü (rejim + canlı bozulma "
                         "güvenlik marjı) — ÖNERİ, operatör onayı gerekir"},
        },
        "MME": {
            "pct_per_trade": round(mme_pct_per_trade, 4),
            "daily_frac_per_equity": round(mme_daily_frac, 10),
            "per_risk_unit_note": "risk birimi = işlem başına notional "
                                  "yüzdesi; equity normalizasyonu E0="
                                  f"{args.equity_usdt} USDT"},
        "mu_alt": {
            "pct_per_trade": round(mme_pct_per_trade, 4),
            "daily_frac_per_equity": round(mme_daily_frac, 10),
            "basis": "MME'ye eşit (ekonomik anlam: piyasalanabilir en "
                     "küçük avantaj); N'yi azaltmak için "
                     "KÜÇÜLTÜLMEDİ"},
        "power_analysis": {
            "z_alpha": Z_ALPHA, "z_beta": Z_BETA,
            "sigma_trade_pct_derived": round(sigma_trade_pct, 4),
            "sigma_daily_eq_pct_derived": round(sigma_daily_eq_pct, 6),
            "autocorr_vif": round(vif, 4),
            "required_n_trades": (round(n_req_trade, 1)
                                  if n_req_trade else None),
            "required_n_days": (round(n_req_day, 1)
                                if n_req_day else None),
            "available": available,
            "verdict": ("INSUFFICIENT_SAMPLE_SIZE"
                        if insufficient else "ADEQUATE"),
        },
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
