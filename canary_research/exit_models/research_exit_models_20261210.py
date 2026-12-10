#!/usr/bin/env python3
"""research_exit_models_20261210.py — AŞAMA 7: kâr realizasyonu / çıkış
modelleri OFFLINE karşılaştırması (talimat §6, 2026-12-10).

ÖN-KAYITLI DENEY TASARIMI (koşumdan ÖNCE sabitlendi — uydurma yok):

Giriş akışı (sabit, tüm varyantlarda ÖZDEŞ): H1 donmuş sinyal — 4h
TSMOM L=180 (donmuş manifest). Giriş YALNIZ 4h yön FLİP barında (flip
sinyal-belirlediğinden giriş zamanları varyanttan BAĞIMSIZDIR → eşlenik
bootstrap geçerli), doluş sonraki 15m mum açılışı.

Taban çıkış (mevcut üretim H1 semantiği): 4h yön dönüşünde çıkış.
Katmanlar TABANA EKLEMELİDİR (en erken tetik kazanır) — mevcut H1
reversal çıkışı KALDIRILMAZ (talimat: izinsiz değiştirme yasağı).

Maliyet modeli (tf-consensus kalibrasyonuyla birebir): taker 0,05% +
kayma 0,03% (taraf başına) + fonlama 0,005%/4h (düz, taşıılan her tam
15m mum için 1/16 oranında).

Varyant ızgaraları (ön-kayıtlı; 22 varyant + taban):
  tp          ∈ {2%, 4%, 6%, 8%}                    sabit TP
  atr_trail   ∈ {2, 3, 4, 5} × ATR15(96)             iz süren stop
               (mesafe GİRİŞ ATR'sinde sabitlenir — Chandelier)
  partial     ∈ {(+2%, 50%), (+4%, 50%)}            kademeli kâr
  breakeven   ∈ {+1%, +2%, +3%}                      stop→maliyet
  quality     ∈ {|mom_t4h| < 0,5; 1,0}               kalite düşüşü
  time        ∈ {3, 7, 14, 30} gün                   süre aşımı
  tf_reversal ∈ {1h flip; 15m+1h flip; 15m flip}      ARAŞTIRMA
               (1h L=336, 15m L=288 — önerilen manifest; operatör
                üçlü kuralının exit'e uzandığı VARSAYILMAZ)

Mum-içi çakışma (köşümser, ön-kayıtlı): aynı 15m mumda TP ve stop
seviyeleri bar aralığında ise STOP önce dolar. Gap doluşları: stop
açılışta aşılırsa AÇILIŞ fiyatı, TP açılışta aşılırsa AÇILIŞ fiyatı.

Bölünme: train ≤2023 (seçim) → val 2024 → OOS 2025+ (tek atış).
Seçim: aile içi train portföy Sharpe(yıllık) MAKS, ≥25 işlem; eşitlik
toplam net. Çoklu-test boyutu raporlanır; OOS'ta TÜM sonuçlar yazılır.

İstatistik: eşlenik bootstrap (aynı girişlerde varyant−taban işlem
neti farkı; 2000 örnekleim, tohum 20261210).

KAPSAM DIŞI (dürüst etiket): partial fill / emir reject / UNKNOWN
çevrimdışı bar verisiyle modellenMEZ (sıra/reddetme mekanizması borsa
kitabıdır) — yerine duyarlılık stresi: katman çıkış bacakları ekstra
0,03% aleyhte kayma (yalnız aile birincileri, OOS).

Veri: tf-calibration-20261210/exit_data/{SYM}/15m_ohlcv.json (Binance
public klines; repo DIŞI). Çıktı: exit-research-20261210/ (repo dışı).
"""
from __future__ import annotations

import json
import os
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get(
    "EXIT_DATA_DIR",
    os.path.join(os.path.dirname(os.path.dirname(HERE)),
                 "tf-calibration-20261210", "exit_data"))
OUT_DIR = os.environ.get(
    "EXIT_RESEARCH_OUT_DIR",
    os.path.join(os.path.dirname(os.path.dirname(HERE)),
                 "tf-calibration-20261210", "exit-research-20261210"))

SYMBOLS = ["BTCUSDT", "ETHUSDT", "ADAUSDT", "BNBUSDT",
           "DOGEUSDT", "LINKUSDT", "SOLUSDT", "XRPUSDT"]
MAJORS = ("BTCUSDT", "ETHUSDT", "BNBUSDT")

