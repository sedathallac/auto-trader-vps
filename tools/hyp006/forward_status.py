#!/usr/bin/env python3
"""forward_status.py — HYP-006 ve HYP-008b forward durum izleme (yedek).

Kilitli ızgaralarla forward veriden kaç hafta dolduğunu ve (yeterliyse) kaba
sinyali gösterir. Yalnız okur; emir YOK; verdict ÜRETMEZ (26+ hafta gerekir).

Kullanım: python3 forward_status.py [--weeks]
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

DATA = Path.home() / "results" / "forward_hyp006"
OOS_START = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)


def load_all():
    syms = {}
    for p in sorted(DATA.glob("*_1h.jsonl")):
        sym = p.name.replace("_1h.jsonl", "")
        m = {}
        for line in p.read_text().splitlines():
            try:
                r = json.loads(line)
                m[int(r["ts"])] = float(r["c"])
            except Exception:
                pass
        if m:
            syms[sym] = m
    return syms


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", action="store_true")
    ap.parse_args()
    syms = load_all()
    if not syms:
        print("forward verisi yok")
        return 0
    allts = sorted(set().union(*[set(m) for m in syms.values()]))
    last = max(allts)
    first = min(allts)
    print("sembol: %d | bar: %d (min %d, max %d) | ilk %s | son %s" % (
        len(syms), sum(len(m) for m in syms.values()),
        min(len(m) for m in syms.values()), max(len(m) for m in syms.values()),
        datetime.fromtimestamp(first / 1000, tz=timezone.utc).isoformat(),
        datetime.fromtimestamp(last / 1000, tz=timezone.utc).isoformat()))
    elapsed_days = (last - OOS_START.timestamp() * 1000) / 86400000
    print("OOS_START'tan bu yana: %.2f gün (%.2f hafta) | hedef ~26 hafta" % (
        elapsed_days, elapsed_days / 7))
    print("durum: %s" % (
        "İLERLİYOR (yetersiz veri — verdict YOK)" if elapsed_days / 7 < 26
        else "26 hafta doldu — değerlendirme zamanı (tek-okuma)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
