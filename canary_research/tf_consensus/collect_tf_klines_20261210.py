#!/usr/bin/env python3
"""collect_tf_klines_20261210.py — TF consensus kalibrasyon veri toplayıcı.

TALİMAT (kalan işler) §4.3: 15m/1h yön üretimi için sinyal tanımı UYDURMA —
mevcut TSMOM ailesi, parametreler walk-forward/OOS ile kalibre edilir.
Bu toplayıcı o kalibrasyonun GERÇEK verisini getirir:

  - Semboller: H1 donmuş 8 sembol (BLOK32 kalibrasyon alanıyla BİREBİR —
    aynı train ≤2023 / val 2024 / OOS 2025+ disiplini uygulanabilir).
  - Zaman dilimleri: 15m, 1h, 4h (4h dahil — 2026-12-05 anlık görüntüsünden
    bugüne güncel, üç TF aynı kaynağa dayansın).
  - Dönem: 2022-01-01 UTC'den işletim anına dek (BLOK32 dönemiyle aynı).
  - Biçim: {symbol}/{interval}.json = [[open_ts, close, volume], ...]
    (TSMOM yalnız close kullanır; hacim vol_conf içindir).

Kurallar (collect_klines.py ile aynı disiplin):
  - Public endpoint (fapi/v1/klines) — API key KULLANILMaz.
  - X-MBX-USED-WEIGHT-1M izlenir; 2000 eşiğinde soğuma (uydurma yok).
  - Yeniden başlatılabilir: tam dosya ATLANIR.
  - Veri repo DIŞINA yazılır (git şişmesin): TF_CALIB_DATA_DIR.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
import urllib.error

BASE = "https://fapi.binance.com"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "ADAUSDT", "BNBUSDT",
           "DOGEUSDT", "LINKUSDT", "SOLUSDT", "XRPUSDT"]
INTERVALS = ("15m", "1h", "4h")
START_MS = 1_640_995_200_000          # 2022-01-01 UTC
PAGE_LIMIT = 1500                     # fapi maksimum (ağırlık 10)
WEIGHT_CEILING = 2000                 # fapi 2400/dk — pay bırakılır
WEIGHT_COOL_MS = 60_000
SLEEP_MS = 120
MAX_RETRY = 6

ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(
        __file__)))), "tf-calibration-20261210", "data")
DATA_DIR = os.environ.get("TF_CALIB_DATA_DIR", DEFAULT_DATA_DIR)
LOG = os.path.join(DATA_DIR, "..", "collect_tf.log")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


class Transport:
    def __init__(self):
        self.used_weight = 0

    def get(self, path, params):
        url = f"{BASE}{path}?" + "&".join(
            f"{k}={v}" for k, v in params.items())
        for attempt in range(MAX_RETRY):
            if self.used_weight >= WEIGHT_CEILING:
                wait = WEIGHT_COOL_MS / 1000.0
                log(f"  rate-limit soğuması {wait:.0f}s "
                    f"(used={self.used_weight})")
                time.sleep(wait)
                self.used_weight = 0
            req = urllib.request.Request(
                url, headers={"User-Agent": "tf-consensus-calib/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    w = r.headers.get("X-MBX-USED-WEIGHT-1M")
                    if w:
                        self.used_weight = int(w)
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                if e.code in (429, 418):
                    wait = int(e.headers.get("Retry-After") or 60)
                    log(f"  HTTP {e.code} — {wait}s bekleme")
                    time.sleep(wait)
                    continue
                if 500 <= e.code < 600:
                    time.sleep(2 ** attempt)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(2 ** attempt)
        raise RuntimeError(f"istek başarısız: {url}")


def collect_symbol_interval(tr, symbol, interval):
    out_path = os.path.join(DATA_DIR, symbol, f"{interval}.json")
    if os.path.exists(out_path):
        with open(out_path) as f:
            rows = json.load(f)
        # zaten bugüne kadar doluysa atla (24h pay)
        if rows and rows[-1][0] > (time.time() * 1000 - 24 * 3600_000):
            log(f"  {symbol} {interval}: mevcut ve taze — ATLA")
            return rows
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    rows = []
    start = START_MS
    while True:
        data = tr.get("/fapi/v1/klines",
                      {"symbol": symbol, "interval": interval,
                       "startTime": start, "limit": PAGE_LIMIT})
        if not data:
            break
        for k in data:
            # [open_ts, open, high, low, close, volume, close_ts, ...]
            rows.append([int(k[0]), float(k[4]), float(k[5])])
        last_open = int(data[-1][0])
        # son sayfa (boş gelecek) veya bugüne ulaştıysa dur
        if len(data) < PAGE_LIMIT or \
                last_open > time.time() * 1000 - 2 * 3600_000:
            break
        start = last_open + 1
        time.sleep(SLEEP_MS / 1000.0)
    # dedupe + sıralama (bölünme yarışlarına karşı savunma)
    seen = {}
    for r in rows:
        seen[r[0]] = r
    rows = [seen[t] for t in sorted(seen)]
    with open(out_path, "w") as f:
        json.dump(rows, f)
    log(f"  {symbol} {interval}: {len(rows)} bar yazıldı")
    return rows


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    tr = Transport()
    total = 0
    for symbol in SYMBOLS:
        for interval in INTERVALS:
            rows = collect_symbol_interval(tr, symbol, interval)
            total += len(rows)
    log(f"TAMAM: {total} bar toplam ({len(SYMBOLS)} sembol × "
        f"{len(INTERVALS)} TF)")
    print("OK")


if __name__ == "__main__":
    sys.exit(main())
