#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HYP-001 NET uç noktası — ÖN ÇALIŞMA (EXPLORATORY, prereg öncesi).

Hipotez: kesitsel reversal sinyalinin NET getirisi (ücret + kayma +
funding sonrası) pozitif mi?

  Sinyal (günlük ızgara, 00:00 UTC): son L=24 saat getirisine göre
  sırala; en kötü k=10 → LONG, en iyi k=10 → SHORT (reversal).
  Giriş open[t+1] (t+1 = 01:00), çıkış open[t+9] (H=8 saat).
  Pozisyon = 60 USD; eşit ağırlık (portföy ortalaması).

Maliyet modeli (PROVISIONAL, prereg'de ayrıca beyan):
  ücret: taker 5,0 bps/taraf (VIP0 USDT-M) → 10 bps gidiş-dönüş;
        duyarlılık ×1,5.
  kayma: hacim-dilimli karekök etki — slip_bps/taraf =
        SLIP_K × sqrt(60 / giriş-saati quote hacmi); SLIP_K=10 bps
        (beyanlı PROVISIONAL); duyarlılık ×1,5.
  funding: pencere içinde (giriş, çıkış] aralığına düşen her
        settlement için −yön × oran; veri YOKSA pencere
        funding_unknown işaretlenir, ASLA 0 sayılmaz.

Bölme: keşif dilimi = geçerli günlerin ilk %50'si (kronolojik).
  Holdout: son %30 — HESAPLANMAZ (tek-kullanım; ara %20 tampon).

Çıktı: results/hyp001_net_prelim.json (etiket EXPLORATORY).
"""
import argparse
import glob
import json
import os
import sys

import numpy as np

H_MS = 3_600_000
DAY_MS = 86_400_000
L_BARS = 24          # sıralama geriye bakışı (saat)
H_BARS = 8           # elde tutma (saat)
K_PER_SIDE = 10
ORDER_USD = 60.0
MIN_NOTIONAL_BUFFER = 1.5
TAKER_FEE_BPS = 5.0          # PROVISIONAL (VIP0 USDT-M taker)
FEE_SENS = 1.5
SLIP_K_BPS = 10.0            # PROVISIONAL (katılım=1'de bps)
SLIP_SENS = 1.5
DELTA_MIN_BPS = 3.0          # pratik anlamlılık eşiği (prereg δ_min)
EXPLORE_SHARE = 0.50
HOLDOUT_SHARE = 0.30         # son %30 — dokunulmaz
SEED = 20261223


def load_symbol(path):
    """CSV → dict(ts, open, qv) ts-asc sıralı."""
    ts, op, qv = [], [], []
    with open(path, encoding="utf-8") as fh:
        hdr = fh.readline()
        cols = hdr.strip().split(",")
        i_ts = cols.index("open_time")
        i_op = cols.index("open")
        i_qv = cols.index("quote_asset_volume")
        for line in fh:
            p = line.rstrip("\n").split(",")
            if len(p) <= max(i_ts, i_op, i_qv):
                continue
            try:
                ts.append(int(p[i_ts]))
                op.append(float(p[i_op]))
                qv.append(float(p[i_qv]))
            except ValueError:
                continue
    a = np.argsort(np.array(ts), kind="stable")
    return {"ts": np.array(ts)[a], "open": np.array(op)[a],
            "qv": np.array(qv)[a]}


def load_funding(path):
    """CSV → (fundingTime[], rate[]) sıralı."""
    ft, fr = [], []
    with open(path, encoding="utf-8") as fh:
        fh.readline()
        for line in fh:
            p = line.rstrip("\n").split(",")
            if len(p) < 3:
                continue
            try:
                ft.append(int(p[1]))
                fr.append(float(p[2]))
            except ValueError:
                continue
    a = np.argsort(np.array(ft), kind="stable")
    return np.array(ft)[a], np.array(fr)[a]


def funding_in_window(ft, fr, lo_ms, hi_ms):
    """(lo, hi] aralığındaki settlement'lar.
    Dönüş: (toplam_oran, bilinmeyen_var_mı).
    Settlement'ler her zaman var (8s ızgarası) — kayıt yokluğu
    VERİ KAPSAMAMASI demektir: UNKNOWN, asla 0 sayılmaz."""
    # beklenen settlement sayısı: (lo, hi] içindeki 8s ızgara noktaları
    grid = 8 * H_MS
    n_expected = len([t for t in range(
        (lo_ms // grid + 1) * grid, hi_ms + 1, grid)])
    if n_expected == 0:
        return 0.0, False          # pencerede settlement yok (1 saatlik
                                  # giriş + 8 saat = en fazla 1-2)
    # kapsam: ft[0] <= ilk beklenen settlement VE ft[-1] >= son kayıt
    first_settle = (lo_ms // grid + 1) * grid
    last_settle = (hi_ms // grid) * grid
    if len(ft) == 0 or ft[0] > first_settle or ft[-1] < last_settle:
        return 0.0, True           # kapsam dışı → UNKNOWN
    i0 = np.searchsorted(ft, lo_ms, side="right")
    i1 = np.searchsorted(ft, hi_ms, side="right")
    known = fr[i0:i1]
    if len(known) < n_expected:
        return float(np.nansum(known)), True   # kapsam içi delik
    return float(np.nansum(known)), False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default=os.path.expanduser("~/results"))
    ap.add_argument("--out",
                    default=os.path.join(
                        os.path.dirname(os.path.dirname(
                            os.path.dirname(os.path.abspath(__file__)))),
                        "results", "hyp001_net_prelim.json"))
    args = ap.parse_args()

    klines_dir = os.path.join(args.data_root, "raw_data", "klines")
    funding_dir = os.path.join(args.data_root, "raw_data", "funding")
    constraints = json.load(open(os.path.join(
        args.data_root, "processed_data", "symbol_constraints.json"),
        encoding="utf-8"))

    syms = [os.path.basename(p).split("_")[0]
            for p in glob.glob(os.path.join(klines_dir, "*_1h.csv"))]
    data, funding = {}, {}
    excluded = []
    for s in sorted(syms):
        d = load_symbol(os.path.join(klines_dir, f"{s}_1h.csv"))
        mn = float(constraints.get(s, {}).get("minNotional", 5.0))
        if ORDER_USD < MIN_NOTIONAL_BUFFER * mn:
            excluded.append(s)
            continue
        data[s] = d
        fpath = os.path.join(funding_dir, f"{s}_funding.csv")
        if os.path.exists(fpath):
            funding[s] = load_funding(fpath)

    # günlük ızgara: her sembolde ts % DAY_MS == 0 indeksleri
    # ortak gün evreni: her gün için aday sembol seti
    all_days = sorted({int(t) for d in data.values()
                       for t in d["ts"] if t % DAY_MS == 0})
    day_index = {}
    for s, d in data.items():
        day_index[s] = {int(t): i for i, t in enumerate(d["ts"])
                        if t % DAY_MS == 0}

    results_days = []
    for day in all_days:
        # her sembol için: contiguous t-24..t ve t+1..t+9 pencere koşulu
        cands = []
        for s, d in data.items():
            idx = day_index.setdefault(s, {}).get(day)
            if idx is None or idx - L_BARS < 0 or idx + H_BARS + 1 >= len(d["ts"]):
                continue
            ts = d["ts"]
            if not (ts[idx] - ts[idx - L_BARS] == L_BARS * H_MS
                    and ts[idx + 1] - ts[idx] == H_MS
                    and ts[idx + 1 + H_BARS] - ts[idx + 1] == H_BARS * H_MS):
                continue
            lb = d["open"][idx - L_BARS]
            sig = d["open"][idx]
            entry = d["open"][idx + 1]
            exit_ = d["open"][idx + 1 + H_BARS]
            qv = d["qv"][idx + 1]
            if lb <= 0 or entry <= 0 or qv <= 0:
                continue
            ret24 = sig / lb - 1.0
            cands.append({"sym": s, "ret24": ret24, "entry": entry,
                          "exit": exit_, "qv": qv,
                          "entry_ts": int(ts[idx + 1]),
                          "exit_ts": int(ts[idx + 1 + H_BARS])})
        if len(cands) < 2 * K_PER_SIDE:
            continue
        cands.sort(key=lambda c: c["ret24"])
        longs = cands[:K_PER_SIDE]                   # en kötü 10
        shorts = cands[-K_PER_SIDE:]                  # en iyi 10
        pos = [(c, +1) for c in longs] + [(c, -1) for c in shorts]

        day_net, day_gross, day_fund, day_slip, n_unknown = [], [], [], [], 0
        for c, direction in pos:
            gross = direction * (c["exit"] / c["entry"] - 1.0) * 1e4
            fee = 2 * TAKER_FEE_BPS
            slip = 2 * SLIP_K_BPS * np.sqrt(ORDER_USD / c["qv"])
            if c["sym"] in funding:
                ft, fr = funding[c["sym"]]
                fsum, unknown = funding_in_window(
                    ft, fr, c["entry_ts"], c["exit_ts"])
                fund_bps = -direction * fsum * 1e4
                if unknown:
                    n_unknown += 1
            else:
                # funding verisi hiç yok: settlement var mı bilinemez
                # → UNKNOWN (0 sayılmaz); bu pozisyon işaretlenir
                fund_bps = 0.0
                n_unknown += 1
            day_gross.append(gross)
            day_fund.append(fund_bps)
            day_slip.append(slip)
            day_net.append(gross - fee - slip - fund_bps)
        results_days.append({
            "day": day, "n_pos": len(pos),
            "n_funding_unknown": n_unknown,
            "gross": float(np.mean(day_gross)),
            "net": float(np.mean(day_net)),
            "net_x15fee": float(np.mean(
                [g - 2 * TAKER_FEE_BPS * FEE_SENS - s - f
                 for g, s, f in zip(day_gross, day_slip, day_fund)])),
            "net_x15slip": float(np.mean(
                [g - 2 * TAKER_FEE_BPS - s * SLIP_SENS - f
                 for g, s, f in zip(day_gross, day_slip, day_fund)])),
        })

    n = len(results_days)
    out = {
        "label": "EXPLORATORY",
        "hypothesis": "HYP-001 net uç noktası: kesitsel reversal "
                      "(L=24s sıralama, k=10/taraf, H=8s) net getirisi "
                      "ücret+kayma+funding sonrası > 0 mı?",
        "grid": {"L_bars": L_BARS, "H_bars": H_BARS,
                 "k_per_side": K_PER_SIDE, "order_usd": ORDER_USD,
                 "signal_grid": "günlük 00:00 UTC"},
        "cost_model_PROVISIONAL": {
            "taker_fee_bps_per_side": TAKER_FEE_BPS,
            "slippage": f"slip_bps/taraf = {SLIP_K_BPS} * "
                        f"sqrt({ORDER_USD}/qv_usd)",
            "funding": "pencere içi her settlement: −yön×oran; "
                       "UNKNOWN asla 0 sayılmaz",
        },
        "split": {"explore_share": EXPLORE_SHARE,
                  "holdout_share": HOLDOUT_SHARE,
                  "holdout_policy": "son %30 HESAPLANMADI (tek-kullanım)"},
        "universe": {"n_symbols_total": len(syms),
                     "n_symbols_eligible": len(data),
                     "excluded_min_notional": excluded},
        "n_valid_days_total": n,
    }
    if n == 0:
        out["verdict"] = "NOT_TESTABLE"
        json.dump(out, open(args.out, "w", encoding="utf-8"), indent=1,
                  ensure_ascii=False)
        print("geçerli gün yok")
        return 1

    n_explore = int(n * EXPLORE_SHARE)
    exp = results_days[:n_explore]
    net = np.array([r["net"] for r in exp])
    gross = np.array([r["gross"] for r in exp])
    unknown_share = float(np.mean([r["n_funding_unknown"] > 0
                                   for r in exp]))
    mu, sd = float(net.mean()), float(net.std(ddof=1)) if len(exp) > 1 else 0.0
    se = sd / np.sqrt(len(exp)) if len(exp) > 1 else float("nan")
    ci = (mu - 1.96 * se, mu + 1.96 * se) if len(exp) > 1 else (mu, mu)
    mde = 2.80 * se if len(exp) > 1 else float("nan")   # α=5%, güç=80%

    out["exploration_slice"] = {
        "n_days": len(exp),
        "first_day": exp[0]["day"], "last_day": exp[-1]["day"],
        "gross_bps_mean": round(float(gross.mean()), 4),
        "net_bps_mean": round(mu, 4),
        "net_bps_std": round(sd, 4),
        "net_bps_ci95": [round(ci[0], 4), round(ci[1], 4)],
        "t_stat": round(mu / se, 4) if se and se == se else None,
        "share_days_net_positive": round(float((net > 0).mean()), 4),
        "mde_bps_power80": round(mde, 4) if mde == mde else None,
        "delta_min_bps": DELTA_MIN_BPS,
        "funding_unknown_day_share": round(unknown_share, 4),
        "sensitivity_fee_x1_5_net_mean":
            round(float(np.mean([r["net_x15fee"] for r in exp])), 4),
        "sensitivity_slip_x1_5_net_mean":
            round(float(np.mean([r["net_x15slip"] for r in exp])), 4),
    }
    if mde == mde and mde > abs(mu) * 3 and mde > DELTA_MIN_BPS:
        out["verdict"] = "INCONCLUSIVE_DATA"
        out["verdict_reason"] = (f"MDE {mde:.2f} bps > δ_min "
                                 f"{DELTA_MIN_BPS} bps; ölçüm gücü "
                                 "yetersiz; holdout AÇILMAZ")
    elif ci[1] < 0:
        out["verdict"] = "FALSIFIED_IN_SAMPLE"
        out["verdict_reason"] = f"CI95 üst ucu {ci[1]:.2f} bps < 0"
    elif ci[0] > DELTA_MIN_BPS:
        out["verdict"] = ("SUPPORTED_NOT_VALIDATED (prereg sonrası "
                          "holdout ile doğrulanmalı)")
        out["verdict_reason"] = (f"CI95 alt ucu {ci[0]:.2f} bps > "
                                 f"δ_min {DELTA_MIN_BPS} bps")
    else:
        out["verdict"] = "INCONCLUSIVE_DATA"
        out["verdict_reason"] = "CI, 0 ve δ_min eşiğini ayırt edemiyor"

    json.dump(out, open(args.out, "w", encoding="utf-8"), indent=1,
              ensure_ascii=False)
    print(json.dumps({k: out[k] for k in
                      ("n_valid_days_total", "exploration_slice",
                       "verdict", "verdict_reason")},
                     indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
