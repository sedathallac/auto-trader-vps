#!/usr/bin/env python3
"""collect_ohlc_mark_20261205.py — K3 çift veri toplayıcısı (public).

K1+K2+K3 zarar kök-nedenleri düzeltmesi (2026-12-05), plan §1:
  - data/klines_4h_ohlc/  SÖZLEŞME fiyatı OHLC (/fapi/v1/klines)
      satır [close, base_vol, quote_vol, high, low, open]
        = [r[4],   r[5],      r[7],       r[2],  r[3],  r[1]]
  - data/klines_4h_mark/  MARK fiyatı OHLC (/fapi/v1/markPriceKlines)
      satır [m_high, m_low, m_open] = [r[2], r[3], r[1]]
      (mark mumlarından hacim OKUNMAZ — yalnız OHLC; K3 tetikleyicisi)

Kalite kuralları (ihlal → sembol ELENİR, .EXCLUDED.json; uydurma yok):
  - ts 4h ızgarasına hizalı, duplicate yok, kendi segmentinde delik yok
  - OHLC tutarlılığı: high ≥ max(open, close), low ≤ min(open, close),
    tüm değerler pozitif-sonlu (NaN/inf fail-closed)
  - ÇAPRAZ HİZALAMA (ayrı rapor; eleme DEĞİL): mark ts kümesi ≡ sözleşme
    ts kümesi (sembol başına). Fark varsa sembol K3 için PARTIAL işlenir
    (brain_replay k3_partial=1) — veri hariç tutulmaz, uydurulmaz.

Mevcut data/klines_4h/ (close-only) DOKUNULMAZ — önceki koşuların
yeniden-üretilebilirliği korunur.

Public endpoint'ler (API key GEREKMEZ). Rate-limit: X-MBX-USED-WEIGHT-1M
izlenir; 2000'i geçince soğuma. Yeniden başlatılabilir (dosya varsa
atlanır; --force ile ezilir).

Kullanım:
  python3 collect_ohlc_mark_20261205.py --target both
  python3 collect_ohlc_mark_20261205.py --target mark --symbol BTCUSDT
  python3 collect_ohlc_mark_20261205.py --cross-check   # hizalama raporu
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.request
import urllib.error

BASE = "https://fapi.binance.com"
BAR_MS = 4 * 3600 * 1000
ROOT = os.path.dirname(os.path.abspath(__file__))
OHLC_DIR = os.path.join(ROOT, "data", "klines_4h_ohlc")
MARK_DIR = os.path.join(ROOT, "data", "klines_4h_mark")
LOG = os.path.join(ROOT, "logs", "collect_ohlc_mark.log")

# protokol eligibility sabitleri (collect_klines.py ile birebir)
MIN_HISTORY_BARS = 410
MIN_QV24H_USDT = 5_000_000
WEIGHT_COOL_MS = 60_000
WEIGHT_CEILING = 2000
SLEEP_MS = 150
MAX_RETRY = 5


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


class Rest:
    """collect_klines.py Rest'iyle birebir (rate-limit farkındalı)."""

    def __init__(self):
        self.used_weight = 0

    def get(self, path, params=None, retries=MAX_RETRY):
        url = BASE + path
        if params:
            url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        for attempt in range(retries):
            if self.used_weight >= WEIGHT_CEILING:
                wait = WEIGHT_COOL_MS / 1000.0
                log(f"  rate-limit soğuması {wait:.0f}s "
                    f"(used={self.used_weight})")
                time.sleep(wait)
                self.used_weight = 0
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "canary-research/1.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    w = r.headers.get("X-MBX-USED-WEIGHT-1M")
                    if w is not None:
                        self.used_weight = int(w)
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code == 418:
                    rl = e.headers.get("Retry-After")
                    wait = int(rl) if rl else 60
                    log(f"  HTTP {e.code}: Retry-After {wait}s")
                    time.sleep(wait + 1)
                    continue
                if e.code >= 500 and attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                log(f"  HTTP {e.code} {url[:80]} — SEMBOL ATLANDI")
                return None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                log(f"  ağ hatası {e!r} {url[:80]} — SEMBOL ATLANDI")
                return None
        return None


def eligible_universe(rest):
    """collect_klines.py ile birebir: PERPETUAL+USDT+TRADING, ASCII."""
    info = rest.get("/fapi/v1/exchangeInfo")
    if info is None:
        log("FATAL: exchangeInfo alınamadı")
        sys.exit(2)
    out = []
    for s in info["symbols"]:
        if (s.get("contractType") == "PERPETUAL"
                and s.get("quoteAsset") == "USDT"
                and s.get("status") == "TRADING"):
            name = s["symbol"]
            try:
                name.encode("ascii")
            except UnicodeEncodeError:
                continue
            out.append({"symbol": name,
                        "onboardDate": s.get("onboardDate", 0)})
    out.sort(key=lambda r: r["onboardDate"])
    return out


