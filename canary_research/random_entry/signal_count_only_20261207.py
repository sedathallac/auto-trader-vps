#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""signal_count_only_20261207.py — TALİMAT D / K2: COUNT-ONLY sinyal
sayımı (T1 dondurulmuş kural altında).

AMAÇ: CANARY stratejisinin H1 sinyal katmanının (TSMom 180×4h momentum
işareti FLIP olayları) hücre/yıl/sembol/zaman-kümesi bazında SAYISINI
üretmek. Bu sayım:

  - Hiçbir forward-return / PnL / net-return / performans alanı OKUMAZ
    (kod seviyesinde doğrulanabilir — aşağıda 'YAPISAL GARANTİ').
  - Birincil mühürlü holdout (113) ve 519'luk ikincil mühürlü kümeyi
    AYRI tutar ve raporlar.
  - T1 (yapısal yaşayabilirlik) girdilerini üretir: değerlendirilebilir
    sinyal taşıyan sembol sayısı + hücre bar kapsamı.
  - T2/δ KULLANMAZ (donduruldu/ertelendi).

SİNYAL TANIMI (dondurulmuş; üretim kaynaklı):
  - H1 TSMom(180×4h) momentum işareti FLIP olayı — h1_adapter.py
    H1SignalEngine.end_bar/begin_bar semantiğinin birebir yeniden
    üretimi: her bar kapanışında m = close[i]/close[i-180] − 1;
    sig = sign(m) (m=0 → hedef yön taşınır); FLIP ⇔ sig ≠ 0 ve
    sig ≠ mevcut hedef yön (dir). EWMA vol (HALFLIFE=42 bar,
    LAMBDA=exp(ln0.5/42)) yalnız sinyal ÜRETİM koşuludur (var > 0);
    yön'e karışmaz. begin_bar pop'u fiyat GEREKTİRMEZ.
  - Warm-up: KLINES_LIMIT = 410 bar (canary_brain_runner) — bar
    indeksi < 410 iken üretilen flip'ler motor durumunu BESLER ama
    SAYILMAZ (kapsam sayacı olarak ayrı raporlanır).
  - Likidite kapısı (brain_replay L119-136 DONDURULMUŞ kural):
    karar barının UTC gününden ÖNCEKİ ≤30 GEÇERLI günün (6 tamamlanmış
    4h bar) günlük quote-volume medyanı ≥ 5.000.000 USDT; ≥7 gözlem
    gerekir; yoksa fail-closed (kapı RED).
  - Hücre dönemleri: dev_core [−∞, 2024-12-31 23:59:59.999Z];
    primary_sealed_holdout [2025-02-01, 2026-12-05 23:59:59Z];
    secondary_519 per-symbol evaluable_from_utc → 2026-12-05;
    diagnostic hücreler ayrı (etiketli). Embargo (2025-01) hiçbir
    hücreye ait değildir — otomatik dışarıda kalır.

ÜST SINIR ETİKETİ: canlı beyin zincirinin kalite / momentum-tükenmesi
/ volatilite-tavan / maliyet kapıları (canary_brain.BrainScanner) ve
pozisyon kapasitesi (RiskManager, kapasite-2) sayıma DAHİL DEĞİLDİR.
Gerçek üretim aday/giriş sayısı bu sayıdan DÜŞÜKTÜR. Sayım T1
varoluş eşiği ve etkin-n ÜST SINIRI içindir.

YAPISAL GARANTİ (ileri-veri okumama):
  - Sinyal motoru yalnız close[i], close[i-1], close[i-180] indekslerine
    erişir (i = güncel bar; tümü GEÇMİŞE eşit veya eşdeğer).
  - İleri veriye TEK erişim: değerlendirilebilirlik sayaçlarında
    ts[i+30] ZAMAN DAMGASI varlık/süreklilik kontrolü (ts dizisi —
    FİYAT DEĞİL; ileri kapanış değeri ASLA okunmaz).
  - Prefix tutarlılık testi (tests/test_signal_count_only_20261207.py):
    ilk k barla yapılan koşum, tam koşumun ilk k barına düşen
    flip'leri BİREBİR üretir → fonksiyon k sonrasındaki verilere
    bakmamayı yapısal olarak kanıtlar.

