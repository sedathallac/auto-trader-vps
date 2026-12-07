#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mme_c2_sensitivity_20261207.py — Aşama 2.1 §5: MME güvenlik marjı
duyarlılık ızgarası (0 / 0,5 / 1,0 × C2) + benchmark hurdle karşılaştırması.

KURALLAR (ön-tanımlı):
  - MME = Benchmark Hurdle + C2 + Safety Margin; C1 haddede İKİ KEZ
    GİRMEZ; C3=C1+C2 keyfi payı KULLANILMAZ.
  - C2'nin işlem-başı değeri günlük MME'ye DOĞRUDAN EKLENMEZ: dönüşüm
    trades_per_day × (notional/equity) ölçek faktörüyle yapılır
    (mme_mu_alt.py L156-158 ile aynı normalizasyon).
  - Benchmark seçim kuralı (değerler HESAPLANMADAN sabitlendi):
    hurdle = max(nakit, BTC buy-and-hold) — dev dönemi, yıllık net
    getiri ölçüsünde, aynı başlangıç equity (E0 = 3490 USDT).
  - Güvenlik marjı TEK sayısal değer BENİMSENMEZ (kullanıcı risk
    tercihi yok); benimsendikten sonra yalnızca ARTIRILABİLİR
    (azaltma = bağımsız kanıt + yeni protokol sürümü).
  - C2'nin gerçek maliyet-model belirsizliğini temsil ettiği KANITLANAMAZ
    → PROPOSED/INSUFFICIENT etiketi korunur.

