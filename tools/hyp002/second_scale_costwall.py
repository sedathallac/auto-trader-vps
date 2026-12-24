#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HYP-002 — saniye-ölçeği taker scalping maliyet duvarı ÖN ÖLÇÜMÜ.

Kullanıcı hedefi (2026-12-23): 'saniye saniye al-sat, komisyon
çıktıktan sonra kalan cent'i kapat, 7/24'. Bu araç o hedefin
EKONOMİK fizibilitesini kayıtlı GERÇEK piyasa verisiyle ölçer:

  1. GERÇEK spread (bookTicker üst-seviye bid/ask) → taker gidiş-dönüş
     maliyeti = 2×spread + 2×taker_fee.
  2. Saniye-ölçeği brüt hareket (trade akışı, 1s/5s/60s ızgara) →
     'cent'i kapatmak' için gereken hareket mevcut mu?
  3. 60 USD'lik emrin üst-seviye derinliği aşma payı.

ETİKET: EXPLORATORY (ön çalışma; prereg kilitlenMEDİ, keşif dilimi =
kayıtların tamamı; holdout ayrılmadı — süre zaten ~10 dk/sembol).
Veri: ~/futures-research/canary-v2/mdr-* (schema canary-mdr-raw/2).
Komisyon: PROVISIONAL — VIP0 USDT-M taker 5,0 bps/taraf (0,05%);
duyarlılık ×1,5 (7,5 bps/taraf). Hesap-specific kanıt GEREKLİ (B5).