def _fetch_series(rest, symbol, path):
    """Sembolün TÜM 4h geçmişi (limit 1500/istek, sayfalı) — ham satır."""
    bars = {}
    start = 0
    while True:
        rows = rest.get(path, {
            "symbol": symbol, "interval": "4h",
            "startTime": start, "limit": 1500})
        if rows is None:
            return None
        if not rows:
            break
        for r in rows:
            bars[int(r[0])] = r
        if len(rows) < 1500:
            break
        start = int(rows[-1][0]) + BAR_MS
        time.sleep(SLEEP_MS / 1000.0)
    return bars


def fetch_contract_ohlc(rest, symbol):
    """[close, base_vol, quote_vol, high, low, open] (plan §1 biçimi)."""
    raw = _fetch_series(rest, symbol, "/fapi/v1/klines")
    if raw is None:
        return None
    out = {}
    for ts, r in raw.items():
        try:
            out[ts] = [float(r[4]), float(r[5]), float(r[7]),
                       float(r[2]), float(r[3]), float(r[1])]
        except (TypeError, ValueError, IndexError):
            out[ts] = None       # aşağıdaki kalite kontrolünde elenir
    return out


def fetch_mark_ohlc(rest, symbol):
    """[m_high, m_low, m_open] — markPriceKlines (hacim OKUNMAZ)."""
    raw = _fetch_series(rest, symbol, "/fapi/v1/markPriceKlines")
    if raw is None:
        return None
    out = {}
    for ts, r in raw.items():
        try:
            out[ts] = [float(r[2]), float(r[3]), float(r[1])]
        except (TypeError, ValueError, IndexError):
            out[ts] = None
    return out


def quality_check(symbol, bars, n_fields):
    """Hizalama/duplicate/delik/OHLC tutarlılığı denetimi.

    bars: {ts: [..] | None}; n_fields: beklenen alan sayısı (6 sözleşme,
    3 mark). Dönüş: (ok, neden, n_bars, delik_ilk3).
    """
    if not bars:
        return False, "bos", 0, []
    bad = [ts for ts, v in bars.items()
           if v is None or len(v) != n_fields]
    if bad:
        return False, f"alan_ayristirma_hatasi_{len(bad)}", len(bars), []
    ts_list = sorted(bars)
    if any(ts % BAR_MS != 0 for ts in ts_list):
        return False, "ts_izgara_hizasiz", len(ts_list), []
    if len(set(ts_list)) != len(ts_list):
        return False, "duplicate_ts", len(ts_list), []
    gaps = []
    for a, b in zip(ts_list, ts_list[1:]):
        if b - a != BAR_MS:
            gaps.append((a, b))
    if gaps:
        return False, "delikli_segment", len(ts_list), gaps[:3]
    # OHLC tutarlılığı: sözleşme [c,bv,qv,h,l,o] / mark [h,l,o]
    for ts in ts_list:
        v = bars[ts]
        if n_fields == 6:
            c, _bv, _qv, h, l, o = v
        else:
            h, l, o = v
            c = None
        vals = [h, l, o] + ([c] if c is not None else [])
        if not all(math.isfinite(x) and x > 0 for x in vals):
            return False, f"gecersiz_ohlc_{ts}", len(ts_list), []
        if h < max(o, c if c is not None else o) or \
                l > min(o, c if c is not None else o):
            return False, f"ohlc_tutarsiz_{ts}", len(ts_list), []
    if len(ts_list) < MIN_HISTORY_BARS:
        return False, f"bar_sayisi_{len(ts_list)}", len(ts_list), []
    if n_fields == 6:
        # likidite kuralı (yalnız sözleşme — mark'ta hacim YOK):
        # son 6 kapanmış barın quote-volume toplamı (collect_klines ile
        # birebir; uydurma yok)
        qv24 = sum(bars[ts][2] for ts in ts_list[-6:])
        if qv24 < MIN_QV24H_USDT:
            return False, f"qv24h_alt_{qv24:.0f}", len(ts_list), []
    return True, "OK", len(ts_list), []