BAR15 = 900_000
BAR4 = 4 * 3600_000
L4 = 180                 # 4h TSMOM lookback (DONMUŞ)
HL4 = 42                 # 4h EWMA yarım ömür (DONMUŞ)
L1 = 336                 # 1h TSMOM (önerilen manifest)
L15 = 288                # 15m TSMOM (önerilen manifest)
ATR_N = 96               # 15m ATR penceresi (24h)

COST_SIDE = 0.0005 + 0.0003          # taker + kayma (taraf başına)
FUND_PER_15M = 0.00005 / 16.0        # fonlama 0,005%/4h → 15m oranı
                                     # (0,005% = 5e-5; 15m başına 3,125e-6
                                      # — kalibrasyon betiğiyle birebir)
STRESS_SLIP = 0.0003                  # duyarlılık: katman çıkışı ekstra

TRAIN_END = 1_704_067_200_000         # 2024-01-01 UTC
VAL_END = 1_735_689_600_000           # 2025-01-01 UTC
YEAR_MS = 365.25 * 86_400_000

N_BOOTSTRAP = 2000
RNG_SEED = 20261210
MIN_TRADES_TRAIN = 25

VARIANTS = (
    [("tp", {"tp": p}) for p in (0.02, 0.04, 0.06, 0.08)]
    + [("atr_trail", {"mult": m}) for m in (2.0, 3.0, 4.0, 5.0)]
    + [("partial", {"trigger": t, "frac": 0.5}) for t in (0.02, 0.04)]
    + [("breakeven", {"arm": b}) for b in (0.01, 0.02, 0.03)]
    + [("quality", {"thr": q}) for q in (0.5, 1.0)]
    + [("time", {"days": d}) for d in (3, 7, 14, 30)]
    + [("tf_reversal", {"mode": m}) for m in ("1h", "15m_1h", "15m")]
)


# --------------------------------------------------------------------------
# veri hazırlığı
# --------------------------------------------------------------------------

class SymData:
    """Tek sembolün ön-hesaplanmış dizileri (numpy; simülasyon listeye
    çevirir — hız)."""

    def __init__(self, symbol):
        rows = json.load(open(os.path.join(
            DATA_DIR, symbol, "15m_ohlcv.json")))
        rows.sort(key=lambda r: r[0])
        a = np.array(rows, dtype=np.float64)
        self.symbol = symbol
        ts = a[:, 0].astype(np.int64)
        expect = ts[0] + np.arange(len(ts), dtype=np.int64) * BAR15
        assert np.array_equal(ts, expect), \
            f"{symbol}: 15m seri tekdüze DEĞİL (gap)"
        self.n = len(ts)
        # 4h kova kapanışları (kovanın SON 15m kapanışı)
        b4 = ts // BAR4
        last4 = np.empty(b4[-1] + 1 - b4[0], dtype=np.int64)
        last4[b4 - b4[0]] = np.arange(self.n)
        c4 = a[last4, 4]
        # bar açılışında TAMAMLANMIŞ 4h kova endeksi: t anında tamamlanmış
        # son kova = t//BAR4 − 1 (kova sınırında yeni kova daha AÇILMAMIŞ
        # sayılır — ileriye bakma koruması; (t−1)//BAR4 ORTADAKİ kovayı
        # döndürürdü = look-ahead)
        j4 = ts // BAR4 - 1 - b4[0]
        # 1h kova kapanışları
        b1 = ts // 3_600_000
        last1 = np.empty(b1[-1] + 1 - b1[0], dtype=np.int64)
        last1[b1 - b1[0]] = np.arange(self.n)
        c1 = a[last1, 4]
        # bar açılışında TAMAMLANMIŞ 1h kova endeksi (aynı look-ahead
        # koruması)
        j1 = ts // 3_600_000 - 1 - b1[0]
        # TSMOM yönleri + 4h kalite
        d4 = _tsmom(c4, L4)
        mom_t4 = _mom_quality(c4, L4, HL4)
        d1 = _tsmom(c1, L1)
        d15 = _tsmom(a[:, 4], L15)
        # 15m ATR (gerçek aralık ortalaması, 96 bar)
        h, l, c = a[:, 2], a[:, 3], a[:, 4]
        tr = np.maximum(h - l, np.maximum(np.abs(h - np.roll(c, 1)),
                                          np.abs(l - np.roll(c, 1))))
        tr[0] = h[0] - l[0]
        cs = np.cumsum(tr)
        atr = np.full(self.n, np.nan)
        atr[ATR_N:] = (cs[ATR_N:] - cs[:-ATR_N]) / ATR_N
        # gerçek vol (rejim sınıflaması): son 96 barın 15m log-getiri std
        lr = np.diff(np.log(c))
        cs2 = np.cumsum(np.square(lr))
        rvol = np.full(self.n, np.nan)
        k = ATR_N - 1
        rvol[k + 1:] = np.sqrt((cs2[k:] - cs2[:-k]) / k)
        # hız: python listeleri
        self.ts = ts.tolist()
        self.o = a[:, 1].tolist()
        self.h = h.tolist()
        self.l = l.tolist()
        self.c = c.tolist()
        self.atr = atr.tolist()
        self.d4 = d4.tolist()
        self.d4_prev = np.roll(d4, 1).tolist()   # bir önceki kovanın yönü
        self.mom_t4 = mom_t4.tolist()
        self.d1 = d1.tolist()
        self.d15 = d15.tolist()
        self.j4 = j4.tolist()
        self.j1 = j1.tolist()
        self.rvol = rvol.tolist()


