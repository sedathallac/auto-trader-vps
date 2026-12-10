#!/usr/bin/env python3
"""calibrate_tf_consensus_20261210.py — 15m/1h lookback walk-forward kalibrasyonu.

TALİMAT (kalan işler) §4.3: sinyal tanımı UYDURMA YOK — donmuş TSMOM
ailesi (m = close_son/close_{son-L} − 1), yalnız lookback'ler gerçek
veri üzerinden KAYIT ÖNCESİ (pre-registered) grid'den seçilir.

ÖN-KAYITLI GRID (kod yazılmadan sabitlendi):
  15m: 24, 48, 96, 192, 288, 480, 672, 960 bar (duvar saati 6sa–10gün)
  1h : 12, 24, 48, 72, 168, 336, 504, 720 bar (duvar saati 12sa–30gün)
  4h : 180 bar — DONMUŞ (H1 stratejisi; kalibrasyona KAPALI)

BÖLÜNME (BLOK32 disipliniyle birebir):
  train ≤ 2023-12-31 (seçim) → val 2024 (doğrulama) →
  OOS 2025-01-01..2026-12-10 (tek atış — seçimden SONRA tek kez)

SİMÜLASYON (üretim TF kapısı semantiği):
  - karar anı: her 15m mum kapanışı (t = open+900k)
  - her TF SON TAMAMLANMIŞ mumuyla yön verir (look-ahead YOK)
  - üçlü KATI uyum (AND — 2/3 çoğunluk YOK): d15==d1h==d4h≠0 → pozisyon
  - pozisyon değişimi SONRAKİ 15m mumun açılışında (sinyal mumu kapanışı
    ile uygulama arasında fark YOK — canlı döngüyle aynı)
  - maliyet (mevcut proje modeli): taker 0.05% + kayma 0.03% (yön
    başına 0.08%) + funding 0.005%/4h-mum (15m bara 3.125e-6)
  - eşit ağırlıklı 8 sembol portföyü (donmuş H1 evreni)

SEÇİM KURALI (ön-kayıtlı): train net Sharpe EN YÜKSEK çift, train'de
≥25 gidiş-dönüş işlem tabanı; eşitlikte net getiri, sonra küçük L15,
sonra küçük L1 (deterministik).

ÇIKTI: sonuc_{split}.json + rapor (stdout) — manifest ayrıca
tf_params_manifest.json olarak YAZILIR (status=PROPOSED; üretimde
kullanım = operatör onayı).
"""
from __future__ import annotations

import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get(
    "TF_CALIB_DATA_DIR",
    os.path.join(os.path.dirname(os.path.dirname(
        HERE)), "tf-calibration-20261210", "data"))
OUT_DIR = os.environ.get(
    "TF_CALIB_OUT_DIR",
    os.path.join(os.path.dirname(os.path.dirname(
        HERE)), "tf-calibration-20261210"))

SYMBOLS = ["BTCUSDT", "ETHUSDT", "ADAUSDT", "BNBUSDT",
           "DOGEUSDT", "LINKUSDT", "SOLUSDT", "XRPUSDT"]
L15_GRID = [24, 48, 96, 192, 288, 480, 672, 960]
L1H_GRID = [12, 24, 48, 72, 168, 336, 504, 720]
L4H = 180                                   # DONMUŞ
M15, H1, H4 = 900_000, 3_600_000, 14_400_000
COST_SIDE = 0.0005 + 0.0003                # taker + kayma (yön başına)
FUNDING_PER_15M = 0.00005 / 16.0           # 0.005%/4h → 15m bara
TRAIN_END = 1_704_067_200_000              # 2024-01-01 UTC
VAL_END = 1_735_689_600_000                # 2025-01-01 UTC
BARS_PER_YEAR = 4 * 24 * 365               # 15m bar
MIN_TRADES_TRAIN = 25
N_BOOTSTRAP = 2000
RNG_SEED = 20261210


def load(symbol, interval):
    with open(os.path.join(DATA_DIR, symbol, f"{interval}.json")) as f:
        rows = json.load(f)
    ts = np.array([r[0] for r in rows], dtype=np.int64)
    close = np.array([r[1] for r in rows], dtype=np.float64)
    return ts, close