Koşum: /usr/bin/python3 -I canary_research/random_entry/
signal_count_only_20261207.py --out <json>  (numpy 1.26).
"""
import argparse
import datetime
import json
import math
import os
from collections import Counter, defaultdict

import numpy as np

# ---- dondurulmus sabitler (uretim kaynakli; yukarida kaynaklari) ----------
LOOKBACK = 180                       # h1_adapter.LOOKBACK
HALFLIFE = 42.0                      # h1_adapter.HALFLIFE
LAMBDA = math.exp(math.log(0.5) / HALFLIFE)
WARMUP_BARS = 410                    # canary_brain_runner.KLINES_LIMIT
BAR_MS = 4 * 3600 * 1000
DAY_MS = 24 * 3600 * 1000
LIQ_WINDOW_DAYS = 30                 # brain_replay L129
LIQ_MIN_DAILY_OBS = 7                # brain_replay L130
LIQ_MIN_QV = 5_000_000.0             # brain_replay L133
FORWARD_HORIZON_BARS = 30            # purge_embargo ileri ufuk (varlık kontrolü)

DATA_V2 = os.path.expanduser(
    "~/canary-realdata-20261205/data/klines_4h_ohlc_v2")
DATA_DELIST = os.path.expanduser(
    "~/canary-realdata-20261205/data/delist_archive_v1/ohlc_4h")
MANIFEST = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "dev_holdout_split_manifest_v2_20261207.json")

DEV_END_MS = int(datetime.datetime(
    2024, 12, 31, 23, 59, 59, 999000,
    tzinfo=datetime.timezone.utc).timestamp() * 1000)
HOLDOUT_START_MS = int(datetime.datetime(
    2025, 2, 1, 0, 0, 0,
    tzinfo=datetime.timezone.utc).timestamp() * 1000)
WINDOW_END_MS = int(datetime.datetime(
    2026, 12, 5, 23, 59, 59, 999000,
    tzinfo=datetime.timezone.utc).timestamp() * 1000)


def load_symbol(sym):
    for d in (DATA_V2, DATA_DELIST):
        p = os.path.join(d, sym + ".json")
        if os.path.exists(p):
            with open(p) as f:
                raw = json.load(f)
            items = sorted((int(k), v) for k, v in raw.items())
            ts = np.array([t for t, _ in items], dtype=np.int64)
            close = np.array([v[0] for _, v in items], dtype=float)
            qv = np.array([v[2] for _, v in items], dtype=float)
            return ts, close, qv
    return None


def day_liquidity_gate(ts, qv):
    """Gün-bazlı medyan likidite kapısı: bar → (geçerli mi).
    Yalnız GEÇMİŞ günler (barın kendi günü HARİÇ — placebo/üretim
    tanımıyla aynı). Fiyat OKUNMAZ; yalnız qv ve ts."""
    day_id = ts // DAY_MS
    uniq, inv = np.unique(day_id, return_inverse=True)
    counts = np.bincount(inv)
    qvsum = np.bincount(inv, weights=qv)
    valid = counts == 6
    vd = uniq[valid]
    vq = qvsum[valid]
    n = len(vd)
    med = np.full(n, np.nan)
    for j in range(LIQ_MIN_DAILY_OBS, n):
        lo = max(0, j - LIQ_WINDOW_DAYS)
        med[j] = np.median(vq[lo:j])
    # bar → gün konumu (barın günü vd'de olmayabilir: kısmi gün);
    # j_arr[i] = o barın gününden ÖNCEKİ geçerli gün sayısı
    # (searchsorted left → vd[j_arr] barın gününden sonraki ilk geçerli
    #  gündür; pencere vd[max(0, j-30):j])
    j_arr = np.searchsorted(vd, day_id, side="left")
    gate = np.zeros(len(ts), dtype=bool)
    for i in range(len(ts)):
        j = int(j_arr[i])
        lo = max(0, j - LIQ_WINDOW_DAYS)
        nobs = j - lo
        if nobs >= LIQ_MIN_DAILY_OBS:
            gate[i] = bool(np.median(vq[lo:j]) >= LIQ_MIN_QV)
    return gate


def count_flips(ts, close, qv, period_start_ms, period_end_ms):
    """H1 TSMom(180×4h) flip sayımı — YALNIZ GEÇMİŞE BAKAR.

    Dönüş: (flips, stats) — flips: [(bar_open_ts, direction)];
    stats: kapsam sayaçları. İleri FİYAT verisi ASLA okunmaz; ileri
    ts yalnız VARLIK kontrolünde (değerlendirilebilirlik).
    """
    n = len(ts)
    gate = day_liquidity_gate(ts, qv)
    cl = close.tolist()            # hızlı skalar erişim
    tsl = ts.tolist()
    prev_close = None
    var = None
    dir_ = 0
    pend = 0
    flips = []
    stats = {"flips_raw_all": 0,          # motorun ürettiği TÜM flip'ler
             "flips_pre_warmup": 0,       # i < 410 (sayılmaz)
             "flips_period_out": 0,       # karar anı hücre dönemi dışı
             "flips_liq_rejected": 0,     # likidite kapısı red (dönem içi)
             "flips_counted": 0,
             "flips_evaluable": 0,        # ileri 30 bar VERİSİ var
             "flips_eval_missing": 0,
             "bars_in_period": 0}         # karar anı dönemdeki barlar
    for i in range(n):
        # ---- begin_bar pop (bar açılışı; fiyat GEREKMEZ) ---------------
        if pend != 0 and pend != dir_:
            dir_ = pend
            pend = 0
        # ---- end_bar (kapanış) ----------------------------------------
        if i > 0:
            r = math.log(cl[i] / cl[i - 1])
            var = r * r if var is None else LAMBDA * var + (1 - LAMBDA) * r * r
        if i >= LOOKBACK and var is not None and var > 0:
            m = cl[i] / cl[i - LOOKBACK] - 1.0
            sig = (1 if m > 0 else
                   (-1 if m < 0 else (dir_ if dir_ != 0 else 0)))
            if sig != 0 and sig != dir_:
                pend = sig
                stats["flips_raw_all"] += 1
                t_c = tsl[i] + BAR_MS      # karar anı = bar kapanışı
                in_period = (period_start_ms <= t_c <= period_end_ms)
                if i < WARMUP_BARS:
                    stats["flips_pre_warmup"] += 1
                    continue
                if not in_period:
                    stats["flips_period_out"] += 1
                    continue
                if not gate[i]:
                    stats["flips_liq_rejected"] += 1
                    continue
                flips.append((tsl[i], sig))
                stats["flips_counted"] += 1
                # değerlendirilebilirlik: ileri 30 bar VERİSİ (ts varlık +
                # süreklilik; FİYAT OKUNMAZ)
                if i + FORWARD_HORIZON_BARS < n and \
                        tsl[i + FORWARD_HORIZON_BARS] - tsl[i] == \
                        FORWARD_HORIZON_BARS * BAR_MS:
                    stats["flips_evaluable"] += 1
                else:
                    stats["flips_eval_missing"] += 1
    # dönem-içi bar sayısı (bar kapsamı; i koşulsuz — veri kapsamı)
    t_c_arr = ts + BAR_MS
    stats["bars_in_period"] = int(
        ((t_c_arr >= period_start_ms) & (t_c_arr <= period_end_ms)).sum())
    return flips, stats


def summarize_cell(name, symbols_period, stats_extra):
    """Hücre özeti: flip'ler + yıl/küme/sembol kırılımları."""
    all_flips = []       # (ts, dir, symbol)
    per_symbol_counts = Counter()
    per_symbol_eval = Counter()
    agg = {"flips_raw_all": 0, "flips_pre_warmup": 0,
           "flips_period_out": 0, "flips_liq_rejected": 0,
           "flips_counted": 0, "flips_evaluable": 0,
           "flips_eval_missing": 0, "bars_in_period": 0,
           "n_loaded": 0, "n_missing": 0}
    for sym, (ts, close, qv, p_start, p_end) in symbols_period:
        agg["n_loaded"] += 1
        flips, st = count_flips(ts, close, qv, p_start, p_end)
        for k in agg:
            if k not in ("n_loaded", "n_missing"):
                agg[k] += st[k]
        for t, d in flips:
            all_flips.append((t, d, sym))
            per_symbol_counts[sym] += 1
        if st["flips_evaluable"] > 0:
            per_symbol_eval[sym] += st["flips_evaluable"]
    n_flips = len(all_flips)
    longs = sum(1 for _, d, _ in all_flips if d > 0)
    shorts = n_flips - longs
    # yıl kırılımı (karar anı yılı)
    by_year = defaultdict(lambda: {"long": 0, "short": 0})
    for t, d, _ in all_flips:
        y = datetime.datetime.fromtimestamp(
            (t + BAR_MS) / 1000, datetime.timezone.utc).year
        by_year[y]["long" if d > 0 else "short"] += 1
    # zaman kümeleri (etkin bağımsızlık üst tahmini)
    bar_clusters = Counter(t for t, _, _ in all_flips)
    day_clusters = Counter((t + BAR_MS) // DAY_MS for t, _, _ in all_flips)
    counts = sorted(per_symbol_counts.values())
    out = {
        "role": stats_extra.get("role", ""),
        "n_symbols_in_cell": stats_extra.get("n_symbols"),
        "n_loaded": agg["n_loaded"],
        "n_missing_data": agg["n_missing"],
        "raw_flips_total": agg["flips_counted"],
        "long_flips": longs,
        "short_flips": shorts,
        "flips_by_year": {str(y): dict(v) for y, v in sorted(by_year.items())},
        "effective_clusters": {
            "distinct_4h_decision_bars": len(bar_clusters),
            "distinct_decision_days": len(day_clusters),
            "max_cluster_size_flips": (max(bar_clusters.values())
                                       if bar_clusters else 0),
            "note": "eşzamanlı flip'ler tek blok kabul edilir; distinct "
                    "gün sayısı daha konservatif bağımsızlık tahminidir"},
        "per_symbol": {
            "n_symbols_with_flips": len(per_symbol_counts),
            "n_symbols_with_evaluable_flips": len(per_symbol_eval),
            "flips_mean_per_active_symbol": (round(np.mean(counts), 2)
                                             if counts else 0.0),
            "flips_median_per_active_symbol": (round(np.median(counts), 2)
                                               if counts else 0.0),
            "flips_max_single_symbol": (max(counts) if counts else 0),
        },
        "coverage_counters": {
            "flips_raw_all_incl_pre_warmup": agg["flips_raw_all"],
            "flips_pre_warmup_not_counted": agg["flips_pre_warmup"],
            "flips_period_out_not_counted": agg["flips_period_out"],
            "flips_liquidity_rejected": agg["flips_liq_rejected"],
            "flips_evaluable_30bar_data_present": agg["flips_evaluable"],
            "flips_eval_missing_forward_data": agg["flips_eval_missing"],
        },
        "bar_coverage": {
            "bars_in_period_total": agg["bars_in_period"],
            "bars_in_period_mean_per_symbol": round(
                agg["bars_in_period"] / agg["n_loaded"], 1)
            if agg["n_loaded"] else 0.0,
        },
    }
    return out, all_flips


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(MANIFEST) as f:
        m = json.load(f)
    cells = m["cells"]

    def periods_for(cell_name):
        """(symbol, (ts, close, qv, p_start, p_end)) üreteci."""
        cell = cells[cell_name]
        if "symbols" in cell:
            syms = cell["symbols"]
        elif "per_symbol" in cell:
            syms = list(cell["per_symbol"].keys())
        else:
            # diagnostic_secondary_time: dev_core'un sembolleri,
            # holdout DÖNEMİyle (rol tanımı; manifest sembol listesini
            # tekrar taşımaz)
            syms = cells["dev_core"]["symbols"]
        for s in syms:
            loaded = load_symbol(s)
            if loaded is None:
                yield s, None
                continue
            ts, close, qv = loaded
            if cell_name == "secondary_sealed_519_post_split":
                ef = int(datetime.datetime.fromisoformat(
                    cell["per_symbol"][s]["evaluable_from_utc"]
                    .replace("Z", "+00:00")).timestamp() * 1000)
                p_start, p_end = ef, WINDOW_END_MS
            elif cell_name in ("dev_core", "diagnostic_secondary_symbol"):
                p_start, p_end = 0, DEV_END_MS
            else:   # primary / diagnostic_secondary_time
                p_start, p_end = HOLDOUT_START_MS, WINDOW_END_MS
            yield s, (ts, close, qv, p_start, p_end)

    result = {
        "date": "2026-12-07",
        "authority": "Talimat D §1 K2 — T1 dondurulmuş kural altında "
                     "count-only sinyal sayımı; T2/δ KULLANILMAZ",
        "signal_definition": {
            "layer": "H1 TSMom(180×4h) momentum işareti FLIP olayı "
                     "(h1_adapter.H1SignalEngine.end_bar/begin_bar "
                     "semantiği birebir)",
            "warmup_bars": WARMUP_BARS,
            "liquidity_gate": "önceki ≤30 geçerli günün medyan günlük "
                              "qv ≥ 5.000.000 USDT (≥7 gözlem; fail-closed)",
            "upper_bound_label": "beyin kalite/momentum-tükenmesi/vol/"
                                 "maliyet kapıları ve kapasite-2 DAHİL "
                                 "DEĞİL — gerçek aday/giriş sayısı "
                                 "buradan DÜŞÜKTÜR",
            "no_forward_read": "ileri FİYAT asla okunmaz; ileri ts yalnız "
                               "VARLIK kontrolü (değerlendirilebilirlik)",
        },
        "cells": {},
    }

    cell_specs = [
        ("dev_core", "geliştirme çekirdeği — keşif geçişi 1-2 hücresi"),
        ("primary_sealed_holdout",
         "NİHAİ doğrulama — birincil mühürlü (113); AYRI RAPORLANIR"),
        ("secondary_sealed_519_post_split",
         "ikincil mühürlü 519 kümesi (540 sembol); AYRI RAPORLANIR"),
        ("diagnostic_secondary_symbol",
         "DİAGNOSTİK (holdout sembol × dev dönem)"),
        ("diagnostic_secondary_time",
         "DİAGNOSTİK (dev sembol × holdout dönem)"),
    ]
    t1_inputs = {}
    for cname, role in cell_specs:
        cell = cells[cname]
        n_syms = cell.get("n_symbols", len(cell.get("per_symbol", {})))
        loaded = []
        n_missing = 0
        for s, pack in periods_for(cname):
            if pack is None:
                n_missing += 1
                continue
            loaded.append((s, pack))
        summary, _ = summarize_cell(
            cname, loaded, {"role": role, "n_symbols": n_syms})
        summary["n_missing_data"] = n_missing
        result["cells"][cname] = summary
        if cname == "primary_sealed_holdout":
            t1_inputs["primary_evaluable_signal_symbols"] = \
                summary["per_symbol"]["n_symbols_with_evaluable_flips"]
        if cname == "dev_core":
            t1_inputs["dev_core_bars_mean_per_symbol"] = \
                summary["bar_coverage"]["bars_in_period_mean_per_symbol"]

    # ---- T1 kontrolü (dondurulmuş formül; yalnız RAPOR — düzeltme
    #      operatör yazılı onayı ister) -----------------------------------
    prim = result["cells"]["primary_sealed_holdout"]
    t1_sym = t1_inputs["primary_evaluable_signal_symbols"]
    t1_bars = prim["bar_coverage"]["bars_in_period_mean_per_symbol"]
    dev_bars = t1_inputs["dev_core_bars_mean_per_symbol"]
    t1_trigger = (t1_sym < 10) or (t1_bars < 0.20 * dev_bars)
    result["t1_check"] = {
        "rule": "tetiklenir ⇔ (primary değerlendirilebilir sinyal taşıyan "
                "sembol sayısı < 10) VEYA (primary bar kapsamı < dev "
                "çekirdeği sembol-ortalamasının %20'si)",
        "primary_evaluable_signal_symbols": t1_sym,
        "primary_bars_mean_per_symbol": t1_bars,
        "dev_core_bars_mean_per_symbol": dev_bars,
        "t1_triggered": bool(t1_trigger),
        "action_if_triggered": "rapor — düzeltme YALNIZCA operatör yazılı "
                               "onayıyla, tek seferlik (t1_rule_frozen)",
        "note": "bar kapsımı dönem-uzunluğu farkını taşır (dev ~5.3y vs "
                "holdout ~1.8y) — kural bu haliyle donduruldu",
    }

    with open(args.out, "w") as f:
        json.dump(result, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
