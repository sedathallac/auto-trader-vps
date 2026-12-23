#!/usr/bin/env python3
"""forward_recorder.py — HYP-006 forward veri toplayıcı (yalnız PUBLIC kline).

Amaç: prereg (sha256 f8650a7c...) kilitli ızgarası için
  look=336h, h=168h, yeniden denge adımı 168h, 20 bps fee, dolar-nötr
kesitsel momentumun FORWARD (ileri) verisini toplamak.

DAVRANIŞ:
- Binance USDⓈ-M 1h klines'ı public REST'ten çeker (api key YOK, emir YOK).
- Her koşuda tüm evrenin (ilk 100 USDT perp) yalnız `start_ts`'ten SONRA
  kapanmış 1h barlarını ekler; önceki veriyi DOLDURMAZ (peek yok).
- Forward başlangıcı: 2026-12-23T00:00:00Z (OOS_START) — bunun ÖNCESİNE
  dokunmaz (ön-kayıt: bu tarihten önceki tüm veri keşif olarak okundu).
- Çıktı: ~/results/forward_hyp006/<SYMBOL>_1h.jsonl (satır: ts,o,h,l,c,qv).

KULLANIM:
  python forward_recorder.py --once            # bir kez çek
  python forward_recorder.py --status          # kaç bar toplandı
Yalnız ileriki veri: start_ts = max(OOS_START, son_bar_ts+3600000)
"""
import argparse
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

OOS_START_MS = int(
    datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
OUT_DIR = Path.home() / "results" / "forward_hyp006"
FAPI = "https://fapi.binance.com"


def http_json(url):
    hdr = {"User-Agent": "canary-hyp006-recorder"}
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def load_symbols():
    """Evren: top_100_symbols.txt (varsa) yoksa exchangeInfo perp USDT."""
    p = Path.home() / "results" / "processed_data" / "top_100_symbols.txt"
    if p.exists():
        syms = [x.strip() for x in p.read_text().splitlines() if x.strip()]
        if syms:
            return syms[:100]
    ex = http_json(FAPI + "/fapi/v1/exchangeInfo")
    out = []
    for s in ex.get("symbols", []):
        ct = s.get("contractType")
        qa = s.get("quoteAsset")
        st_ = s.get("status")
        if ct == "PERPETUAL" and qa == "USDT" and st_ == "TRADING":
            out.append(s["symbol"])
    return out[:100]


def last_ts(path):
    if not path.exists():
        return None
    last = None
    for line in path.read_text().splitlines():
        try:
            last = json.loads(line)["ts"]
        except Exception:
            pass
    return last


def fetch_klines(symbol, start_ms, end_ms=None):
    """Kaç bar çekilir; start_ms'ten (dahil) itibaren kapanmış 1h barlar."""
    now = int(time.time() * 1000)
    out = []
    cur = start_ms
    for _ in range(20):  # en fazla 20 sayfa (1000/sayfa)
        url = (FAPI + "/fapi/v1/klines?symbol=" + symbol +
               "&interval=1h&startTime=" + str(cur) + "&limit=1000")
        rows = http_json(url)
        if not rows:
            break
        for r in rows:
            ts = int(r[0])
            close_time = int(r[6])
            if close_time > now:      # kapanmamış bar → alma
                continue
            if ts < OOS_START_MS:     # ön-kayıt: OOS_START öncesi YASAK
                continue
            out.append({"ts": ts, "o": float(r[1]), "h": float(r[2]),
                        "l": float(r[3]), "c": float(r[4]),
                        "qv": float(r[7]), "n": int(r[8])})
        last = int(rows[-1][0])
        if last <= cur:
            break
        cur = last + 3600000
        if len(rows) < 1000:
            break
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--max-symbols", type=int, default=100)
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    syms = load_symbols()[:args.max_symbols]
    if args.status:
        tot = 0
        for s in syms:
            p = OUT_DIR / (s + "_1h.jsonl")
            n = sum(1 for _ in p.open()) if p.exists() else 0
            tot += n
            if n:
                dt = datetime.fromtimestamp(
                    last_ts(p) / 1000, tz=timezone.utc).isoformat()
                print("%-14s %5d bar  son %s" % (s, n, dt))
        print("TOPLAM %d bar | sembol %d" % (tot, len(syms)))
        return 0

    total_new = 0
    for s in syms:
        p = OUT_DIR / (s + "_1h.jsonl")
        lt = last_ts(p)
        start = OOS_START_MS if lt is None else lt + 3600000
        try:
            rows = fetch_klines(s, start)
        except Exception as e:
            print("ERR", s, type(e).__name__, str(e)[:100])
            continue
        if rows:
            with p.open("a") as f:
                for r in rows:
                    f.write(json.dumps(r) + "\n")
            total_new += len(rows)
            print("%-14s +%d bar" % (s, len(rows)))
        time.sleep(0.08)  # rate limit dostu
    oos = datetime.fromtimestamp(
        OOS_START_MS / 1000, tz=timezone.utc).isoformat()
    print("TOPLAM EKLENEN BAR: %d | OOS_START %s" % (total_new, oos))
    return 0


if __name__ == "__main__":
    sys.exit(main())