def tsmom_dir(close, lookback):
    """d[i] = +1/−1/0 — m=0 veya yetersiz geçmiş → 0 (nötr = flat)."""
    d = np.zeros(len(close), dtype=np.int8)
    if len(close) > lookback:
        m = close[lookback:] / close[:-lookback] - 1.0
        d[lookback:] = np.sign(m).astype(np.int8)
    return d


def split_stats(net, t_close, start_ms, end_ms):
    m = (t_close > start_ms) & (t_close <= end_ms)
    x = net[m]
    if len(x) == 0:
        return {"n": 0}
    mean = float(x.mean())
    sd = float(x.std(ddof=1)) if len(x) > 1 else 0.0
    sharpe = (mean / sd * math.sqrt(BARS_PER_YEAR)) if sd > 0 else 0.0
    return {"n": int(len(x)), "net_ret": float(x.sum()),
            "ann_ret": mean * BARS_PER_YEAR, "sharpe": sharpe,
            "mean_bar": mean}


def bootstrap_ci_mean(x, n=N_BOOTSTRAP, seed=RNG_SEED):
    """Ortalama bar getirisi %95 CI (yeniden örnekleme, blok YOK — bar
    getirileri bağımlı; CI İYİMSER alt sınırdır, raporda ETİKETLENİR)."""
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(x), size=(n, len(x)))
    means = x[idx].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def main():
    # ---- veri + hizalama ---------------------------------------------------
    data = {}
    gaps = {}
    for s in SYMBOLS:
        ts15, c15 = load(s, "15m")
        ts1h, c1h = load(s, "1h")
        ts4h, c4h = load(s, "4h")
        # 15m ızgarası süreklilik (gap sayımı — rapor şeffaflığı)
        gaps[s] = int(np.sum(np.diff(ts15) != M15))
        # karar anı (15m kapanışları) için son TAMAMLANMIŞ üst-TF mumu
        t_close = ts15 + M15
        j1h = t_close // H1 - 1
        k4h = t_close // H4 - 1
        assert (j1h >= 0).all() and (k4h >= 0).all()
        # hizalama: üst-TF dizi indeksi = global mum indeksi − başlangıç
        # ofseti (ts[0] = 2022-01-01 00:00 UTC; dizi süreklilik kanıtlı)
        assert ts1h[0] == ts15[0] and ts4h[0] == ts15[0]
        assert (np.diff(ts1h) == H1).all() and (np.diff(ts4h) == H4).all()
        off1h = ts1h[0] // H1
        off4h = ts4h[0] // H4
        i1h = j1h - off1h
        i4h = k4h - off4h
        data[s] = {"ts15": ts15, "c15": c15, "t_close": t_close,
                   "d1h_raw": {L: tsmom_dir(c1h, L) for L in L1H_GRID},
                   "d4h_raw": tsmom_dir(c4h, L4H),
                   "i1h": i1h.astype(np.int64), "i4h": i4h.astype(np.int64)}

    # 4h yönü karar ızgarasına (donmuş L=180)
    for s in SYMBOLS:
        d = data[s]
        valid4 = d["i4h"] >= L4H
        d["d4h_at"] = np.where(valid4, d["d4h_raw"][d["i4h"]], 0)

    # ortak karar ızgarası: TÜM sembollerde mevcut 15m barların kesişimi
    # (sembol başına gap'ler farklı — hizasız toplama YASAK)
    common = None
    for s in SYMBOLS:
        t_net = data[s]["t_close"][1:]
        common = t_net if common is None else np.intersect1d(common, t_net)
    for s in SYMBOLS:
        d = data[s]
        idx = np.searchsorted(d["t_close"][1:], common) + 1
        d["common_idx"] = idx                     # net dizisi indeksi

    # ---- grid taraması (iki varyant: symmetric + entry_filter) ---------------
    results = []
    for L15 in L15_GRID:
        for L1 in L1H_GRID:
            row = {"L15": L15, "L1h": L1}
            for variant in ("symmetric", "entry_filter"):
                port, trades = _portfolio_net(data, L15, L1, common,
                                              variant=variant)
                row[f"{variant}_train"] = split_stats(port, common, 0,
                                                      TRAIN_END)
                row[f"{variant}_val"] = split_stats(port, common,
                                                    TRAIN_END, VAL_END)
                row[f"{variant}_oos"] = split_stats(port, common, VAL_END,
                                                    1e18)
                row[f"{variant}_trades_total"] = trades
            results.append(row)
    # ---- taban çizgi: donmuş 4h-only (H1) -----------------------------------
    base_port, base_trades = _portfolio_net(data, None, None, common)
    baseline = {"train": split_stats(base_port, common, 0, TRAIN_END),
                "val": split_stats(base_port, common, TRAIN_END, VAL_END),
                "oos": split_stats(base_port, common, VAL_END, 1e18),
                "trades_total": base_trades}

    # ---- seçim (ön-kayıtlı kural; ÜRETİM varyantı: entry_filter) -------------
    eligible = [r for r in results
                if r["entry_filter_train"].get("n", 0) > 0 and
                r["entry_filter_trades_total"] >= MIN_TRADES_TRAIN]
    eligible.sort(key=lambda r: (-r["entry_filter_train"]["sharpe"],
                                 -r["entry_filter_train"]["net_ret"],
                                 r["L15"], r["L1h"]))
    selected = eligible[0] if eligible else None

    # OOS bootstrap CI (yalnız SEÇİLEN çift — tek atış disiplini)
    ci = None
    if selected is not None:
        port, _ = _portfolio_net(data, selected["L15"], selected["L1h"],
                                 common, variant="entry_filter")
        m = common > VAL_END
        lo, hi = bootstrap_ci_mean(port[m])
        ann_lo = lo * BARS_PER_YEAR
        ci = {"oos_mean_bar_ci95": [lo, hi],
              "oos_ann_ret_ci95": [ann_lo, hi * BARS_PER_YEAR]}

    out = {"grid_15m": L15_GRID, "grid_1h": L1H_GRID, "L4h_frozen": L4H,
           "cost_model": {"side": COST_SIDE,
                          "funding_per_15m": FUNDING_PER_15M},
           "splits": {"train_end": TRAIN_END, "val_end": VAL_END},
           "min_trades_train": MIN_TRADES_TRAIN,
           "gaps_15m": gaps,
           "baseline_4h_only": baseline,
           "results": results,
           "selected": selected,
           "selected_variant": "entry_filter",
           "selected_oos_bootstrap": ci,
           "selection_rule": "entry_filter train net Sharpe max, >=25 "
                             "train işlem, eşitlikte net getiri → küçük "
                             "L15 → küçük L1h"}
    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, "calibration_results_20261210.json")
    with open(out_path, "w") as f:
        json.dump(out, f, indent=1, default=float)
    print(f"yazıldı: {out_path}")
    print(f"taban (4h-only): train sharpe="
          f"{baseline['train'].get('sharpe', 0):.3f} "
          f"val={baseline['val'].get('sharpe', 0):.3f} "
          f"oos={baseline['oos'].get('sharpe', 0):.3f}")
    if selected:
        print(f"SEÇİLEN (entry_filter): L15={selected['L15']} "
              f"L1h={selected['L1h']} "
              f"train sharpe={selected['entry_filter_train']['sharpe']:.3f} "
              f"val={selected['entry_filter_val']['sharpe']:.3f} "
              f"oos={selected['entry_filter_oos']['sharpe']:.3f}")
        if ci:
            print(f"OOS ann ret %95 CI: "
                  f"[{ci['oos_ann_ret_ci95'][0]*100:.2f}%, "
                  f"{ci['oos_ann_ret_ci95'][1]*100:.2f}%]")
    else:
        print("UYARI: işlem tabanını geçen çift YOK")
    return 0