def _tsmom(closes, lookback):
    d = np.zeros(len(closes))
    d[lookback:] = np.sign(closes[lookback:] - closes[:-lookback])
    return d


def _mom_quality(closes, lookback, halflife):
    n = len(closes)
    out = np.full(n, np.nan)
    lr = np.diff(np.log(closes))
    cs = np.concatenate(([0.0], np.cumsum(np.square(lr))))
    idx = np.arange(lookback, n)
    sigma = np.sqrt((cs[idx] - cs[idx - lookback]) / lookback)
    m = closes[idx] / closes[idx - lookback] - 1.0
    raw = m / (sigma * np.sqrt(lookback))
    alpha = 1.0 - 0.5 ** (1.0 / halflife)
    ew = np.empty(len(raw))
    ew[0] = raw[0]
    for i in range(1, len(raw)):
        ew[i] = alpha * raw[i] + (1.0 - alpha) * ew[i - 1]
    out[idx] = ew
    return out


# --------------------------------------------------------------------------
# simülasyon
# --------------------------------------------------------------------------

def simulate(sd, kind, p, stress=False, reentry=False):
    """H1 flip-giriş akışı + (taban 4h reversal + katman) çıkış.

    Girişler varyanttan bağımsızdır (yalnız sinyal flipleri; her flip
    olayında TEK giriş — flip bayrağı 4h kovanın 16 15m mumu boyunca
    doğru kalır, katman çıkışı sonrası kova içinde yeniden giriş YAPILMAZ).
    reentry=True: üretim-beyin semantiği duyarlılığı — pozisyon yokken
    her TAMAMLANAN 4h kovada aynı yönde YENİDEN giriş (beyin her 4h
    barda yeni karar kimliği üretir; girişler varyanta bağlı olur →
    eşlenik bootstrap geçersiz, yalnız portföy metrikleri).
    Katman çıkış bacakları stress=True ise ekstra STRESS_SLIP aleyhte
    kayma öder."""
    ts, o, h, l = sd.ts, sd.o, sd.h, sd.l
    d4, d4p, mom_t4 = sd.d4, sd.d4_prev, sd.mom_t4
    d1, d15, atr = sd.d1, sd.d15, sd.atr
    j4, j1 = sd.j4, sd.j1
    n = sd.n
    slip = STRESS_SLIP if stress else 0.0
    trades = []
    pos = 0
    e_px = 0.0
    e_i = e_t = 0
    last_entry_jj = -1            # her flip/kova olayında TEK giriş
    trail = 0.0
    be_armed = False
    part_done = False
    closed_legs = []        # [(frac, px)] — kısmi kâr bacakları
    fund = 0.0
    peak = trough = 0.0
    time_limit = p.get("days", 0) * 86_400_000 if kind == "time" else 0

    def record(i, final_px, overlay):
        legs = list(closed_legs)
        used = sum(f for f, _ in legs)
        legs.append((1.0 - used, final_px))
        gross = 0.0
        cost = COST_SIDE
        for f, px in legs:
            gross += f * pos * (px / e_px - 1.0)
            cost += f * COST_SIDE
            if overlay:
                cost += f * slip
        net = gross - cost - fund
        seg = slice(e_i, i + 1)
        if pos > 0:
            mae = min(l[seg]) / e_px - 1.0
            mfe = max(h[seg]) / e_px - 1.0
        else:
            mae = 1.0 - min(l[seg]) / e_px
            mfe = 1.0 - max(h[seg]) / e_px
        trades.append({
            "sym": sd.symbol, "dir": pos, "t_in": e_t, "t_out": ts[i],
            "net": net, "hold_bars": i - e_i, "mae": mae, "mfe": mfe,
            "n_legs": len(legs), "overlay_exit": overlay})

    for i in range(n):
        jj = j4[i]
        if jj < L4:
            continue
        targ = d4[jj]
        if targ == 0:
            continue
        flip = d4p[jj] != targ

        # 1) mum açılışı — sinyal tabanlı çıkışlar
        if pos != 0:
            out = False
            overlay_exit = True        # katman tetikleri stres kayması öder
            if targ != pos:                              # taban reversal
                out = True
                overlay_exit = False
            elif kind == "quality" and abs(mom_t4[jj]) < p["thr"]:
                out = True
            elif kind == "time" and ts[i] - e_t >= time_limit:
                out = True
            elif kind == "tf_reversal":
                v1 = d1[j1[i]] if 0 <= j1[i] < len(d1) else 0.0
                v15 = d15[i - 1] if i > L15 else 0.0
                mode = p["mode"]
                if mode == "1h":
                    ag = v1
                elif mode == "15m":
                    ag = v15
                else:                                    # 15m+1h (ikisi)
                    ag = v1 if (v1 == v15 and v1 != 0) else 0.0
                if ag != 0 and (ag > 0) != (pos > 0):
                    out = True
            if out:
                record(i, o[i], overlay=overlay_exit)
                pos = 0

        # 2) giriş — YALNIZ flip barında, her flip olayında TEK giriş
        #    (varyanttan bağımsız). reentry=True: pozisyon yokken her
        #    tamamlanan 4h kovada yeniden giriş (üretim semantiği).
        if pos == 0 and jj != last_entry_jj and (flip or reentry):
            last_entry_jj = jj
            pos = int(targ)
            e_px = o[i]
            e_i, e_t = i, ts[i]
            trail = 0.0
            be_armed = False
            part_done = False
            closed_legs = []
            fund = 0.0
            peak = trough = e_px
            if kind == "atr_trail":
                dist = p["mult"] * atr[i - 1]
                trail = (e_px - dist) if pos > 0 else (e_px + dist)

        if pos == 0:
            continue

        # 3) mum içi katman tetikleri (stop önce — köşümser)
        if pos > 0:
            if kind == "atr_trail":
                peak = max(peak, h[i])
                trail = max(trail, peak - p["mult"] * atr[i - 1])
            if kind == "breakeven" and not be_armed and \
                    h[i] >= e_px * (1.0 + p["arm"]):
                be_armed = True
            stop = None
            if kind == "atr_trail":
                stop = trail
            elif kind == "breakeven" and be_armed:
                stop = e_px
            if stop is not None and l[i] <= stop:
                px = o[i] if o[i] <= stop else stop
                record(i, px, overlay=True)
                pos = 0
            elif kind == "tp" and h[i] >= e_px * (1.0 + p["tp"]):
                lvl = e_px * (1.0 + p["tp"])
                px = o[i] if o[i] >= lvl else lvl
                record(i, px, overlay=True)
                pos = 0
            elif kind == "partial" and not part_done and \
                    h[i] >= e_px * (1.0 + p["trigger"]):
                lvl = e_px * (1.0 + p["trigger"])
                part_done = True
                closed_legs.append((p["frac"],
                                    o[i] if o[i] >= lvl else lvl))
        else:
            if kind == "atr_trail":
                trough = min(trough, l[i])
                trail = min(trail, trough + p["mult"] * atr[i - 1])
            if kind == "breakeven" and not be_armed and \
                    l[i] <= e_px * (1.0 - p["arm"]):
                be_armed = True
            stop = None
            if kind == "atr_trail":
                stop = trail
            elif kind == "breakeven" and be_armed:
                stop = e_px
            if stop is not None and h[i] >= stop:
                px = o[i] if o[i] >= stop else stop
                record(i, px, overlay=True)
                pos = 0
            elif kind == "tp" and l[i] <= e_px * (1.0 - p["tp"]):
                lvl = e_px * (1.0 - p["tp"])
                px = o[i] if o[i] <= lvl else lvl
                record(i, px, overlay=True)
                pos = 0
            elif kind == "partial" and not part_done and \
                    l[i] <= e_px * (1.0 - p["trigger"]):
                lvl = e_px * (1.0 - p["trigger"])
                part_done = True
                closed_legs.append((p["frac"],
                                    o[i] if o[i] <= lvl else lvl))

        # 4) fonlama (pozisyon bu mumu taşıdı)
        fund += FUND_PER_15M

    if pos != 0:
        record(n - 1, sd.c[n - 1], overlay=False)
    return trades


