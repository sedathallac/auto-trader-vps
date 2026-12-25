#!/usr/bin/env python3
"""hyp031_stop_analysis_20261225.py — HYP-031 geliştirme turu (F1/F3/F5)
sayısal analiz aracı. SALT-OKUNUR: yalnız brain.db'yi mode=ro açar, ağ YOK,
yazma YOK.

Üretir:
  F1 — haftalık ölçekli stop (12.96×σ_4h) + %50 tavan + notional tabanı
       altında aday dağılımı; Brownian bariyer-temas olasılığı (sıfır
       drift): P = 2·(1−Φ(barrier/σ_hafta)), σ_hafta = σ_4h·√42.
  F3 — risk bütçesi seçenekleri (5/10/20/50 USDT) tablosu: notional ×
       stop × beklenen 164 bps/hafta → brüt getiri, bariyer maliyeti EV.
  F5 — spread/maliyet dağılımı: canlı maliyet modeli bileşenleri
       (2×(0.05 + max(0.03, spread/2)) + 0.21) vs prereg 20 bps.

Kullanım:
  python3 tools/hyp031_stop_analysis_20261225.py --db /path/brain.db
"""
import argparse
import json
import math
import sqlite3
import statistics as st

# canary_brain sabitleri (maliyet modeliyle BİREBİR aynı olmalı)
TAKER_FEE_PCT = 0.05
SLIPPAGE_FLOOR_PCT = 0.03
FUNDING_FLOOR_PER_BAR = 0.005
HOLD_BARS = 42.0                    # HOLD_H=168h = 42×4h bar
PREREG_FEE_BPS = 20.0
EXPECTED_WEEKLY_BPS = 164.4         # prereg keşif beklentisi (EXPLORATORY)
STOP_SIGMA_MULT = 12.96             # 2×√42 (haftalık ufka ölçekli)
MAX_STOP_PCT = 50.0
MIN_NOTIONAL = 6.25
MAX_POSITION_NET_LOSS = 5.0
MAX_CANARY_NET_LOSS = 10.0
MAX_POSITION_NOTIONAL = 100.0
SQRT_42 = math.sqrt(42.0)