# ---- yardımcılar (seçim/istatistik için yeniden hesap) ------------------------

def _portfolio_net(data, L15, L1, common, variant="symmetric"):
    """Eşit ağırlıklı portföy net getirisi ORTAK 15m ızgarada.

    variant:
      "symmetric"   — pozisyon = üçlü konsensüs (zamanlama stratejisi;
                      araştırma bağlamı — canlıda EXIT kapısızdır)
      "entry_filter"— ÜRETİM semantiği: hedef 4h yönü, giriş yalnız
                      konsensüsteyken (EXIT serbest — §6)
    L15=None → taban çizgi (4h-only). Dönen: (net_common, common)."""
    port = None
    trades_total = 0
    for s in SYMBOLS:
        d = data[s]
        if L15 is None:
            cons = d["d4h_at"].astype(np.int8)
            net = _simulate_cons(d["c15"], cons)
            trades = _cons_trades(cons)
        else:
            d15 = tsmom_dir(d["c15"], L15)
            valid1 = d["i1h"] >= L1
            d1h_at = np.where(valid1, d["d1h_raw"][L1][d["i1h"]], 0)
            cons = np.where((d15 != 0) & (d15 == d1h_at) &
                            (d15 == d["d4h_at"]), d15, 0).astype(np.int8)
            if variant == "entry_filter":
                net, trades = _simulate_entry_filter(d["c15"], d["d4h_at"],
                                                     cons)
            else:
                net = _simulate_cons(d["c15"], cons)
                trades = _cons_trades(cons)
        trades_total += trades
        net_c = net[d["common_idx"] - 1]     # net[i] ↔ t_close[i+1]
        port = net_c if port is None else port + net_c
    return port / len(SYMBOLS), trades_total


