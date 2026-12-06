#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""download_delist_archive_20261206.py — Binance Public Data delist arşiv indirici.

Operatör talimatı 2026-12-06 §2 (DELIST İNDİRMESİ ONAYLANDI):
  - 413 delist USDT sembol; öncelik: doğrulama penceresiyle kesişen 389
  - 4h sözleşme klines + 4h markPriceKlines + fundingRate (monthly arşiv)
  - dosya başına: .CHECKSUM doğrulaması, SHA256, sembol, tarih başlangıç/bitiş,
    satır sayısı, eksik/mükerrer bar sayısı, kaynak URL, indirme zamanı
  - UYDURMA YOK: bulunamayan sembol/dönem nedeniyle kaydedilir
  - mevcut veri EZİLMEZ: sürümlü dizin data/delist_archive_v1/
  - --daily-probe: 2026-11 son aylık dosyalı semboller için 2026-12-01..05
    günlük dosyaları (pencere sonu 2026-12-05 tamamlama; monthly Aralık henüz
    yayınlanmadığından yalnız daily'de bulunabilir)

Çıktı düzeni (delist_archive_v1/):
  raw/{klines_4h,mark_4h,funding}/{SYM}/{orijinal ad}.zip   — ham arşiv
  ohlc_4h/{SYM}.json    {ts: [close, bv, qv, high, low, open]}   (v2 formatı)
  mark_4h/{SYM}.json    {ts: [mark_high, mark_low, mark_open]}   (mevcut format)
  funding/{SYM}.json    {ts: rate}
  _manifest.json        sembol/tür bazlı tam manifest (incremental yazılır)

Kullanım:
  python3 download_delist_archive_20261206.py [--workers 6] [--only-overlap]
      [--symbols SYM1,SYM2] [--daily-probe] [--redo-symbol SYM]
"""

import argparse
import datetime as _dt
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

BASE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ROOT = os.path.expanduser("~/canary-realdata-20261205")
CATALOG = os.path.join(ROOT, "archive_delist_usdt.json")
OUT = os.path.join(ROOT, "data", "delist_archive_v1")
MANIFEST = os.path.join(OUT, "_manifest.json")
STATS = os.path.join(OUT, "_stats.json")

BAR_MS = 4 * 3600 * 1000
WINDOW_FIRST_MONTH = "2025-05"   # doğrulama penceresi başlangıcı (öncelik sırası)
WINDOW_LAST_MONTH = "2026-09"    # doğrulama penceresi sonu
DAILY_PROBE_DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
                    "2026-12-05"]
PROBE_TRIGGER_MONTH = "2026-11"  # son monthly ayı bu olan semboller probe edilir

# tür -> (S3 prefix şablonu, dosya adı şablonu, parsed alt dizini)
TYPES = {
    "klines_4h": ("data/futures/um/monthly/klines/{sym}/4h/",
                  "{sym}-4h-{month}.zip", "ohlc_4h"),
    "mark_4h": ("data/futures/um/monthly/markPriceKlines/{sym}/4h/",
                "{sym}-4h-{month}.zip", "mark_4h"),
    "funding": ("data/futures/um/monthly/fundingRate/{sym}/",
                "{sym}-fundingRate-{month}.zip", "funding"),
}
DAILY_TYPES = {
    "klines_4h": ("data/futures/um/daily/klines/{sym}/4h/",
                  "{sym}-4h-{day}.zip"),
    "mark_4h": ("data/futures/um/daily/markPriceKlines/{sym}/4h/",
                "{sym}-4h-{day}.zip"),
    "funding": ("data/futures/um/daily/fundingRate/{sym}/",
                "{sym}-fundingRate-{day}.zip"),
}

_print_lock = Lock()
_manifest_lock = Lock()
_manifest = None


def log(msg):
    with _print_lock:
        print("[%s] %s" % (_dt.datetime.now().strftime("%H:%M:%S"), msg),
              flush=True)


def now_iso():
    return _dt.datetime.now(_dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def http_get(url, tries=4):
    """404 anında yükselir (bulunamadı); geçici hatalarda yeniden dener."""
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "canary-research/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            last = e
        except Exception as e:  # noqa: BLE001 — ağ hataları
            last = e
        time.sleep(2.0 * (i + 1))
    raise RuntimeError("fetch failed (%s): %s" % (last, url))


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def s3_list_keys(prefix):
    """S3 ListObjectsV2 (XML) -> prefix altındaki anahtarlar.

    Not: V1 listeleme API'si bu bucket'ta boş dönüyor; list-type=2 gerekli.
    """
    keys, token = [], None
    while True:
        url = BASE + "?list-type=2&prefix=" \
            + urllib.parse.quote(prefix, safe="/") + "&max-keys=1000"
        if token:
            url += "&continuation-token=" \
                + urllib.parse.quote(token, safe="")
        data = http_get(url)
        root = ET.fromstring(data)
        batch = []
        for el in root.iter():
            if _local(el.tag) != "Contents":
                continue
            for ch in el:
                if _local(ch.tag) == "Key" and (ch.text or "").strip():
                    batch.append(ch.text.strip())
        keys.extend(batch)
        nxt = [el for el in root.iter()
               if _local(el.tag) == "NextContinuationToken"]
        token = nxt[0].text.strip() if nxt and nxt[0].text else None
        if not token or not batch:
            return keys


def parse_checksum(content, filename):
    """.CHECKSUM içeriğinden hedef dosyanın sha256'sını çıkarır.

    Bilinen biçimler:
      "<sha256hex>  <filename>"                    (futures arşivi)
      "sha256  <sha256hex>  <filename>"            (bazı spot dosyaları)
    """
    for line in content.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0].lower().startswith("sha256") and len(parts) >= 2 \
                and len(parts[1]) == 64:
            return parts[1]
        if len(parts[0]) == 64 and all(c in "0123456789abcdefABCDEF"
                                       for c in parts[0]):
            if len(parts) >= 2 and parts[1] == filename:
                return parts[0]
            if len(parts) == 1:
                return parts[0]
            return parts[0]
    return None


def _to_ms(raw):
    v = int(float(raw))
    return v // 1000 if v > 10 ** 14 else v


def _num(s):
    s = (s or "").strip()
    return float(s) if s else 0.0


def parse_klines_zip(data):
    """Sözleşme/mark kline CSV -> {ts_ms: satır(liste)}. Satır düzeni:
    klines: [close, bv, qv, high, low, open]; mark: [high, low, open]."""
    rows = {}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if not name.endswith(".csv"):
                continue
            with zf.open(name) as f:
                text = io.TextIOWrapper(f, encoding="utf-8", errors="replace")
                header_skipped = False
                for line in text:
                    parts = line.strip().split(",")
                    if len(parts) < 6:
                        continue
                    if not parts[0].strip().isdigit():
                        if not header_skipped:
                            header_skipped = True
                        continue
                    ts = _to_ms(parts[0])
                    rows[ts] = parts
    return rows


def convert_contract(rows):
    out = {}
    for ts, p in rows.items():
        # open_time, open, high, low, close, volume, close_time, qv, ...
        out[ts] = [_num(p[4]), _num(p[5]), _num(p[7]) if len(p) > 7 else 0.0,
                   _num(p[2]), _num(p[3]), _num(p[1])]
    return out


def convert_mark(rows):
    out = {}
    for ts, p in rows.items():
        out[ts] = [_num(p[2]), _num(p[3]), _num(p[1])]  # high, low, open
    return out


def parse_funding_zip(data):
    """fundingRate CSV (calc_time, interval_hours, rate) -> {ts_ms: rate}."""
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if not name.endswith(".csv"):
                continue
            with zf.open(name) as f:
                text = io.TextIOWrapper(f, encoding="utf-8", errors="replace")
                for line in text:
                    parts = line.strip().split(",")
                    if len(parts) < 3 or not parts[0].strip().isdigit():
                        continue
                    out[_to_ms(parts[0])] = _num(parts[2])
    return out


def download_one_file(zip_key, raw_dir):
    """Zip + .CHECKSUM indir, doğrula. Dönüş: (status, entry, data|None).

    status: OK | NOT_FOUND | CHECKSUM_MISSING | CHECKSUM_MISMATCH | FETCH_ERROR
    """
    filename = zip_key.rsplit("/", 1)[1]
    zip_url = BASE + "/" + zip_key
    zip_path = os.path.join(raw_dir, filename)
    entry = {"filename": filename, "source_url": zip_url}
    try:
        data = None
        if os.path.exists(zip_path) and os.path.getsize(zip_path) > 0:
            with open(zip_path, "rb") as f:
                data = f.read()
            entry["downloaded_at"] = "reused_local"
        else:
            data = http_get(zip_url)
            with open(zip_path, "wb") as f:
                f.write(data)
            entry["downloaded_at"] = now_iso()
        local_sha = sha256_bytes(data)
        entry["sha256"] = local_sha
        try:
            chk = http_get(zip_url + ".CHECKSUM")
            expected = parse_checksum(chk, filename)
            if expected is None:
                entry["checksum_status"] = "CHECKSUM_UNPARSEABLE"
                return "CHECKSUM_MISSING", entry, data
            entry["checksum_sha256"] = expected
            if expected != local_sha:
                # bozuk indirme olabilir: bir kez daha dene
                data2 = http_get(zip_url)
                if sha256_bytes(data2) == expected:
                    with open(zip_path, "wb") as f:
                        f.write(data2)
                    entry["sha256"] = expected
                    entry["downloaded_at"] = now_iso()
                    entry["checksum_status"] = "VERIFIED"
                    return "OK", entry, data2
                entry["checksum_status"] = "CHECKSUM_MISMATCH"
                return "CHECKSUM_MISMATCH", entry, None
            entry["checksum_status"] = "VERIFIED"
            return "OK", entry, data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                entry["checksum_status"] = "CHECKSUM_NOT_FOUND"
                return "CHECKSUM_MISSING", entry, data
            raise
    except urllib.error.HTTPError as e:
        if e.code == 404:
            entry["not_found"] = True
            entry["reason"] = "HTTP 404"
            return "NOT_FOUND", entry, None
        entry["reason"] = "HTTP %s" % e.code
        return "FETCH_ERROR", entry, None
    except Exception as e:  # noqa: BLE001
        entry["reason"] = "%s: %s" % (type(e).__name__, e)
        return "FETCH_ERROR", entry, None


def grid_stats(ts_list, step=BAR_MS):
    """Eksik (ızgara deliği) ve hizasız ts sayısı."""
    n = len(ts_list)
    if n == 0:
        return {"n_bars": 0, "missing_bars": 0, "misaligned_bars": 0}
    first, last = ts_list[0], ts_list[-1]
    misaligned = sum(1 for t in ts_list if t % step != 0)
    expected = (last - first) // step + 1
    return {"n_bars": n,
            "missing_bars": max(0, expected - n),
            "misaligned_bars": misaligned}


def collect_symbol_type(sym, typ, months, raw_root):
    """Bir sembol+türün tüm aylarını indir/doğrula/parse et."""
    prefix_tpl, name_tpl, parsed_dir = TYPES[typ]
    raw_dir = os.path.join(raw_root, typ, sym)
    os.makedirs(raw_dir, exist_ok=True)
    os.makedirs(os.path.join(OUT, parsed_dir), exist_ok=True)

    files = {}
    merged = {}
    dup_total = 0
    statuses = set()
    for month in months:
        key = (prefix_tpl.format(sym=sym) + name_tpl.format(sym=sym,
                                                            month=month))
        status, entry, data = download_one_file(key, raw_dir)
        files[month] = entry
        statuses.add(status)
        if status != "OK" or data is None:
            continue
        if typ == "funding":
            rows = parse_funding_zip(data)
        else:
            rows = parse_klines_zip(data)
            rows = convert_contract(rows) if typ == "klines_4h" \
                else convert_mark(rows)
        dups = 0
        for ts, v in rows.items():
            if ts in merged:
                dups += 1
            merged[ts] = v
        dup_total += dups
        ts_list = sorted(rows)
        entry["rows"] = len(rows)
        entry["first_ts"] = ts_list[0] if ts_list else None
        entry["last_ts"] = ts_list[-1] if ts_list else None
        entry["duplicate_ts_in_file_chain"] = dups

    ts_list = sorted(merged)
    stats = grid_stats(ts_list) if typ != "funding" else \
        {"n_bars": len(ts_list), "missing_bars": None,
         "misaligned_bars": None}
    if not ts_list:
        if not months or "NOT_FOUND" in statuses:
            status = "NOT_FOUND"
        elif statuses - {"OK"}:
            status = "CHECKSUM_FAILED_EMPTY"
        else:
            status = "EMPTY"
    elif statuses - {"OK"}:
        status = "PARTIAL"
    else:
        status = "OK"
    if statuses - {"OK"}:
        result["file_statuses"] = sorted(statuses - {"OK"})
    result = {
        "status": status,
        "months_listed": months,
        "n_monthly_files": len(months),
        "files": files,
        "consolidated": {
            "n_bars": stats["n_bars"],
            "missing_bars": stats["missing_bars"],
            "misaligned_bars": stats["misaligned_bars"],
            "duplicate_ts": dup_total,
            "first_ts": ts_list[0] if ts_list else None,
            "last_ts": ts_list[-1] if ts_list else None,
        },
    }
    if ts_list:
        parsed_path = os.path.join(OUT, parsed_dir, sym + ".json")
        tmp = parsed_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({str(t): merged[t] for t in ts_list}, f,
                      separators=(",", ":"))
        os.replace(tmp, parsed_path)
        result["parsed_file"] = parsed_path
    return result


def daily_probe(sym, manifest_entry):
    """Son monthly ayı 2026-11 olan semboller için 2026-12-01..05 daily."""
    probe = {"probed_days": DAILY_PROBE_DAYS, "types": {}}
    changed = False
    for typ, (prefix_tpl, name_tpl) in DAILY_TYPES.items():
        raw_dir = os.path.join(OUT, "raw", typ, sym)
        os.makedirs(raw_dir, exist_ok=True)
        found = {}
        for day in DAILY_PROBE_DAYS:
            key = prefix_tpl.format(sym=sym) + name_tpl.format(sym=sym,
                                                               day=day)
            status, entry, data = download_one_file(key, raw_dir)
            found[day] = {"status": status, "sha256": entry.get("sha256")}
            if status != "OK" or data is None:
                continue
            if typ == "funding":
                rows = parse_funding_zip(data)
            else:
                rows = parse_klines_zip(data)
                rows = convert_contract(rows) if typ == "klines_4h" \
                    else convert_mark(rows)
            found[day]["rows"] = len(rows)
            # mevcut parsed json'a yalnız YENİ ts'leri ekle
            parsed_dir = TYPES[typ][2]
            parsed_path = os.path.join(OUT, parsed_dir, sym + ".json")
            if not os.path.exists(parsed_path):
                continue
            with open(parsed_path) as f:
                cur = json.load(f)
            added = 0
            for ts, v in rows.items():
                k = str(ts)
                if k not in cur:
                    cur[k] = v
                    added += 1
            if added:
                tmp = parsed_path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(cur, f, separators=(",", ":"))
                os.replace(tmp, parsed_path)
                found[day]["merged_new_ts"] = added
                changed = True
        probe["types"][typ] = found
    probe["changed_parsed_files"] = changed
    return probe


def list_months(sym, typ):
    prefix = TYPES[typ][0].format(sym=sym)
    try:
        keys = s3_list_keys(prefix)
    except Exception as e:  # noqa: BLE001
        return None, "list error: %s" % e
    months = []
    for k in keys:
        name = k.rsplit("/", 1)[1]
        if not name.endswith(".zip"):
            continue
        stem = name[:-4]
        # {SYM}-4h-YYYY-MM veya {SYM}-fundingRate-YYYY-MM → son 7 karakter
        cand = stem[-7:]
        if len(cand) == 7 and cand[4] == "-" and cand[:4].isdigit() \
                and cand[5:7].isdigit():
            months.append(cand)
    return sorted(set(months)), None


def save_manifest():
    with _manifest_lock:
        tmp = MANIFEST + ".tmp"
        with open(tmp, "w") as f:
            json.dump(_manifest, f, indent=1, sort_keys=True)
        os.replace(tmp, MANIFEST)


def process_symbol(sym, priority, force=False):
    entry = _manifest["symbols"].get(sym, {})
    if not force and entry.get("_complete"):
        return sym, "skipped_complete"
    entry["priority"] = priority
    entry["catalog"] = _manifest["catalog_source"]["symbols"][sym]
    for typ in TYPES:
        months, err = list_months(sym, typ)
        if err:
            entry[typ] = {"status": "FETCH_ERROR", "reason": err}
            continue
        if not months:
            entry[typ] = {"status": "NOT_FOUND",
                          "reason": "no monthly files in archive listing"}
            continue
        entry[typ] = collect_symbol_type(sym, typ, months,
                                         os.path.join(OUT, "raw"))
    # daily probe: klines son monthly ayı 2026-11 ise
    kl = entry.get("klines_4h", {})
    if kl.get("months_listed") and kl["months_listed"][-1] >= \
            PROBE_TRIGGER_MONTH:
        entry["daily_probe"] = daily_probe(sym, entry)
        # consolidated'ı yeniden hesapla (probe sonrası)
        for typ in ("klines_4h", "mark_4h"):
            parsed_path = os.path.join(OUT, TYPES[typ][2], sym + ".json")
            if os.path.exists(parsed_path):
                with open(parsed_path) as f:
                    cur = json.load(f)
                ts_list = sorted(int(t) for t in cur)
                st = grid_stats(ts_list)
                entry[typ]["consolidated_after_probe"] = {
                    "n_bars": st["n_bars"], "missing_bars": st["missing_bars"],
                    "misaligned_bars": st["misaligned_bars"],
                    "first_ts": ts_list[0], "last_ts": ts_list[-1]}
    entry["_complete"] = True
    entry["completed_at"] = now_iso()
    _manifest["symbols"][sym] = entry
    save_manifest()
    return sym, "done"


def main():
    global _manifest
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only-overlap", action="store_true")
    ap.add_argument("--symbols", default=None,
                    help="virgülle ayrılmış sembol listesi (test için)")
    ap.add_argument("--daily-probe", action="store_true", default=True)
    ap.add_argument("--no-daily-probe", dest="daily_probe",
                    action="store_false")
    ap.add_argument("--redo-symbol", default=None)
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    with open(CATALOG) as f:
        catalog = json.load(f)
    delisted = catalog["delisted"]

    if os.path.exists(MANIFEST):
        with open(MANIFEST) as f:
            _manifest = json.load(f)
        log("manifest yeniden yüklendi: %d sembol" %
            len(_manifest.get("symbols", {})))
    else:
        _manifest = {"version": "delist_archive_v1",
                     "created_at": now_iso(),
                     "source": BASE + " (Binance Public Data S3)",
                     "window": {"first_month": WINDOW_FIRST_MONTH,
                                "last_month": WINDOW_LAST_MONTH,
                                "daily_probe_end": "2026-12-05"},
                     "catalog_source": {
                         "path": CATALOG,
                         "symbols": delisted,
                         "n_delisted": len(delisted),
                         "missing_from_archive":
                             catalog.get("missing_from_archive", [])},
                     "symbols": {}}

    # öncelik sırası: önceki raporla aynı kural (last_month >= pencere başı)
    # → 389 öncelikli; katı aralık kesişimi 356'dır (manifest'e kaydedilir)
    overlap, rest = [], []
    strict = 0
    for sym in sorted(delisted):
        info = delisted[sym]
        fm, lm = info["first_month"], info["last_month"]
        if fm <= WINDOW_LAST_MONTH and lm >= WINDOW_FIRST_MONTH:
            strict += 1
        if lm >= WINDOW_FIRST_MONTH:
            overlap.append(sym)
        else:
            rest.append(sym)
    log("öncelik: %d öncelikli (katı kesişim %d) + %d kalan = %d" %
        (len(overlap), strict, len(rest), len(overlap) + len(rest)))
    _manifest["priority_rule"] = {
        "priority": "last_month >= %s (önceki raporla aynı, n=%d)"
                    % (WINDOW_FIRST_MONTH, len(overlap)),
        "strict_interval_overlap": "first_month <= 2026-09 AND "
                                   "last_month >= 2025-05 (n=%d)" % strict}

    todo = overlap + ([] if args.only_overlap else rest)
    if args.symbols:
        todo = [s.strip() for s in args.symbols.split(",") if s.strip()]
    if args.redo_symbol:
        _manifest["symbols"].pop(args.redo_symbol, None)

    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(process_symbol, s,
                          "overlap" if s in overlap else "rest",
                          force=bool(args.redo_symbol)): s for s in todo}
        for fut in as_completed(futs):
            sym = futs[fut]
            try:
                _, st = fut.result()
            except Exception as e:  # noqa: BLE001
                st = "ERROR %s" % e
            done += 1
            if done % 10 == 0 or st != "done":
                log("%d/%d %s -> %s (%.0fs)" % (done, len(todo), sym, st,
                                                time.time() - t0))

    # özet istatistik
    stats = {"n_symbols": len(_manifest["symbols"]),
             "completed_at": now_iso(),
             "elapsed_sec": round(time.time() - t0, 1),
             "types": {}}
    for typ in TYPES:
        agg = {}
        for sym, e in _manifest["symbols"].items():
            s = e.get(typ, {}).get("status", "MISSING")
            agg[s] = agg.get(s, 0) + 1
        stats["types"][typ] = agg
    with open(STATS, "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    log("BİTTİ: %s" % json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