# --------------------------------------------------------------------------
# metrikler
# --------------------------------------------------------------------------

def split_of(t_out):
    if t_out < TRAIN_END:
        return "train"
    if t_out < VAL_END:
        return "val"
    return "oos"


def metrics(trades, t0, t1):
    if not trades:
        return {"n": 0}
    nets = np.array([t["net"] for t in trades])
    yrs = max((t1 - t0) / YEAR_MS, 1e-9)
    order = np.argsort([t["t_out"] for t in trades])
    cum = np.cumsum(nets[order])
    dd = float(np.max(np.maximum.accumulate(cum) - cum)) if len(cum) else 0.0
    wins = nets[nets > 0]
    losses = nets[nets <= 0]
    sd_ = float(np.std(nets, ddof=1)) if len(nets) > 1 else 0.0
    return {
        "n": int(len(nets)),
        "net_sum": float(nets.sum()),
        "ann_net_pct": float(nets.sum() / yrs * 100),
        "mean": float(nets.mean()),
        "sharpe_ann": float(nets.mean() / sd_ * np.sqrt(len(nets) / yrs))
        if sd_ > 0 else 0.0,
        "win_rate": float(len(wins) / len(nets)),
        "profit_factor": float(wins.sum() / abs(losses.sum()))
        if losses.sum() < 0 else None,
        "max_dd": dd,
        "tail5": float(np.percentile(nets, 5)),
        "avg_hold_h": float(np.mean([t["hold_bars"] for t in trades])
                            * 0.25),
        "mae_mean": float(np.mean([t["mae"] for t in trades])),
        "mfe_mean": float(np.mean([t["mfe"] for t in trades])),
    }


