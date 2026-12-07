#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dev_holdout_split_v2_20261207.py — Aşama 2.1 §1: operatör KOŞULLU
ONAYI (Seçenek 2) sonrası bölünme manifesti v2.

Değişiklikler v1 manifestine (dev_holdout_split_20261207.py çıktısı)
göre:
  - BİRİNCİL MÜHÜRLÜ HOLDOUT: 113 sembol × holdout dönemi (nihai
    doğrulama kümesi; değiştirilemez).
  - İKİNCİL MÜHÜRLÜ DOĞRULAMA KÜMESİ: v1'de 'excluded' olan 519
    post-split listelenen sembol — SİLİNMEZ, birincille BİRLEŞTİRİLMEZ,
    eşik/parametre/strateji SEÇİMİ için KULLANILMAZ; sembol sembol
    kategorize edilir (listeleme tarihi, veri aralığı, bulunabilirlik).
  - Çapraz hücreler (dev×holdout-dönem, holdout×dev-dönem) =
    İKİNCİL/DİAGNOSTİK; birincil PASS yerine KULLANILAMAZ.
  - Purge/embargo: asgari 30 TAMAMLANMIŞ 4h bar (=120 saat = 5 takvim
    günü); ileri ufuk 30 bar; mevcut 31 takvim günü embargo (≈186 bar)
    asgarinin ÜZERİNDE — korunur; bölünme sınırını aşan olaylar purge.

