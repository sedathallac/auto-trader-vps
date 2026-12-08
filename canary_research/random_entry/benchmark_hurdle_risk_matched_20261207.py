#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""benchmark_hurdle_risk_matched_20261207.py — TALİMAT D / §2 A1:
BTC ve ETH benchmark'larının RİSK-EŞLEŞTİRİLMİŞ hesabı.

KURALLAR (talimat D §2 A1; değerler HESAPLANMADAN sabitlendi):
  - Benchmark getirisi İŞLEM SAYISINA BÖLÜNMEZ (eski 1,951 %/işlem =
    yıllık getiri ÷ işlem sayısı yöntemi İPTAL — %100 sürekli maruziyet
    varsayıyordu).
  - Düzeltme: tutma süresi ve piyasa maruziyet ORANIYLA karşılaştırma.
    Strateji ortalama sermaye maruziyeti (Little yasası):
        λ = trades_per_day × hold_days        (ortalama eşzamanlı pozisyon)
        ε = λ × (notional / equity)           (equity fraksiyonu)
    Risk-eşleştirilmiş benchmark (equity ölçüsünde yıllık):
        bench_eq = yıllık_net × ε
    (benchmark %100 maruziyetle kazanır; strateji ε≈%0,3 ile rekabet
    eder — eşit-getiri kıyası bu ölçekte yapılır.)
  - İşlem-başı eşdeğer (yalnız ARİTMETİK çevrim; karışıklığı önlemek
    için açık körü):
        r* = bench_eq / (trades_per_year × notional/equity)
           = yıllık_net × λ / trades_per_year
    (λ = ortalama açık pozisyon; 'yıllık getiriyi işlem sayısına böl'
    formundan FARKLI: orada λ yoktu → %100 maruziyet varsayımı.)
  - Dev dönemi BOĞA rejimi bağımlılığı AYRICA raporlanır (yıllık
    kırılım); hurdle benimsenmesi yalnız operatör.

Girdi sabitleri (kaynaklı): Görev C V0 yapısal alanları (getiri
OKUNMADI): trades_per_day=0.072072, notional=29.9456 USDT,
equity=3490 USDT; hold=30 bar=5 gün (protokol ileri ufuk/medyan tutma);
BTC giriş çıkış ücreti 2×0.05 % (belgeli varsayım, önceki script ile
aynı).