BU ÇALIŞMA SAYISAL DUYARLILIK TABLOSUDUR — strateji performans keşfi
değildir; yalnız dev dönemi pasif benchmark verisi okunur.
"""
import argparse
import datetime
import json
import math
import os

DAY_MS = 86_400_000
DEV_END_MS = int(datetime.datetime(
    2024, 12, 31, 23, 59, 59, 999000,
    tzinfo=datetime.timezone.utc).timestamp() * 1000)

# kaynaklı sabitler (mme_mu_alt_20261206.json — kayıtlı çıktı)
C2_PCT = 0.4887                 # %/işlem
TRADES_PER_DAY = 0.072072       # Görev C yapısal
NOTIONAL_USDT = 29.9456         # Görev C yapısal
EQUITY_USDT = 3490.0
DAYS_PER_YEAR = 365.25
BTC_FEE_PCT = 2 * 0.05          # giriş+çıkış taker (varsayım; belgeli)

SM_GRID = [("SM_0x_C2", 0.0), ("SM_0.5x_C2", 0.5), ("SM_1.0x_C2", 1.0)]


def btc_buyhold_annual(btc_path):
    """BTC buy-and-hold — YALNIZ dev dönemi, gerçek klines kapanışı."""
    with open(btc_path) as f:
        raw = json.load(f)
    items = sorted((int(k), v[0]) for k, v in raw.items()
                   if int(k) <= DEV_END_MS)      # v[0] = kapanış
    t0, p0 = items[0]
    t1, p1 = items[-1]
    days = (t1 - t0) / DAY_MS
    gross = p1 / p0 - 1.0
    net = gross - BTC_FEE_PCT / 100.0
    ann = (1.0 + net) ** (DAYS_PER_YEAR / days) - 1.0
    return {"start_utc": datetime.datetime.fromtimestamp(
                t0 / 1000, datetime.timezone.utc).isoformat(),
            "end_utc": datetime.datetime.fromtimestamp(
                t1 / 1000, datetime.timezone.utc).isoformat(),
            "days": round(days, 1), "p0": p0, "p1": p1,
            "gross_return_pct": round(gross * 100, 2),
            "cost_assumption_pct": BTC_FEE_PCT,
            "net_return_pct": round(net * 100, 2),
            "annualized_net_pct": round(ann * 100, 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--btc-json", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    btc = btc_buyhold_annual(args.btc_json)
    cash = {"annualized_net_pct": 0.0,
            "cost_assumption_pct": 0.0,
            "capital_at_risk": "yok"}
    # ÖN-TANIMLI seçim kuralı: hurdle = max(nakit, BTC B&H)
    hurdle_ann_pct = max(cash["annualized_net_pct"],
                         btc["annualized_net_pct"])
    hurdle_source = ("btc_buyhold" if btc["annualized_net_pct"] > 0
                     else "cash")

    # birim dönüşümleri (doğrudan ekleme YOK)
    trades_per_year = TRADES_PER_DAY * DAYS_PER_YEAR       # 26,33
    hurdle_pct_per_trade = hurdle_ann_pct / trades_per_year
    scale = TRADES_PER_DAY * (NOTIONAL_USDT / EQUITY_USDT) / 100.0

    scenarios = []
    for name, mult in SM_GRID:
        sm_pct = mult * C2_PCT
        mme_pct = hurdle_pct_per_trade + C2_PCT + sm_pct
        scenarios.append({
            "scenario": name,
            "safety_margin_pct_per_trade": round(sm_pct, 4),
            "benchmark_hurdle_pct_per_trade": round(
                hurdle_pct_per_trade, 4),
            "C2_pct_per_trade": C2_PCT,
            "MME_pct_per_trade": round(mme_pct, 4),
            "MME_daily_frac_per_equity": mme_pct * scale,
            "MME_annualized_net_pct_equity": round(
                mme_pct * scale * 100 * DAYS_PER_YEAR, 4),
            "conversion": "MME_günlük = MME_işlem × trades_per_day × "
                          "(notional/equity) / 100 — C2 işlem-değeri "
                          "günlük MME'ye DOĞRUDAN EKLENMEZ",
        })

    out = {
        "date": "2026-12-07",
        "status": "PROPOSED_NOT_ADOPTED — güvenlik marjı tek değer "
                  "benimsenmedi (kullanıcı risk tercihi bekleniyor)",
        "c2_provenance": {
            "pct_per_trade": C2_PCT,
            "calculation": "slip üst ek 2×(0,18/2 − 0,03) = 0,12 + "
                           "funding (0,5187 − 0,15) = 0,3687 "
                           "(mme_mu_alt.py L162-171)",
            "sources": {
                "slip_bounds": "spread_base 0,06 / spread_wide 0,18 % "
                               "(senaryo sabitleri — ÖLÇÜM DEĞİL)",
                "funding_p90": "0,034582 %/8h — delist funding arşivi "
                               "653.184 gözlem (ÖLÇÜM)",
                "funding_floor": "0,005 %/bar (senaryo sabiti)",
                "hold_bars": 30, "n_trades_cost_sample": 12},
            "unit": "%/işlem (notional yüzdesi)",
            "per_trade_cost_model_error_margin": "üst hata tahmini: "
                "slippage senaryo sınırları + funding P90 — GERÇEK "
                "belirsizlik dağılımı DEĞİL",
            "represents_real_uncertainty": "INSUFFICIENT — C2 üst-tahmin "
                "kurulumudur; gerçek maliyet-model hatasının dağılımı "
                "ölçülmedi (canlı-replay fark verisi YOK)",
        },
        "benchmark_hurdle": {
            "selection_rule_PREDECLARED": "hurdle = max(nakit, BTC "
                                          "buy-and-hold) dev dönemi "
                                          "yıllık net getiri",
            "candidates": {"cash": cash, "btc_buyhold": btc},
            "selected": hurdle_source,
            "hurdle_annualized_net_pct": hurdle_ann_pct,
            "same_initial_equity_usdt": EQUITY_USDT,
            "capital_usage_note": "BTC B&H sermayeyi %100 sürekli riskte "
                                  "tutar; strateji yalnız sinyal anında "
                                  "notional (≈29,95 USDT = equity'nin "
                                  "%0,86'sı) kullanır — getiri ölçüsü "
                                  "eşitlense de sermaye kullanımı "
                                  "FARKLIDIR; karşılaştırma bu sınırla "
                                  "bildirilir",
            "dev_period_only": True,
        },
        "signal_frequency_assumption": {
            "trades_per_day": TRADES_PER_DAY,
            "trades_per_year": round(trades_per_year, 2),
            "notional_usdt": NOTIONAL_USDT, "equity_usdt": EQUITY_USDT,
            "source": "Görev C V0 yapısal alanlar (getiri OKUNMADI)",
        },
        "scenarios": scenarios,
        "monotonicity_rule": "benimseme sonrası güvenlik marjı yalnız "
                             "ARTIRILABİLİR (shadow live/replay "
                             "farklarıyla); azaltma = bağımsız kanıt + "
                             "yeni protokol sürümü",
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
