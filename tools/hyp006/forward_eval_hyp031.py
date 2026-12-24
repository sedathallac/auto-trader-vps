#!/usr/bin/env python3
"""forward_eval_hyp031.py — HYP-031 (mom+max+turn) forward
değerlendiricisi.
Kilitli ızgara: look336h, h168h, q0.25, fee20;
forward veri (~/results/forward_hyp006).
26 hafta dolmadan verdict ÜRETMEZ (sadece durum)."""
import json
import statistics as st
from datetime import datetime, timezone
from pathlib import Path

DATA = Path.home() / "results" / "forward_hyp006"
OOS_START = datetime(
    2026, 12, 23, 0, 0, tzinfo=timezone.utc).timestamp() * 1000
FEE, LOOK, H = 20.0, 336, 168


def load():
    syms = {}
    for p in sorted(DATA.glob("*_1h.jsonl")):
        sym = p.name.replace("_1h.jsonl", "")
        m = {}
        for line in p.read_text().splitlines():
            try:
                r = json.loads(line)
                m[int(r["ts"])] = (float(r["c"]), float(r.get("qv") or 0))
            except Exception:
                pass
        if m:
            syms[sym] = m
    return syms


def main():
    syms = load()
    if not syms:
        print("forward verisi yok")
        return 0
    allts = sorted(set().union(*[set(m) for m in syms.values()]))
    n_hours = (allts[-1] - allts[0]) // 3600000 + 1
    weeks = n_hours / 168
    print("sembol %d | saat %d | ~%.2f hafta | hedef 26 hafta" % (
        len(syms), n_hours, weeks))
    if weeks < 26:
        print("DURUM: İLERLİYOR — 26 hafta dolmadan verdict YOK")
        return 0
    # değerlendirme (26 hafta sonra): her 168h'te kesit
    out = []
    for i in range(LOOK, len(allts) - H, H):
        t, tL, tF = allts[i], allts[i - LOOK], allts[i + H]
        f = {}
        for s, x in syms.items():
            if t not in x or tL not in x or x[t][0] <= 0 or x[tL][0] <= 0:
                continue
            pts = [allts[j] for j in range(i - LOOK, i + 1, 24)
                   if allts[j] in x]
            if len(pts) < 6:
                continue
            rets = [x[pts[k]][0] / x[pts[k - 1]][0] - 1
                    for k in range(1, len(pts)) if x[pts[k - 1]][0] > 0]
            if len(rets) < 4:
                continue
            qv1 = sum(x[allts[j]][1]
                      for j in range(i - 167, i + 1)
                      if allts[j] in x)
            qv0 = sum(x[allts[j]][1]
                      for j in range(i - LOOK, i - 167)
                      if allts[j] in x)
            if qv0 <= 0:
                continue
            f[s] = {"mom": x[t][0] / x[tL][0] - 1.0,
                    "max": max(rets), "turn": qv1 / qv0}
        if len(f) < 5:
            continue
        syms_i = sorted(f)
        comp = {s: 0.0 for s in syms_i}
        for k in ("mom", "max", "turn"):
            vals = [f[s][k] for s in syms_i]
            mu = sum(vals) / len(vals)
            sd = st.stdev(vals) if len(vals) > 1 else 0
            for s, v in zip(syms_i, vals):
                comp[s] += (v - mu) / sd if sd > 0 else 0.0
        fwd = {s: (syms[s][tF][0] / syms[s][t][0] - 1.0) * 1e4
               for s in syms_i
               if t in syms[s] and tF in syms[s]
               and syms[s][t][0] > 0}
        srt = sorted(comp.items(), key=lambda q: q[1])
        kk = max(1, int(len(srt) * 0.25))
        hi = [s for s, _ in srt[-kk:]]
        lo = [s for s, _ in srt[:kk]]
        lr = [fwd[s] for s in hi if s in fwd]
        sr = [fwd[s] for s in lo if s in fwd]
        if lr and sr:
            out.append(sum(lr) / len(lr) - sum(sr) / len(sr) - FEE)
    if len(out) < 5:
        print("DURUM: yeterli hafta yok (n=%d)" % len(out))
        return 0
    mm = sum(out) / len(out)
    se = st.stdev(out) / len(out) ** 0.5
    print("FORWARD n=%d | net ort %+.1f bps | t=%+.2f | CI[%+.1f;%+.1f]" % (
        len(out), mm, mm / se, mm - 1.96 * se, mm + 1.96 * se))
    ok = (mm > 0 and mm - 1.96 * se > 0)
    verdict = "SUPPORTED_NOT_VALIDATED" if ok else (
        "FALSIFIED" if mm <= 0 else "INCONCLUSIVE_DATA")
    print("HÜKÜM (tek-okuma):", verdict)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