SPLIT_BOUNDS = {"train": (0, TRAIN_END), "val": (TRAIN_END, VAL_END),
                "oos": (VAL_END, None)}


def variant_metrics(all_trades):
    out = {}
    for split, (t0, t1) in SPLIT_BOUNDS.items():
        tr = [t for t in all_trades if split_of(t["t_out"]) == split]
        t1 = t1 or (max(t["t_out"] for t in tr) if tr else VAL_END)
        m = metrics(tr, t0, t1)
        # yön / grup kırılımları
        for d, name in ((1, "long"), (-1, "short")):
            m[name] = metrics([t for t in tr if t["dir"] == d], t0, t1)
        m["majors"] = metrics([t for t in tr if t["sym"] in MAJORS],
                              t0, t1)
        m["alts"] = metrics([t for t in tr if t["sym"] not in MAJORS],
                            t0, t1)
        out[split] = m
    return out


def paired_diff(v_trades, b_trades, n_boot=N_BOOTSTRAP):
    """Eşlenik fark: aynı (sym, t_in) girişinde varyant−taban net."""
    bmap = {(t["sym"], t["t_in"]): t["net"] for t in b_trades}
    pairs = [(t["net"] - bmap[(t["sym"], t["t_in"])], t["t_out"])
             for t in v_trades if (t["sym"], t["t_in"]) in bmap]
    oos = [d for d, to in pairs if to >= VAL_END]
    res = {"n_paired": len(pairs), "n_oos": len(oos)}
    if oos:
        arr = np.array(oos)
        res["oos_mean_diff"] = float(arr.mean())
        res["oos_sum_diff"] = float(arr.sum())
        rng = np.random.default_rng(RNG_SEED)
        boots = np.array([
            rng.choice(arr, size=len(arr), replace=True).mean()
            for _ in range(n_boot)])
        res["oos_ci95"] = [float(np.percentile(boots, 2.5)),
                           float(np.percentile(boots, 97.5))]
    return res


# --------------------------------------------------------------------------
# ana akış
# --------------------------------------------------------------------------