def collect(target, args, rest):
    """Bir hedefi (ohlc/mark) topla. Kalite GEÇENLER yazılır."""
    out_dir = OHLC_DIR if target == "ohlc" else MARK_DIR
    n_fields = 6 if target == "ohlc" else 3
    fetcher = fetch_contract_ohlc if target == "ohlc" else fetch_mark_ohlc
    os.makedirs(out_dir, exist_ok=True)
    universe = eligible_universe(rest)
    if args.symbol:
        want = set(args.symbol)
        universe = [u for u in universe if u["symbol"] in want]
    if args.limit:
        universe = universe[:args.limit]
    log(f"[{target}] evren: {len(universe)} sembol")
    stats = {"ok": 0, "excluded": [], "fetch_error": []}
    for i, u in enumerate(universe):
        sym = u["symbol"]
        path = os.path.join(out_dir, f"{sym}.json")
        if os.path.exists(path) and not args.force:
            stats["ok"] += 1
            continue
        bars = fetcher(rest, sym)
        if bars is None:
            stats["fetch_error"].append(sym)
            continue
        ok, reason, n, gaps = quality_check(sym, bars, n_fields)
        if not ok:
            stats["excluded"].append({"symbol": sym, "reason": reason,
                                      "n_bars": n})
            log(f"[{target}][{i+1}/{len(universe)}] {sym}: ELENDİ "
                f"{reason} (n={n}, gaps={gaps})")
            with open(os.path.join(out_dir, f"{sym}.EXCLUDED.json"),
                      "w") as f:
                json.dump({"reason": reason, "n_bars": n, "gaps": gaps},
                          f)
            continue
        with open(path, "w") as f:
            json.dump({str(ts): v for ts, v in sorted(bars.items())}, f)
        stats["ok"] += 1
        if (i + 1) % 25 == 0:
            log(f"[{target}][{i+1}/{len(universe)}] ilerledi — "
                f"ok={stats['ok']} excluded={len(stats['excluded'])} "
                f"hata={len(stats['fetch_error'])} "
                f"weight={rest.used_weight}")
        time.sleep(SLEEP_MS / 1000.0)
    with open(os.path.join(ROOT, "logs",
                           f"collect_{target}_stats.json"), "w") as f:
        json.dump(stats, f, indent=1)
    log(f"[{target}] BİTTİ: ok={stats['ok']} "
        f"excluded={len(stats['excluded'])} "
        f"fetch_error={len(stats['fetch_error'])}")
    return stats


def cross_check():
    """Çapraz hizalama: mark ts ≡ sözleşme ts (sembol başına).

    Farklılık → sembol K3 PARTIAL (eleme değil); rapor
    logs/cross_alignment.json'e yazılır. Kapsama oranı = mark/sözleşme
    bar oranı — %100 altı K3 PARTIAL hükmünün temelidir (plan §1.4).
    """
    if not os.path.isdir(OHLC_DIR) or not os.path.isdir(MARK_DIR):
        log("cross-check: OHLC veya mark dizini yok — önce toplayın")
        sys.exit(2)
    ohlc_syms = {f[:-5] for f in os.listdir(OHLC_DIR)
                 if f.endswith(".json") and not f.endswith(".EXCLUDED.json")}
    mark_syms = {f[:-5] for f in os.listdir(MARK_DIR)
                 if f.endswith(".json") and not f.endswith(".EXCLUDED.json")}
    common = sorted(ohlc_syms & mark_syms)
    report = {"n_ohlc": len(ohlc_syms), "n_mark": len(mark_syms),
              "n_common": len(common),
              "mark_only": sorted(mark_syms - ohlc_syms),
              "ohlc_only": sorted(ohlc_syms - mark_syms),
              "partial": [], "full": 0}
    for sym in common:
        with open(os.path.join(OHLC_DIR, f"{sym}.json")) as f:
            c_ts = set(json.load(f))
        with open(os.path.join(MARK_DIR, f"{sym}.json")) as f:
            m_ts = set(json.load(f))
        missing_mark = sorted(c_ts - m_ts)
        missing_contract = sorted(m_ts - c_ts)
        cov = len(c_ts & m_ts) / len(c_ts) if c_ts else 0.0
        if missing_mark or missing_contract:
            report["partial"].append({
                "symbol": sym,
                "n_contract_bars": len(c_ts), "n_mark_bars": len(m_ts),
                "coverage_ratio": round(cov, 6),
                "n_missing_mark": len(missing_mark),
                "n_missing_contract": len(missing_contract),
                "first_missing_mark": missing_mark[:3]})
        else:
            report["full"] += 1
    n_partial = len(report["partial"])
    report["n_partial"] = n_partial
    report["coverage_summary"] = {
        "full_alignment_symbols": report["full"],
        "partial_symbols": n_partial,
        "mark_coverage_mean": (
            round(sum(p["coverage_ratio"] for p in report["partial"])
                  / n_partial, 6) if n_partial else None)}
    with open(os.path.join(ROOT, "logs", "cross_alignment.json"),
              "w") as f:
        json.dump(report, f, indent=1)
    log(f"cross-check: tam={report['full']} partial={n_partial} "
        f"mark_only={len(report['mark_only'])} "
        f"ohlc_only={len(report['ohlc_only'])} — "
        f"logs/cross_alignment.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=("ohlc", "mark", "both"),
                    default="both")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--symbol", action="append", default=[])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--cross-check", action="store_true",
                    help="yalnızca çapraz hizalama raporu (toplama yok)")
    args = ap.parse_args()

    if args.cross_check:
        cross_check()
        return
    rest = Rest()
    if args.target in ("ohlc", "both"):
        collect("ohlc", args, rest)
    if args.target in ("mark", "both"):
        collect("mark", args, rest)
    if args.target == "both":
        cross_check()


if __name__ == "__main__":
    main()