BU ÇALIŞMA PASİF BENCHMARK HESABIDIR — strateji performans keşfi
değildir; yalnız dev dönemi fiyat verisi okunur.
"""
import argparse
import datetime
import json

DAY_MS = 86_400_000
DEV_END_MS = int(datetime.datetime(
    2024, 12, 31, 23, 59, 59, 999000,
    tzinfo=datetime.timezone.utc).timestamp() * 1000)
DAYS_PER_YEAR = 365.25

TRADES_PER_DAY = 0.072072
NOTIONAL_USDT = 29.9456
EQUITY_USDT = 3490.0
HOLD_BARS = 30
BARS_PER_DAY = 6
BTC_FEE_PCT = 2 * 0.05


def load_close_series(path):
    """(ts, close) — yalnız dev dönemine kırpılmış."""
    with open(path) as f:
        raw = json.load(f)
    items = sorted((int(k), v[0]) for k, v in raw.items()
                   if int(k) <= DEV_END_MS)      # v[0] = kapanış
    return [t for t, _ in items], [c for _, c in items]


def annualized(ts, closes, fee_pct):
    t0, t1 = ts[0], ts[-1]
    p0, p1 = closes[0], closes[-1]
    days = (t1 - t0) / DAY_MS
    gross = p1 / p0 - 1.0
    net = gross - fee_pct / 100.0
    ann = (1.0 + net) ** (DAYS_PER_YEAR / days) - 1.0
    return {"start_utc": datetime.datetime.fromtimestamp(
                t0 / 1000, datetime.timezone.utc).isoformat(),
            "end_utc": datetime.datetime.fromtimestamp(
                t1 / 1000, datetime.timezone.utc).isoformat(),
            "days": round(days, 1),
            "p0": p0, "p1": p1,
            "gross_return_pct": round(gross * 100, 2),
            "cost_assumption_pct": fee_pct,
            "net_return_pct": round(net * 100, 2),
            "annualized_net_pct": round(ann * 100, 4)}


def yearly_breakdown(ts, closes, fee_pct):
    """Yıllara göre B&H getiri — boğa rejimi bağımlılığı kanıtı."""
    out = {}
    # yıl sonu çıpaları: her takvim yılı sonundaki son kapanış
    year_last = {}
    for t, c in zip(ts, closes):
        y = datetime.datetime.fromtimestamp(
            t / 1000, datetime.timezone.utc).year
        year_last[y] = (t, c)          # ts artan → son atamasyon geçerli
    years = sorted(year_last)
    prev_close = closes[0]
    prev_t = ts[0]
    for y in years:
        t, c = year_last[y]
        gross = c / prev_close - 1.0
        days = (t - prev_t) / DAY_MS
        ann = (1.0 + gross) ** (DAYS_PER_YEAR / max(days, 1.0)) - 1.0
        out[f"{y}"] = {
            "period_days": round(days, 1),
            "gross_return_pct": round(gross * 100, 2),
            "annualized_gross_pct": round(ann * 100, 2)}
        prev_close, prev_t = c, t
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--btc-json", required=True)
    ap.add_argument("--eth-json", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    # ---- strateji maruziyet yapısı (yapısal sabitler) --------------------
    hold_days = HOLD_BARS / BARS_PER_DAY
    lam = TRADES_PER_DAY * hold_days          # ortalama eşzamanlı pozisyon
    notional_frac = NOTIONAL_USDT / EQUITY_USDT
    eps = lam * notional_frac                 # ortalama equity maruziyeti
    trades_per_year = TRADES_PER_DAY * DAYS_PER_YEAR

    benchmarks = {}
    for name, path in (("btc", args.btc_json), ("eth", args.eth_json)):
        ts, closes = load_close_series(path)
        ann = annualized(ts, closes, BTC_FEE_PCT)
        yearly = yearly_breakdown(ts, closes, BTC_FEE_PCT)
        # ---- risk-eşleştirilmiş dönüşümler (A1 kuralı) ------------------
        bench_eq_pct = ann["annualized_net_pct"] * eps      # equity/yıl
        r_star_pct = ann["annualized_net_pct"] * lam / trades_per_year
        benchmarks[name] = {
            "buyhold_dev_period": ann,
            "yearly_breakdown_gross": yearly,
            "regime_dependency_note":
                "dev dönemi BTC +%s brüt (güçlü boğa); benchmark "
                "hurdle'ı rejime BAĞLIDIR — ay-yıl kırılımı yukarıda; "
                "2022 gibi ayı yıllarda hurdle NEGATİF olur (nakit "
                "seçim kuralı devreye girer)"
                % ann["gross_return_pct"],
            "risk_matched": {
                "avg_concurrent_positions_lambda": round(lam, 4),
                "avg_equity_exposure_fraction_eps": round(eps, 6),
                "exposure_pct": round(eps * 100, 4),
                "benchmark_equity_return_pct_per_year": round(
                    bench_eq_pct, 6),
                "per_trade_equivalent_pct": round(r_star_pct, 4),
                "derivation": "bench_eq = yıllık_net × ε; r* = "
                              "yıllık_net × λ / trades_per_year "
                              "(ε = λ × notional/equity; λ = "
                              "trades_per_day × hold_days — Little "
                              "yasası; GETİRİ İŞLEM SAYISINA BÖLÜNMEDİ, "
                              "önce maruziyet oranı uygulandı)",
                "vs_old_method": "eski (İPTAL): yıllık_net / "
                                 "trades_per_year — %100 maruziyet "
                                 "varsayımı; yeni yöntem λ faktörüyle "
                                 "(≈0,36) maruziyet eşitlemesi yapar",
                },
        }

    out = {
        "date": "2026-12-07",
        "authority": "Talimat D §2 A1 — risk-eşleştirilmiş benchmark; "
                     "PROPOSED (benimseme operatör)",
        "strategy_exposure_inputs": {
            "trades_per_day": TRADES_PER_DAY,
            "hold_bars": HOLD_BARS,
            "hold_days": hold_days,
            "avg_concurrent_positions_lambda": round(lam, 4),
            "notional_usdt": NOTIONAL_USDT,
            "equity_usdt": EQUITY_USDT,
            "notional_per_equity_frac": round(notional_frac, 6),
            "avg_equity_exposure_eps": round(eps, 6),
            "trades_per_year": round(trades_per_year, 2),
            "source": "Görev C V0 yapısal alanlar (getiri OKUNMADI)",
        },
        "benchmarks": benchmarks,
        "hurdle_selection_rule_PREDECLARED": "hurdle = max(nakit, BTC "
                                             "B&H) — risk-eşleştirilmiş "
                                             "ölçekte raporlanır",
        "labels": {
            "passive_benchmark_only": True,
            "strategy_performance_discovery": False,
            "c2_representation": "INSUFFICIENT — MME UNRESOLVED kalır "
                                 "(A2)",
        },
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