Çıktı: results/hyp002_second_scale_prelim.json
"""
import argparse
import glob
import json
import os
import sys
from collections import defaultdict

import numpy as np

HORIZONS_S = (1, 5, 60)
TAKER_FEE_BPS = 5.0          # PROVISIONAL (VIP0 USDT-M)
FEE_SENS_MULT = 1.5
ORDER_USD = 60.0


def load_bookticker(paths):
    """bookTicker jsonl → (ts_ms, bid, ask, bid_sz, ask_sz) dizileri."""
    ts, bid, ask, bsz, asz = [], [], [], [], []
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                    d = json.loads(rec["raw"])["data"]
                    ts.append(rec["trade_ms"])
                    bid.append(float(d["b"]))
                    ask.append(float(d["a"]))
                    bsz.append(float(d["B"]))
                    asz.append(float(d["A"]))
                except (ValueError, KeyError, TypeError):
                    continue
    a = np.argsort(np.array(ts), kind="stable")
    return (np.array(ts)[a], np.array(bid)[a], np.array(ask)[a],
            np.array(bsz)[a], np.array(asz)[a])


def load_last_price(paths):
    """trade jsonl → saniye ızgarasında SON işlem fiyatı."""
    ts, px = [], []
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                    raw = json.loads(rec["raw"])
                    d = raw.get("data", raw)
                    ts.append(rec["trade_ms"])
                    px.append(float(d["p"]))
                except (ValueError, KeyError, TypeError):
                    continue
    if not ts:
        return np.array([]), np.array([])
    t = np.array(ts)
    a = np.argsort(t, kind="stable")
    t, p = t[a], np.array(px)[a]
    # saniye ızgarası: her saniye kovasının son fiyatı
    sec = t // 1000
    uniq, idx = np.unique(sec, return_index=True)
    # her kovanın SON kaydı: arka arama
    last_idx = np.searchsorted(sec, uniq, side="right") - 1
    return uniq.astype(np.int64), p[last_idx]


def pctl(a, q):
    if len(a) == 0:
        return None
    return round(float(np.percentile(a, q)), 4)


def spread_stats(bid, ask, bsz, asz):
    mid = (bid + ask) / 2.0
    spread_bps = (ask - bid) / mid * 1e4
    # 60 USD emir üst-seviyeyi aşıyor mu? (yalnız ask tarafı, alım)
    ask_notional = ask * asz
    exceeds = ask_notional < ORDER_USD
    return {
        "n": int(len(spread_bps)),
        "spread_bps_median": pctl(spread_bps, 50),
        "spread_bps_mean": round(float(np.mean(spread_bps)), 4),
        "spread_bps_p90": pctl(spread_bps, 90),
        "spread_bps_p99": pctl(spread_bps, 99),
        "spread_bps_max": round(float(np.max(spread_bps)), 4),
        "share_60usd_exceeds_top_of_book": round(float(exceeds.mean()), 6),
        "median_top_ask_notional_usd": pctl(ask_notional, 50),
    }


def move_stats(sec, px, horizon_s):
    """H saniyelik |ΔP|/P dağılımı (tam-öngörü tavanı)."""
    if len(px) < 2:
        return {"n": 0}
    h = horizon_s
    a = sec
    b = sec + h
    j = np.searchsorted(a, b, side="right") - 1
    ok = (j >= 0) & (j < len(px)) & (a < b)
    i_idx = np.arange(len(px))
    i_ok, j_ok = i_idx[ok], j[ok]
    same = a[i_ok] + h <= (a[j_ok] if j_ok.max() < len(a) else np.inf)
    # yalnız tam h saniye sonra kova VARSA (kova = a[j_ok] - a[i_ok] == h)
    gap_ok = (a[j_ok] - a[i_ok]) == h
    i_f, j_f = i_ok[gap_ok], j_ok[gap_ok]
    if len(i_f) == 0:
        return {"n": 0}
    rets = np.abs(px[j_f] / px[i_f] - 1.0) * 1e4
    return {
        "n": int(len(rets)),
        "move_bps_median": pctl(rets, 50),
        "move_bps_mean": round(float(np.mean(rets)), 4),
        "move_bps_p90": pctl(rets, 90),
        "move_bps_p99": pctl(rets, 99),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recordings-root",
                    default=os.path.expanduser(
                        "~/futures-research/canary-v2"))
    ap.add_argument("--out",
                    default=os.path.join(
                        os.path.dirname(os.path.dirname(
                            os.path.dirname(os.path.abspath(__file__)))),
                        "results", "hyp002_second_scale_prelim.json"))
    args = ap.parse_args()

    # oturum → sembol → dosyalar
    bt_sessions = defaultdict(lambda: defaultdict(list))
    tr_sessions = defaultdict(lambda: defaultdict(list))
    for m in glob.glob(os.path.join(args.recordings_root,
                                    "mdr-*", "*", "bookTicker",
                                    "*.jsonl")):
        parts = m.split(os.sep)
        bt_sessions[parts[-4]][parts[-3]].append(m)
    for m in glob.glob(os.path.join(args.recordings_root,
                                    "mdr-*", "*", "trade",
                                    "*.jsonl")):
        parts = m.split(os.sep)
        tr_sessions[parts[-4]][parts[-3]].append(m)

    out = {
        "label": "EXPLORATORY",
        "hypothesis": "HYP-002: saniye-ölçeği taker scalping — brüt "
                      "hareket, (2×spread + 2×taker ücreti) maliyet "
                      "duvarını geçebilir mi?",
        "user_goal_declaration": "saniye saniye al-sat; komisyon sonrası "
                                 "kalan cent; 7/24 döngü (2026-12-23)",
        "data": {
            "recordings_root": args.recordings_root,
            "sessions": sorted(bt_sessions.keys()),
            "schema": "canary-mdr-raw/2",
            "note": "kayıt süresi ~10 dk/sembol; bu bir ÖN ölçümdür, "
                    "prereg kilitlenmeden yapıldı (keşif beyanı)",
        },
        "cost_model": {
            "taker_fee_bps_per_side_PROVISIONAL": TAKER_FEE_BPS,
            "fee_source": "VIP0 USDT-M taker 0,05% — resmî sayfa "
                          "JS-render olduğu için doğrulanamadı; hesap-"
                          "specific kanıt GEREKLİ (B5)",
            "fee_sensitivity_multiplier": FEE_SENS_MULT,
            "spread_source": "GERÇEK kayıtlı bookTicker üst-seviyesi",
        },
        "symbols": {},
    }

    for session in sorted(tr_sessions.keys()):
        for sym in sorted(set(list(bt_sessions[session].keys()) +
                              list(tr_sessions[session].keys()))):
            bt = bt_sessions[session].get(sym, [])
            tr = tr_sessions[session].get(sym, [])
            entry = {}
            if bt:
                ts, bid, ask, bsz, asz = load_bookticker(bt)
                sp = spread_stats(bid, ask, bsz, asz)
                entry["spread"] = sp
                rt = 2 * sp["spread_bps_median"] + 2 * TAKER_FEE_BPS
                entry["round_trip_cost_bps"] = round(rt, 4)
                entry["round_trip_cost_bps_fee_x1_5"] = round(
                    2 * sp["spread_bps_median"] +
                    2 * TAKER_FEE_BPS * FEE_SENS_MULT, 4)
                entry["round_trip_cost_usd_on_60"] = round(
                    rt / 1e4 * ORDER_USD, 4)
            if tr:
                sec, px = load_last_price(tr)
                entry["moves"] = {}
                for h in HORIZONS_S:
                    ms = move_stats(sec, px, h)
                    if ms.get("n", 0) > 0 and \
                            "round_trip_cost_bps" in entry:
                        cost = entry["round_trip_cost_bps"]
                        # tam-öngörü tavanı: |ΔP| > maliyet payı
                        i0 = 0
                        # yeniden hesapla (pay) — basit yol:
                        mv = _move_arr(sec, px, h)
                        if mv is not None:
                            ms["share_move_gt_cost"] = round(
                                float((mv > cost).mean()), 6)
                            ms["perfect_foresight_net_median_bps"] = \
                                round(ms["move_bps_median"] - cost, 4)
                    entry["moves"][f"{h}s"] = ms
            if entry:
                out["symbols"].setdefault(sym, {})[session] = entry

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1, ensure_ascii=False)
    print(f"yazıldı: {args.out}")
    for sym, sessions in out["symbols"].items():
        for s, e in sessions.items():
            sp = e.get("spread", {})
            print(f"{sym:9s} {s:14s} spread_med={sp.get('spread_bps_median')} "
                  f"bps  RT={e.get('round_trip_cost_bps')} bps "
                  f"({e.get('round_trip_cost_usd_on_60')}$ / 60$ emir)  "
                  f"1s move med={e.get('moves', {}).get('1s', {}).get('move_bps_median')}")


def _move_arr(sec, px, h):
    if len(px) < 2:
        return None
    b = sec + h
    j = np.searchsorted(sec, b, side="right") - 1
    ok = (j >= 0) & (j < len(px))
    i_idx = np.arange(len(px))
    i_ok, j_ok = i_idx[ok], j[ok]
    gap_ok = (sec[j_ok] - sec[i_ok]) == h
    i_f, j_f = i_ok[gap_ok], j_ok[gap_ok]
    if len(i_f) == 0:
        return None
    return np.abs(px[j_f] / px[i_f] - 1.0) * 1e4


if __name__ == "__main__":
    sys.exit(main())
