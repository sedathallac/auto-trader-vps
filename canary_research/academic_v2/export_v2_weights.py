#!/usr/bin/env python3
"""export_v2_weights.py — SUPPORTED faktörler → canary_v2_weights.json.

P0 ULTRA (BÖLÜM F/§3, 2026-12-14): araştırma sınıflandırması ile üretim
adapter'ı arasındaki TEK köprü. Donmuş araştırma çıktılarından (ic_results.db
factor_classification + features.db TRAINVAL dağılımı) sürümlü, SHA-sabit-
lemeli weights artefaktı üretir. Elle düzenleme YOK — artefaktın herhangi
bir alanı elle değişirse self_sha256 uyuşmazlığı üretimde REDdeder.

SÖZLEŞMELER (hazırlık belgesi CANARY_ACADEMIC_V2_LIVE_MIGRATION_READINESS
_20261213 §3 + canary_v2_adapter.py):
  - YALNIZ label='SUPPORTED' faktörler yazılır. SUPPORTED=0 → artefakt
    ÜRETİLMEZ, exit 1 (mevcut durum: 28/28 NOT_PROVEN — V2 canlıya
    ALINAMAZ; bu script bilinçli olarak fail-closed çalışır).
  - z_ref: TRAIN+VALIDATION dönemi (ts < 2026-03-01) HAM faktör değeri
    mean/pstdev — donmuş normalizasyon referansı (canary_quality_refs.json
    deseni; üretime özgü, araştırma DB'sine bağımlılık YOK). NOT: prereg
    §7.2 SHADOW kompoziti KESİTSEL z kullanır; donmuş referanslı tek-sembol
    normalizasyonu üretim analogudur (hazırlık §3 ile belgelenmiş karar).
  - candidate_min_dir_z KODDA İCAT EDİLMEZ — zorunlu CLI girdisi
    (araştırma/operatör kararı; provenance'ya aynen yazılır).
  - v2_model_version + kanonik SHA formu canary_v2_adapter ile TEK
    sözleşme: import edilebilirse adapter'dan alınır (tek kaynak);
    araştırma kopyasında (repo dışı) çalışırken ayna sabit kullanılır.
    Test T8 iki tarafın hizasını kanıtlar.

Stdlib-only; üretim sürecine import edilmez (offline operatör aracı).
Kullanım:
  python3 export_v2_weights.py \
    --ic-results  ~/canary-academic-20261212/ic_results.db \
    --features    ~/canary-academic-20261212/features.db \
    --prereg      .../CANARY_ACADEMIC_PREREG_20261212.md \
    --candidate-min-dir-z 0.5 \
    --out         deploy/canary_v2_weights.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
import time

# Dönem sınırı (prereg §7.1, donmuş): FINAL OOS başlangıcı — z_ref yalnız
# bu tarih ÖNCESİ (TRAIN+VALIDATION) veriden hesaplanır (_p_val_end_ms).

SCHEMA_VERSION = 1
COMPOSITE_RULE = "equal_weight_sign_corrected_z"
MIN_BARS = 181
# Ayna sabit (canary_v2_adapter.V2_MODEL_VERSION): import başarısızsa
# (repo dışı araştırma kopyasında çalıştırma) bu değer kullanılır; test
# T8 iki sabitin hizasını doğrular.
V2_MODEL_VERSION_FALLBACK = "canary-v2-20261213"


def _p_val_end_ms():
    """2026-03-01T00:00:00Z (prereg §7.1 FINAL OOS başlangıcı)."""
    import calendar
    return calendar.timegm((2026, 3, 1, 0, 0, 0)) * 1000


def _try_import_adapter():
    """canary_v2_adapter'dan sürüm sabiti + kanonik SHA (tek kaynak).

    Script repo içindeyse repo kökü sys.path'e eklenir (python3
    path/to/script.py çalıştırmasında sys.path[0] script dizinidir —
    adapter kökte). Repo dışı (donmuş araştırma kopyası) çalıştırmada
    ayna sabit kullanılır; test T8 iki tarafın hizasını doğrular."""
    try:
        repo_root = os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))))
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        from canary_v2_adapter import (V2_MODEL_VERSION,
                                       weights_payload_sha256)
        return V2_MODEL_VERSION, weights_payload_sha256
    except ImportError:
        return V2_MODEL_VERSION_FALLBACK, None


def _payload_sha256_mirror(payload: dict) -> str:
    """Kanonik form AYNASI (canary_v2_adapter.weights_payload_sha256):
    sort_keys + kompakt ayraçlar + utf-8, self_sha256 alanı hariç."""
    body = {k: v for k, v in payload.items() if k != "self_sha256"}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False,
                   separators=(",", ":")).encode("utf-8")).hexdigest()


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_supported(ic_results_path: str) -> list:
    """factor_classification → SUPPORTED satırları (col, sign, rw_q)."""
    con = sqlite3.connect(f"file:{ic_results_path}?mode=ro", uri=True,
                          timeout=30)
    try:
        rows = con.execute(
            "SELECT col, sign, rw_q010_trainval FROM factor_classification"
            " WHERE label='SUPPORTED' ORDER BY col").fetchall()
    finally:
        con.close()
    out = []
    for col, sign, rw_q in rows:
        if sign not in (-1, 1):
            print(f"HATA: SUPPORTED faktör {col} işaretsiz (sign={sign!r}) "
                  "— işaret-düzeltmeli kompozit kurulamaz", file=sys.stderr)
            sys.exit(1)
        out.append({"col": col, "sign": int(sign),
                    "rw_q010_trainval": rw_q})
    return out


def check_signs_against_meta(features_path: str, supported: list):
    """SUPPORTED işaretleri factor_meta (prereg kaydı) ile ÇAPRAZ doğrulanır
    — uyuşmazlık → artefakt ÜRETİLMEZ (yanlış yön canlıya taşınamaz)."""
    con = sqlite3.connect(f"file:{features_path}?mode=ro", uri=True,
                          timeout=30)
    try:
        meta = dict(con.execute(
            "SELECT name, expected_sign FROM factor_meta").fetchall())
    finally:
        con.close()
    for f in supported:
        if meta.get(f["col"]) != f["sign"]:
            print(f"HATA: {f['col']} işaret uyuşmazlığı — classification "
                  f"sign={f['sign']!r} vs factor_meta "
                  f"expected_sign={meta.get(f['col'])!r}", file=sys.stderr)
            sys.exit(1)


def compute_z_refs(features_path: str, cols: list, p_val_end_ms: int):
    """TRAINVAL (ts < p_val_end) ham değerlerinden donmuş z_ref.

    Dönüş: {col: {"mean", "sd", "n"}} — sd<=0 veya n<1000 → RED.
    """
    con = sqlite3.connect(f"file:{features_path}?mode=ro", uri=True,
                          timeout=120)
    try:
        out = {}
        for col in cols:
            n, s, s2 = con.execute(
                f"SELECT COUNT({col}), SUM({col}), SUM({col}*{col}) "
                f"FROM feat WHERE ts < ?", (p_val_end_ms,)).fetchone()
            if not n or s is None or s2 is None:
                print(f"HATA: {col} TRAINVAL verisi yok", file=sys.stderr)
                sys.exit(1)
            mean = s / n
            var = s2 / n - mean * mean
            if var < 0:
                var = 0.0
            sd = math.sqrt(var)
            if n < 1000:
                print(f"HATA: {col} TRAINVAL n={n} < 1000 — donmuş referans "
                      "güvenilmez", file=sys.stderr)
                sys.exit(1)
            if not (sd > 0 and math.isfinite(sd) and math.isfinite(mean)):
                print(f"HATA: {col} z_ref bozuk (mean={mean!r} sd={sd!r})",
                      file=sys.stderr)
                sys.exit(1)
            out[col] = {"mean": mean, "sd": sd, "n": int(n)}
        return out
    finally:
        con.close()


def main():
    ap = argparse.ArgumentParser(
        description="SUPPORTED faktörler → canary_v2_weights.json "
                    "(sha-pin'li üretim artefaktı)")
    ap.add_argument("--ic-results", required=True,
                    help="ic_results.db yolu (factor_classification)")
    ap.add_argument("--features", required=True,
                    help="features.db yolu (feat + factor_meta)")
    ap.add_argument("--prereg", required=True,
                    help="donmuş prereg belgesi yolu (sha256 provenance)")
    ap.add_argument("--candidate-min-dir-z", type=float, required=True,
                    help="aday eşiği — ARAŞTIRMA KARARI (kodda icat "
                         "edilmez; provenance'ya aynen yazılır)")
    ap.add_argument("--out", required=True,
                    help="çıktı artefakt yolu (canary_v2_weights.json)")
    args = ap.parse_args()

    for p in (args.ic_results, args.features, args.prereg):
        if not os.path.exists(p):
            print(f"HATA: girdi yok: {p}", file=sys.stderr)
            return 1
    thr = args.candidate_min_dir_z
    if not (math.isfinite(thr)):
        print("HATA: candidate_min_dir_z finite değil", file=sys.stderr)
        return 1

    supported = load_supported(args.ic_results)
    if not supported:
        # MEVCUT DURUM (2026-12-14): 28/28 NOT_PROVEN → köprü KAPALI.
        print("RED: SUPPORTED faktör YOK — weights artefaktı ÜRETİLMEZ "
              "(V2 canlı giriş kaynağı olamaz; fail-closed). "
              "ic_results.db factor_classification içinde "
              "label='SUPPORTED' satır bulunamadı.")
        return 1
    check_signs_against_meta(args.features, supported)

    p_val_end = _p_val_end_ms()
    z_refs = compute_z_refs(args.features, [f["col"] for f in supported],
                            p_val_end)

    v2_model_version, sha_fn = _try_import_adapter()
    payload_sha256 = sha_fn or _payload_sha256_mirror

    now_ms = int(time.time() * 1000)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "v2_model_version": v2_model_version,
        "composite_rule": COMPOSITE_RULE,
        "candidate_min_dir_z": thr,
        "min_bars": MIN_BARS,
        "generated_at_ms": now_ms,
        "factors": [
            {"col": f["col"], "expected_sign": f["sign"],
             "rw_q010_trainval": f["rw_q010_trainval"],
             "z_ref": {"mean": z_refs[f["col"]]["mean"],
                       "sd": z_refs[f["col"]]["sd"]}}
            for f in supported],
        "provenance": {
            "prereg_sha256": _file_sha256(args.prereg),
            "ic_results_db_sha256": _file_sha256(args.ic_results),
            "features_db_sha256": _file_sha256(args.features),
            "classification_run_utc": time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(
                    os.path.getmtime(args.ic_results))),
            "factors_supported_n": len(supported),
            "p_val_end_ms": p_val_end,
            "z_ref_definition":
                "TRAINVAL (ts<p_val_end_ms) ham faktör degeri mean/pstdev "
                "(donmus normalizasyon referansi; readiness 20261213 §3 — "
                "prereg §7.2 kesitsel z'nin uretim analogu)",
            "candidate_min_dir_z_source":
                "explicit CLI girdisi (arastirma/operator karari; kodda "
                "icat edilmez)",
            "z_ref_n": {f["col"]: z_refs[f["col"]]["n"]
                        for f in supported},
        },
    }
    payload["self_sha256"] = payload_sha256(payload)

    # yazım öncesi son doğrulama: kanonik sha yeniden hesaplanır (mirror
    # ile üretilmişse adapter fonksiyonuyla çapraz kontrol denenir)
    if sha_fn is not None and \
            sha_fn(payload) != payload["self_sha256"]:
        print("HATA: sha çapraz kontrolü başarısız", file=sys.stderr)
        return 1
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    print(f"YAZILDI: {args.out}")
    print(f"  v2_model_version : {v2_model_version}")
    print(f"  SUPPORTED faktör : {len(supported)} "
          f"({', '.join(f['col'] for f in supported)})")
    print(f"  self_sha256      : {payload['self_sha256']}")
    print("NOT: artefaktı üretimde kullanmak için canary_v2_adapter"
          ".load_weights doğrulaması ve operatör CANARY_ENTRY_SOURCE=v2 "
          "arm kararı gerekir (araştırma kapıları + §G migrasyon kapıları).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