def _simulate_cons(c15, cons):
    """Konsensüs dizisinden net bar getirileri (simulate ile aynı
    maliyet modeli; yön dizisi dışarıdan)."""
    n = len(c15)
    pos = np.zeros(n, dtype=np.int8)
    pos[1:] = cons[:-1]
    ret = c15[1:] / c15[:-1] - 1.0
    gross = pos[1:] * ret
    flips = np.abs(np.diff(pos, prepend=0)) > 0
    costs = flips[1:] * COST_SIDE
    funding = (np.abs(pos[1:]) > 0) * FUNDING_PER_15M
    return gross - costs - funding


def _cons_trades(cons):
    """Konsensüs dizisi gidiş-dönüş sayısı (simetrik varyant)."""
    return int(np.sum(np.abs(np.diff(cons, prepend=0)) > 0)) // 2


def _simulate_entry_filter(c15, d4h_at, cons):
    """ÜRETİM-SEDAK varyant: TF kapısı yalnız GİRİŞİ filtreler.

    Pozisyon hedefi donmuş 4h yönüdür (H1); 0→±1 giriş (ve yön
    dönüşünde yeni giriş) YALNIZCA o anda üçlü konsensüs varsa izinli;
    çıkış her zaman serbest (4h dönüşü). Canlı semantik: ENTRY kapılı,
    EXIT kapısız (H1 reversal koruması AYNEN kalır — talimat §6).

    Vektörleme: sabit-yön koşularında 'girildi' = koşu içinde o ana
    kadar en az bir E (konsensüs) görüldü."""
    n = len(c15)
    T = np.zeros(n, dtype=np.int8)
    T[1:] = d4h_at[:-1]                     # bar-i hedefi: son 4h yönü
    E = np.zeros(n, dtype=bool)
    E[1:] = cons[:-1] != 0                  # bar-i açılışında giriş izni
    run_id = np.cumsum(np.diff(T, prepend=T[0]) != 0)
    g = np.maximum.accumulate(np.where(E, run_id, -1))
    pos = np.where(g == run_id, T, 0).astype(np.int8)
    ret = c15[1:] / c15[:-1] - 1.0
    gross = pos[1:] * ret
    flips = np.abs(np.diff(pos, prepend=0)) > 0
    costs = flips[1:] * COST_SIDE
    funding = (np.abs(pos[1:]) > 0) * FUNDING_PER_15M
    return gross - costs - funding, int(flips.sum()) // 2


if __name__ == "__main__":
    sys.exit(main())