def _phi(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def barrier_hit_prob(barrier_pct, sigma_4h_pct):
    """Haftalık bariyer (stop) temas olasılığı — sıfır-drift Brownian
    yaklaşımı: 2·(1−Φ(barrier/σ_hafta)). Momentum drift'i ihmal edilir
    (drift 164 bps/hafta, σ_hafta'nın yanında küçük — projeksiyon)."""
    if sigma_4h_pct <= 0:
        return 0.0
    ratio = barrier_pct / (sigma_4h_pct * SQRT_42)
    return min(1.0, 2.0 * (1.0 - _phi(ratio)))


def load_candidates(db_path):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cid = con.execute("SELECT MAX(cycle_id) FROM brain_cycles").fetchone()[0]
        rows = con.execute(
            "SELECT record_json FROM prediction_records WHERE cycle_id=?",
            (cid,)).fetchall()
    finally:
        con.close()
    recs = [json.loads(r[0]) for r in rows]
    cands = [r for r in recs if r.get("decision") == "CANDIDATE"]
    return cid, recs, cands


def f1(cid, cands):
    print(f"=== F1 — stop ölçeklemesi (cycle {cid}, aday n={len(cands)}) ===")
    rows = []
    for r in cands:
        sig = r.get("sigma_bar")
        if not sig:
            continue
        sig_pct = sig * 100.0
        raw = STOP_SIGMA_MULT * sig_pct
        stop = min(raw, MAX_STOP_PCT)
        capped = raw > MAX_STOP_PCT
        # notional: risk 5, pf ~ 0.9 (cycle 174 gözlemi 0.88–0.96) —
        # gözlem amaçlı yaklaşık; tam pf sizing'de (corr) hesaplanır.
        pf = 0.9
        risk = min(MAX_POSITION_NET_LOSS, MAX_CANARY_NET_LOSS) * pf
        notional = risk / (stop / 100.0)
        if notional < MIN_NOTIONAL:
            notional = min(MIN_NOTIONAL, MAX_POSITION_NET_LOSS / (stop / 100.0))
        if notional > MAX_POSITION_NOTIONAL:
            notional = MAX_POSITION_NOTIONAL
        # koruma stop mesafesi = 5/notional (FIXED modda bütçe 5)
        prot_dist = 5.0 / notional * 100.0
        rows.append({"sym": r["symbol"], "dir": r["direction"],
                     "z": r["signal_score"], "sig": sig_pct, "raw": raw,
                     "stop": stop, "capped": capped, "notional": notional,
                     "prot_dist": prot_dist,
                     "p_hit": barrier_hit_prob(min(stop, prot_dist), sig_pct),
                     "spread": r.get("spread_pct"),
                     "qv": r.get("quote_volume_24h")})
    for name, grp in (("TÜM", rows),
                      ("tavansız (raw≤50)", [x for x in rows if not x["capped"]]),
                      ("tavanlı (raw>50)", [x for x in rows if x["capped"]])):
        if not grp:
            continue
        n = len(grp)
        med = st.median
        p = sum(x["p_hit"] for x in grp) / n
        gross = sum(x["notional"] * EXPECTED_WEEKLY_BPS / 10000.0 for x in grp) / n
        loss = sum(5.0 * x["p_hit"] for x in grp) / n
        print(f"  {name:20s} n={n:3d}  σ4h med={med(x['sig'] for x in grp):5.2f}%  "
              f"stop med={med(x['stop'] for x in grp):5.1f}%  "
              f"notional med={med(x['notional'] for x in grp):6.2f}  "
              f"P(temas) ort={p*100:5.1f}%  "
              f"brüt/hf={gross:.3f}$  bariyer maliyeti={loss:.3f}$  "
              f"EV={gross-loss:+.3f}$")
    capped = [x for x in rows if x["capped"]]
    print(f"  tavanlı aday: {len(capped)}/{len(rows)} "
          f"({100.0*len(capped)/max(1,len(rows)):.0f}%); çiğ stop "
          f"max={max((x['raw'] for x in rows), default=0):.1f}%")
    top = sorted(rows, key=lambda x: -abs(x["z"]))[:5]
    for x in top:
        print(f"    top|z| {x['sym']:12s} z={x['z']:+.2f} σ4h={x['sig']:5.2f}% "
              f"raw={x['raw']:6.1f}% stop={x['stop']:4.1f}% "
              f"notional={x['notional']:5.2f}$ koruma_mesafe={x['prot_dist']:5.1f}% "
              f"P(temas)={x['p_hit']*100:4.1f}%")
    return rows


def f3(rows):
    print("\n=== F3 — risk bütçesi seçenekleri (medyan aday: stop=32.5%, "
          "σ4h=2.51%; EV 164.4 bps/hafta) ===")
    # medyan aday üzerinden
    med_stop = st.median(x["stop"] for x in rows)
    med_sig = st.median(x["sig"] for x in rows)
    p_hit = barrier_hit_prob(med_stop, med_sig)
    print(f"  medyan stop={med_stop:.1f}%  σ_hafta={med_sig*SQRT_42:.1f}%  "
          f"P(temas)={p_hit*100:.1f}%")
    print(f"  {'risk$':>6} {'notional$':>10} {'brüt/hf$':>9} "
          f"{'bariyer EV$':>11} {'net EV/hf$':>10}  not")
    for r in (5.0, 10.0, 20.0, 50.0):
        notional = r / (med_stop / 100.0)
        note = ""
        if notional > MAX_POSITION_NOTIONAL:
            notional = MAX_POSITION_NOTIONAL
            note = "notional tavanı (100) bağlar"
        # DİKKAT: bugün koruma stop bütçesi position_stop_budget ile
        # MAX_POSITION_NET_LOSS (5) tavanına bağlı — r>5 için bu tavan da
        # açılmalı (operatör kararı). Bariyer = stop (r ölçekten bağımsız).
        gross = notional * EXPECTED_WEEKLY_BPS / 10000.0
        loss = r * p_hit
        print(f"  {r:6.0f} {notional:10.2f} {gross:9.3f} {loss:11.3f} "
              f"{gross-loss:+10.3f}  {note}")
    print("  NOT: r>5 için MAX_POSITION_NET_LOSS / MAX_CANARY_NET_LOSS "
          "(5/10) ve hata-bütçesi kullanıcıları operatör kararıyla "
          "yükseltilmeli; sabit notional hedefi DEĞİL — notional daima "
          "risk/stop türevidir.")


def f5(cands):
    print(f"\n=== F5 — spread / maliyet (aday n={len(cands)}) ===")
    spread = sorted(r["spread_pct"] for r in cands
                    if r.get("spread_pct") is not None)
    qv = sorted(r["quote_volume_24h"] for r in cands
                if r.get("quote_volume_24h") is not None)
    costs = sorted(r["expected_transaction_costs_pct"] for r in cands
                   if r.get("expected_transaction_costs_pct") is not None)
    print(f"  spread% n={len(spread)} min={spread[0]:.3f} med={st.median(spread):.3f} "
          f"p90={spread[int(0.9*len(spread))-1]:.3f} max={spread[-1]:.3f}")
    print(f"  spread>0.06% (slipaj tabanı 0.03'ü aşar): "
          f"{sum(1 for x in spread if x > 0.06)}/{len(spread)}")
    print(f"  qv(M) min={qv[0]/1e6:.2f} med={st.median(qv)/1e6:.2f} "
          f"max={qv[-1]/1e6:.1f}")
    print(f"  canlı maliyet (bps) n={len(costs)} min={min(costs)*100:.1f} "
          f"med={st.median(costs)*100:.1f} max={max(costs)*100:.1f} "
          f"(prereg {PREREG_FEE_BPS:.0f} bps)")
    # model bileşenleri
    base = 2.0 * (TAKER_FEE_PCT + SLIPPAGE_FLOOR_PCT) \
        + FUNDING_FLOOR_PER_BAR * HOLD_BARS
    print(f"  model tabanı: 2×(0.05+0.03)+{FUNDING_FLOOR_PER_BAR}×{HOLD_BARS:.0f}"
          f" = {base:.3f}% = {base*100:.0f} bps; spread 0.06% üstünde "
          f"slipaj=spread/2 → maliyet = 0.10+0.21+spread → "
          f"max {0.10 + 0.21 + spread[-1]:.3f}% = "
          f"{(0.10 + 0.21 + spread[-1])*100:.0f} bps")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, help="brain.db (mode=ro)")
    args = ap.parse_args()
    cid, recs, cands = load_candidates(args.db)
    rows = f1(cid, cands)
    f3(rows)
    f5(cands)


if __name__ == "__main__":
    main()