Yalnız veri-kapsamı bilgisi işlenir; performans/sinyal/getiri OKUNMAZ.
"""
import argparse
import datetime
import hashlib
import json
import os

BAR_MS = 4 * 3600 * 1000
DAY_MS = 86_400_000

SEED = 20261207
DEV_PCT = 70
DEV_END_MS = None
HOLDOUT_START_ISO = "2025-02-01T00:00:00Z"
ARTIFICIAL_END_GRACE_DAYS = 35
WARMUP_BARS = 410            # üretim KLINES_LIMIT (protokol v1 §2.1)
FEATURE_LOOKBACK_BARS = 180  # TSMom(180×4h) — embargo içine uzanabilir

def _utc_ms(iso):
    return int(datetime.datetime.fromisoformat(
        iso.replace("Z", "+00:00")).timestamp() * 1000)

DEV_END_MS = _utc_ms("2024-12-31T23:59:59.999Z")
HOLDOUT_START_MS = _utc_ms(HOLDOUT_START_ISO)


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def base_asset(sym):
    b = sym[:-4] if sym.endswith("USDT") else sym
    return b[4:] if b.startswith("1000") else b


def group_of(sym):
    x = int(hashlib.sha256(f"{SEED}:{base_asset(sym)}".encode()
                           ).hexdigest()[:8], 16) % 1000
    return "dev" if x < DEV_PCT * 10 else "holdout"


def _iso(ms):
    return datetime.datetime.fromtimestamp(
        ms / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ranges", required=True)
    ap.add_argument("--v1-manifest", required=True)
    ap.add_argument("--v2-klines-dir", required=True,
                    help="klines_4h_ohlc_v2 (dosya bulunabilirliği)")
    ap.add_argument("--delist-ohlc-dir", required=True,
                    help="delist_archive_v1/ohlc_4h")
    ap.add_argument("--hash-files", action="append", default=[])
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(args.ranges) as f:
        ranges = json.load(f)
    with open(args.v1_manifest) as f:
        v1 = json.load(f)
    syms = ranges["symbols"]
    window_end_ms = ranges["window_end_ts"]
    detail_v1 = v1["split"]["per_symbol_detail"]

    v2_files = {f[:-5] for f in os.listdir(args.v2_klines_dir)
                if f.endswith(".json") and not f.startswith("_")}
    delist_files = {f[:-5] for f in os.listdir(args.delist_ohlc_dir)
                    if f.endswith(".json")}

    # ---- birincil mühürlü holdout + diagnostic hücreler (v1'den) ------
    primary = sorted(v1["split"]["holdout_symbols"])
    dev_core = sorted(v1["split"]["dev_symbols"])
    secondary_symbol_syms = sorted(
        v1["split"]["secondary_symbol_holdout_symbols"])

    # ---- 519 post-split kümesi: sembol sembol kategorizasyon ---------
    secondary_519 = {}
    for sym, r in sorted(syms.items()):
        d1 = detail_v1[sym]
        if d1.get("exclusion") not in ("post_split_listing",
                                       "embargo_window_listing"):
            continue
        first, last, n_bars = r["first_ts"], r["last_ts"], r["n_bars"]
        expected = (last - first) // BAR_MS + 1
        # kullanılabilir değerlendirme penceresi: listelemeden sonra,
        # warm-up tamamlandıktan sonra
        warmup_end = first + WARMUP_BARS * BAR_MS
        usable_from = max(first, warmup_end)
        src = ("v2" if sym in v2_files else
               "delist_archive" if sym in delist_files else "NONE")
        secondary_519[sym] = {
            "first_ts": first, "first_utc": _iso(first),
            "last_ts": last, "last_utc": _iso(last),
            "n_bars": n_bars,
            "v1_exclusion_reason": d1["exclusion"],
            "group": d1["group"],
            "integrity": d1["integrity"],
            "end_class": d1["end_class"],
            "listing_year_utc": _iso(first)[:4],
            "listing_quarter_utc": _iso(first)[:4] + "-Q" + str(
                (int(_iso(first)[5:7]) - 1) // 3 + 1),
            "data_source": src,
            "data_found": src != "NONE",
            "n_bars_after_warmup": max(0, (last - usable_from)
                                       // BAR_MS + 1),
            "evaluable_from_utc": _iso(usable_from),
            # değerlendirme yalnız listeleme sonrası warm-up ile;
            # birincil holdout dönemiyle ÇAKIŞAN kısmı raporlanır
            "overlap_with_primary_period_bars": max(
                0, (min(last, window_end_ms)
                    - max(usable_from, HOLDOUT_START_MS)) // BAR_MS + 1),
        }

    # kategorik özetler
    by_reason = {}
    by_year = {}
    by_src = {}
    n_evaluable = 0
    for rec in secondary_519.values():
        by_reason[rec["v1_exclusion_reason"]] = by_reason.get(
            rec["v1_exclusion_reason"], 0) + 1
        by_year[rec["listing_year_utc"]] = by_year.get(
            rec["listing_year_utc"], 0) + 1
        by_src[rec["data_source"]] = by_src.get(rec["data_source"], 0) + 1
        if rec["n_bars_after_warmup"] > 0:
            n_evaluable += 1

    manifest = {
        "date": "2026-12-07",
        "status": "OPTION_2_CONDITIONALLY_APPROVED — operatör Aşama 2.1 "
                  "§1 onayı; tek seferlik düzeltme hakkı PROPOSED (bkz. "
                  "one_time_split_adjustment_rule_20261207)",
        "seed": SEED,
        "time_axis": {
            "dev_end_utc": "2024-12-31T23:59:59.999Z",
            "embargo": ["2025-01-01T00:00:00Z",
                        "2025-01-31T23:59:59.999Z"],
            "embargo_days": 31,
            "holdout_start_utc": HOLDOUT_START_ISO,
            "window_end_utc": _iso(window_end_ms),
            "artificial_end_rule": f"last_ts >= pencere sonu − "
                                   f"{ARTIFICIAL_END_GRACE_DAYS}g → "
                                   f"censored_at_window_end (delist DEĞİL)",
        },
        "purge_embargo": {
            "minimum_required_completed_4h_bars": 30,
            "minimum_calendar_days": 5,
            "forward_return_horizon_bars": 30,
            "applied_embargo_completed_4h_bars": 31 * 6,   # 186 bar
            "applied_embargo_calendar_days": 31,
            "rule": "asgari 30 tamamlanmış 4h bar; ileri ufuk (30 bar) "
                    "ve azami tutma süresinden UZUN OLAN uygulanır; "
                    "uygulanan 31 gün (186 bar) asgarinin üzerinde",
            "boundary_events": "bölünme sınırını aşan açık/örtüşen "
                               "olaylar purge edilir; dev ve holdout "
                               "etiket/ileri-ufuk örtüşmesi engellenir",
            "max_hold_extension": "AÇIK KALEM — azami pozisyon tutma "
                                  "süresi dağılımı dev tarafında "
                                  "yapısal ölçümle belirlenmeden "
                                  "uzatma yapılmaz (medyan 30 bar; "
                                  "P99 bilinmiyor)",
            "feature_lookback_note": f"TSMom(180) özellik geriye-bakışı "
                                     f"{FEATURE_LOOKBACK_BARS} bar "
                                     f"(30 gün) embargo PENCİRESİ İÇİNE "
                                     f"uzanabilir — bu etiket DEĞİL "
                                     f"özellik verisidir; purge yalnız "
                                     f"etiket/ileri-ufuk için geçerlidir",
        },
        "cells": {
            "primary_sealed_holdout": {
                "symbols": primary,
                "n_symbols": len(primary),
                "period": [HOLDOUT_START_ISO, _iso(window_end_ms)],
                "role": "NİHAİ doğrulama — birincil PASS/NO-GO yalnız "
                        "buradan; keşif geçişlerinde ERİŞİM YOK",
            },
            "secondary_sealed_519_post_split": {
                "n_symbols": len(secondary_519),
                "per_symbol": secondary_519,
                "summary": {
                    "by_v1_exclusion_reason": by_reason,
                    "by_listing_year": dict(sorted(by_year.items())),
                    "by_data_source": by_src,
                    "n_with_data": by_src.get("v2", 0)
                                   + by_src.get("delist_archive", 0),
                    "n_data_missing": by_src.get("NONE", 0),
                    "n_evaluable_after_warmup": n_evaluable,
                },
                "role": "İKİNCİL mühürlü doğrulama — birincille "
                        "BİRLEŞTİRİLMEZ; eşik/parametre/strateji "
                        "SEÇİMİ için KULLANILMAZ",
                "generalization_question": "birincil holdout 'yerleşik "
                                           "semboller, geç dönem' "
                                           "sorusunu yanıtlar; bu küme "
                                           "'YENİ LİSTELENMİŞ sembollere "
                                           "genelleme' sorusunu yanıtlar "
                                           "(listeleme-sonrası "
                                           "davranış, warm-up kısıtlı, "
                                           "delist yoğun)",
                "constraint_note": "semboller aynı tarih aralığında "
                                   "kullanılamaz — listeleme tarihleri "
                                   "2025-02 sonrası dağılır; her sembol "
                                   "yalnız kendi evaluable_from utc "
                                   "sonrası değerlendirilebilir",
            },
            "dev_core": {
                "symbols": dev_core, "n_symbols": len(dev_core),
                "period": [None, "2024-12-31T23:59:59.999Z"],
                "role": "geliştirme çekirdeği — keşif geçişi 1-2 yalnız "
                        "burada",
            },
            "diagnostic_secondary_time": {
                "n_symbols": len(dev_core),
                "period": [HOLDOUT_START_ISO, _iso(window_end_ms)],
                "role": "DİAGNOSTİK (dev sembol × holdout dönem) — "
                        "birincil PASS yerine KULLANILAMAZ",
            },
            "diagnostic_secondary_symbol": {
                "n_symbols": len(secondary_symbol_syms),
                "symbols": secondary_symbol_syms,
                "period": [None, "2024-12-31T23:59:59.999Z"],
                "role": "DİAGNOSTİK (holdout sembol × dev dönem) — "
                        "birincil PASS yerine KULLANILMAZ",
            },
        },
        "source_hashes": {os.path.basename(p): _sha256_file(p)
                          for p in [args.ranges, args.v1_manifest]
                          + args.hash_files},
    }

    with open(args.out, "w") as f:
        json.dump(manifest, f, indent=1, sort_keys=True,
                  ensure_ascii=False)
    print(json.dumps({
        "status": manifest["status"],
        "primary_holdout_n": len(primary),
        "dev_core_n": len(dev_core),
        "secondary_519_n": len(secondary_519),
        "secondary_519_summary": manifest["cells"]
        ["secondary_sealed_519_post_split"]["summary"],
        "source_hashes": manifest["source_hashes"]}, indent=1,
        ensure_ascii=False))


if __name__ == "__main__":
    main()