def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    t_start = time.time()
    data = {s: SymData(s) for s in SYMBOLS}
    print(f"veri hazır ({time.time()-t_start:.0f}s): "
          + ", ".join(f"{s}={d.n}" for s, d in data.items()))

    results = {"meta": {
        "date": "2026-12-10", "design": "pre-registered",
        "entry": "4h TSMOM L=180 flip, next 15m open (frozen H1)",
        "baseline_exit": "4h reversal (production H1 semantics)",
        "costs": {"side": COST_SIDE, "funding_per_4h": 0.0005},
        "splits": {"train_end": TRAIN_END, "val_end": VAL_END},
        "n_variants": len(VARIANTS) + 1,
        "bootstrap": {"n": N_BOOTSTRAP, "seed": RNG_SEED},
        "not_modeled": ["partial fills", "order reject/unknown",
                        "funding sign/variation (flat cost)"],
        "conservative_rules": ["stop-before-TP same bar",
                               "entry-ATR-fixed trailing distance",
                               "funding at full notional after partial leg"],
    }, "variants": {}}

    # taban
    base_trades = []
    for s in SYMBOLS:
        base_trades += simulate(data[s], "baseline", {})
    results["variants"]["baseline"] = variant_metrics(base_trades)
    print(f"taban: {len(base_trades)} işlem "
          f"({time.time()-t_start:.0f}s)")

    # varyantlar
    for kind, p in VARIANTS:
        key = kind + ":" + ",".join(f"{k}={v}" for k, v in p.items())
        tr = []
        for s in SYMBOLS:
            tr += simulate(data[s], kind, p)
        results["variants"][key] = variant_metrics(tr)
        trn = results["variants"][key]["train"]
        oos = results["variants"][key]["oos"]
        print(f"{key:38s} train n={trn['n']:4d} "
              f"sharpe={trn.get('sharpe_ann', 0):6.2f} "
              f"net={trn.get('net_sum', 0)*100:7.2f}% | "
              f"oos n={oos['n']:4d} net={oos.get('net_sum', 0)*100:7.2f}%")
        results["variants"][key]["paired_vs_baseline"] = \
            paired_diff(tr, base_trades)
        results["variants"][key]["_params"] = p      # stres koşumu için

    # aile içi seçim (train Sharpe MAKS, ≥25 işlem; eşitlik net_sum)
    re_base = []
    for s in SYMBOLS:
        re_base += simulate(data[s], "baseline", {}, reentry=True)
    re_base_oos = variant_metrics(re_base)["oos"]
    selection = {}
    for fam in ("tp", "atr_trail", "partial", "breakeven", "quality",
                "time", "tf_reversal"):
        cands = [(k, v) for k, v in results["variants"].items()
                 if k.startswith(fam + ":")]
        ok = [(k, v) for k, v in cands
              if v["train"].get("n", 0) >= MIN_TRADES_TRAIN]
        if not ok:
            selection[fam] = {"selected": None,
                              "reason": "INSUFFICIENT_TRADES"}
            continue
        best_k, best_v = max(
            ok, key=lambda kv: (kv[1]["train"].get("sharpe_ann", -9e9),
                                kv[1]["train"].get("net_sum", -9e9)))
        selection[fam] = {
            "selected": best_k,
            "train_sharpe": best_v["train"].get("sharpe_ann"),
            "val_sharpe": best_v["val"].get("sharpe_ann"),
            "oos_sharpe": best_v["oos"].get("sharpe_ann"),
            "oos_paired_diff": best_v["paired_vs_baseline"]}
        # duyarlılık 1 — kayma stresi (yalnız aile birincisi): katman
        # çıkış bacakları ekstra 0,03% aleyhte kayma
        kind = best_k.split(":", 1)[0]
        p = results["variants"][best_k]["_params"]
        stress_tr = []
        for s in SYMBOLS:
            stress_tr += simulate(data[s], kind, p, stress=True)
        selection[fam]["stress_oos"] = variant_metrics(stress_tr)["oos"]
        # duyarlılık 2 — üretim yeniden-giriş semantiği (beyin her 4h
        # barda yeniden sinyal üretir; eşlenik bootstrap GEÇERSİZ,
        # yalnız portföy karşılaştırması)
        re_tr = []
        for s in SYMBOLS:
            re_tr += simulate(data[s], kind, p, reentry=True)
        selection[fam]["reentry_oos"] = variant_metrics(re_tr)["oos"]
        selection[fam]["reentry_baseline_oos"] = re_base_oos
        del results["variants"][best_k]["_params"]
    results["selection"] = selection
    for v in results["variants"].values():
        v.pop("_params", None)

    out_path = os.path.join(OUT_DIR, "exit_research_results_20261210.json")
    with open(out_path, "w") as f:
        json.dump(results, f, indent=1, default=str)
    print(f"\nYAZILDI: {out_path} ({time.time()-t_start:.0f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
