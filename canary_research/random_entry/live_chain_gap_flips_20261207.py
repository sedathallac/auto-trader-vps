#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""live_chain_gap_flips_20261207.py — TALİMAT E §2.1 Aşama A:
DONMUŞ motor dev_core flip listesinin çıkarımı.

AMAÇ: §2.1 (H1 ham sinyali ile TAM canlı aday zinciri arasındaki fark)
çapraz-referansı için K2 donmuş sayım motorunun
(signal_count_only_20261207.py, registry TC004) ürettiği dev_core flip
olaylarını (sembol, sinyal barı AÇILIŞ ts'si, yön) liste olarak diske
yazmak. Motor KENDİSİ değiştirilmeden import edilir (importlib, dosya
yoluyla) — flip tanımı, warm-up, likidite kapısı ve dönem kuralı birebir
donmuş koşumla aynıdır.

YENİDEN ÜRETİM KAPISI (fail-closed): çıkarılan toplam flip sayısı
registry TC004'te kayıtlı 31.857'ye VE donmuş koşum sonuç JSON'unun
cells.dev_core.raw_flips_total alanına eşit değilse exit 1 — liste
KULLANILMAZ.

YAPISAL GARANTİ (donmuş motorun kendisinden): ileri FİYAT okunmaz;
ilişkisel sayaçlar hariç yalnız close/qv/ts okunur. Bu çıktı bir
SAYIMDIR — performans/forward-return deneyi DEĞİLDİR.

Koşum: /usr/bin/python3 canary_research/random_entry/
live_chain_gap_flips_20261207.py --out <json>  (numpy 1.26 user-site).
"""
import argparse
import hashlib
import importlib.util
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
FROZEN_PATH = os.path.join(
    REPO, "canary_research", "random_entry",
    "signal_count_only_20261207.py")
# registry TC004 param_hash — donmuş motorun sha256'si (birebir olmalı)
FROZEN_SHA256_EXPECTED = (
    "6fef85776f0d87a460bf02aa75553f67b5ddcf0ebae572faf2ce558a467900ea")
FROZEN_RESULT = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "signal_count_only_20261207.json")
EXPECTED_DEV_CORE_FLIPS = 31857       # registry TC004 / K2 donmuş sayım


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def load_frozen_module():
    spec = importlib.util.spec_from_file_location(
        "signal_count_only_frozen_20261207", FROZEN_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True,
                    help="çıktı JSON yolu (flip listesi + kanıtlar)")
    args = ap.parse_args()

    # ---- kapı 1: donmuş motor sha256 ------------------------------------
    got = sha256_file(FROZEN_PATH)
    if got != FROZEN_SHA256_EXPECTED:
        print(f"FATAL: donmuş motor sha256 uyuşmaz — beklenen "
              f"{FROZEN_SHA256_EXPECTED}, bulunan {got}", file=sys.stderr)
        sys.exit(2)

    mod = load_frozen_module()

    # ---- kapı 2: donmuş koşum sonuç JSON'u içindeki sayı ----------------
    with open(FROZEN_RESULT) as f:
        frozen_result = json.load(f)
    frozen_total = int(
        frozen_result["cells"]["dev_core"]["raw_flips_total"])
    if frozen_total != EXPECTED_DEV_CORE_FLIPS:
        print(f"FATAL: donmuş sonuç JSON dev_core flip sayısı "
              f"{frozen_total} != registry {EXPECTED_DEV_CORE_FLIPS}",
              file=sys.stderr)
        sys.exit(2)

    # ---- dev_core flip çıkarımı (donmuş fonksiyonlar, değişiklik YOK) ---
    with open(mod.MANIFEST) as f:
        manifest = json.load(f)
    syms = sorted(manifest["cells"]["dev_core"]["symbols"])

    flips = []            # [sembol, sinyal barı açılış ts, yön]
    coverage = {"flips_raw_all": 0, "flips_pre_warmup": 0,
                "flips_period_out": 0, "flips_liq_rejected": 0,
                "flips_counted": 0, "flips_evaluable": 0,
                "flips_eval_missing": 0, "bars_in_period": 0}
    n_missing = 0
    for s in syms:
        loaded = mod.load_symbol(s)
        if loaded is None:
            n_missing += 1
            continue
        ts, close, qv = loaded
        # dev_core hücre dönemi: [−∞, DEV_END] — donmuş main() ile aynı
        fl, st = mod.count_flips(ts, close, qv, 0, mod.DEV_END_MS)
        for k in coverage:
            coverage[k] += st[k]
        for t, d in fl:
            flips.append([s, int(t), int(d)])

    # ---- kapı 3: yeniden üretim — sayı birebir ---------------------------
    if coverage["flips_counted"] != EXPECTED_DEV_CORE_FLIPS:
        print(f"FATAL: yeniden üretilen flip sayısı "
              f"{coverage['flips_counted']} != {EXPECTED_DEV_CORE_FLIPS} "
              "(determinizm ihlali — liste KULLANILMAZ)", file=sys.stderr)
        sys.exit(1)
    if len(flips) != coverage["flips_counted"]:
        print("FATAL: liste uzunluğu ile sayaç uyuşmaz", file=sys.stderr)
        sys.exit(1)

    out = {
        "date": "2026-12-07",
        "authority": "Talimat E §2.1 Aşama A — donmuş K2 motorundan "
                     "dev_core flip listesi (yeniden üretim kapılı)",
        "frozen_engine_path": FROZEN_PATH,
        "frozen_engine_sha256": got,
        "frozen_result_json": FROZEN_RESULT,
        "cell": "dev_core",
        "n_symbols": len(syms),
        "n_missing_data": n_missing,
        "dev_core_flips_counted": coverage["flips_counted"],
        "reproduction_gate": "PASS (31.857 birebir; registry TC004 + "
                             "donmuş sonuç JSON ile çapraz kontrol)",
        "coverage_counters": coverage,
        "signal_semantics": {
            "flip_tuple": "[symbol, signal_bar_open_ts_ms, direction]",
            "decision_moment": "signal_bar_open_ts + BAR_MS (bar kapanışı)",
            "warmup_bars": mod.WARMUP_BARS,
            "liquidity_gate": "önceki ≤30 geçerli gün medyan qv ≥ 5M "
                              "(≥7 gözlem; barın kendi günü HARİÇ — "
                              "brain_replay kuralı ise TAMAMLANMIŞ günü "
                              "içerebilir; raporda ayrı not)",
            "no_forward_price_read": True,
        },
        "flips": flips,
    }
    with open(args.out, "w") as f:
        json.dump(out, f, sort_keys=True)
    print(json.dumps({k: v for k, v in out.items() if k != "flips"},
                     indent=1, sort_keys=True))
    print(f"flips: {len(flips)} → {args.out}")


if __name__ == "__main__":
    main()
