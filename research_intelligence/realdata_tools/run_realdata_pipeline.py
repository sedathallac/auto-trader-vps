#!/usr/bin/env python3
"""run_realdata_pipeline.py — GERÇEK veriyle canary_intelligence pipeline.

GÖREV C (2026-12-05) + K1+K2+K3 düzeltmesi (2026-12-05):
  - --repo            strateji kodu (varsayılan: lossfix düzeltme dalı)
  - --klines-dir      sözleşme OHLC verisi (6 alan; K3 dolgu/MFE-MAE)
  - --mark-dir        mark OHLC (K3 tetikleyici; yoksa close vekili)
  - --variants        V0_PROD_L180,V4_INTRABAR_ONLY,V5_FILTERS_ONLY ...
  - --protocol-repo   protokol JSON'unun olduğu repo (amendment'lı)
  - --allow-seen-window  GÖRÜLMÜŞ [14868,15868) penceresiyle çakışan
                      koşu için AÇIK onay bayrağı (guard varsayılan kapalı)

Etiket kuralları (protokol researcher_knowledge_declaration):
  - Bu veri GERÇEK (public klines'tan toplandı) ama tarihsel analiz
    etiketi koşuya göre taşınır: DEVELOPMENT_EXPLORATORY veya
    VALIDATION_PARTIAL (amendment A1 — takvim, 8 sembollük BLOK32 OOS
    değerlendirmesiyle ÇAKIŞIR; niteliksiz VALIDATION_UNSEEN YOK).
  - Görülmüş pencere [14868,15868) doğrulama olarak KULLANILAMAZ.

Kullanım:
  python3 run_realdata_pipeline.py --smoke
  python3 run_realdata_pipeline.py --validate-lossfix
  python3 run_realdata_pipeline.py --window A B [--max-symbols N]
      [--variants V0_PROD_L180,V4_INTRABAR_ONLY] [--allow-seen-window]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = "/home/reisfurkan/canary-lossfix-20261205"
# P2-C düzeltmesi: öntanımlılar v1 (eski, qv/410 ELEMELİ, DOKUNULMAZ)
# dizinlerden SÜRÜMLÜ v2 dizinlerine taşındı (kolektör 2026-12-06'dan
# beri v2'ye yazar; pipeline eski öntanımlıyla elemeli evreni okuyordu).
KLINES_DIR = os.path.join(ROOT, "data", "klines_4h_ohlc_v2")
MARK_DIR = os.path.join(ROOT, "data", "klines_4h_mark_v2")
SMOKE_SYMS = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT",
              "XRPUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT"]

# GÖRÜLMÜŞ pencere (Görev C, 2026-12-05: pipeline_full 14868→15868) —
# doğrulama için YASAK (plan §4; guard --allow-seen-window ile aşılır)
SEEN_WINDOW = (14868, 15868)
# doğrulama penceresi (amendment A1: VALIDATION_PARTIAL, takvim çakışması
# beyanlı; grid 12000 = 2025-02-28 16:00 UTC, grid 14868 = 2026-06-21
# 16:00 UTC)
VALIDATION_WINDOW = (12000, 14868)


def load_protocol(repo):
    p = os.path.join(repo, "research_intelligence",
                     "research_protocol_20261203.json")
    with open(p, "rb") as f:
        raw = f.read()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def eligible_symbols(klines_dir):
    """P2-C düzeltmesi: katalog-DOĞRULAMALI sembol seçimi.

    Eski davranış (Görev C ok=482 hatasının mekanizması): {sym}.json
    dosyası VAR ve .EXCLUDED yok → sembol başarılı sayılıyordu. Yarıda
    kesilen / doğrulanmamış koşularda bu, dosya-varlığı başarı saymış
    oluyordu.

    Yeni davranım (fail-closed):
      - _catalog.json YOK → SystemExit (kolektör koşusu gerekir; dosya
        varlığına sessiz güven YOK)
      - sembol uygun ⇔ katalogda kaydı VAR + dosya sha256'si katalogdaki
        ile EŞLEŞİYOR + .EXCLUDED.json işaretleyicisi yok
      - dosyası olan ama katalogda olmayan semboller 'present_unverified'
        olarak raporlanır (uygun SAYILMAZ)
    """
    catalog_path = os.path.join(klines_dir, "_catalog.json")
    if not os.path.exists(catalog_path):
        print(f"HATA: {catalog_path} yok — veri dizini kolektörle "
              f"doğrulanmamış. Önce collect_ohlc_mark_20261205.py "
              f"çalıştırın (dosya-varlığı başarı sayılamaz).",
              file=sys.stderr)
        sys.exit(2)
    with open(catalog_path) as f:
        catalog = json.load(f)
    symbols = catalog.get("symbols", {})
    files = [f[:-5] for f in os.listdir(klines_dir)
             if f.endswith(".json")
             and not f.endswith(".EXCLUDED.json")
             and not f.startswith("_")]
    present_unverified, sha_mismatch, eligible = [], [], []
    for sym in sorted(set(files) & set(symbols)):
        if os.path.exists(os.path.join(klines_dir,
                                       f"{sym}.EXCLUDED.json")):
            continue
        entry = symbols[sym]
        path = os.path.join(klines_dir, f"{sym}.json")
        if entry.get("sha256") and _sha256_file(path) != entry["sha256"]:
            sha_mismatch.append(sym)
            continue
        eligible.append(sym)
    for sym in sorted(set(files) - set(symbols)):
        present_unverified.append(sym)
    summary = {"n_files_present": len(files),
               "n_catalog_verified": len(eligible),
               "n_present_unverified": len(present_unverified),
               "n_sha_mismatch": len(sha_mismatch),
               "catalog_counters": {
                   k: catalog.get(k) for k in
                   ("n_ok", "n_verified", "n_excluded",
                    "n_insufficient_warmup", "n_fetch_error")}}
    print(f"eligible_symbols: {summary}", flush=True)
    if present_unverified:
        print(f"UYARI: {len(present_unverified)} sembol dosyası katalog "
              f"KAYITSIZ (doğrulanmamış) — uygun SAYILMADI: "
              f"{present_unverified[:10]}{'...' if len(present_unverified) > 10 else ''}",
              flush=True)
    if sha_mismatch:
        print(f"UYARI: {len(sha_mismatch)} sembol sha256 UYUŞMAZLIĞI — "
              f"uygun SAYILMADI: {sha_mismatch[:10]}", flush=True)
    return eligible


def load_data(symbols, klines_dir):
    """{sym: {ts_int: [close,bv,qv,high,low,open]}} — gerçek klines."""
    data = {}
    for sym in symbols:
        path = os.path.join(klines_dir, f"{sym}.json")
        if not os.path.exists(path):
            continue
        with open(path) as f:
            raw = json.load(f)
        data[sym] = {int(ts): v for ts, v in raw.items()}
    return data


def load_mark(symbols, mark_dir):
    """{sym: {ts_int: [m_high,m_low,m_open]}} — markPriceKlines."""
    data = {}
    for sym in symbols:
        path = os.path.join(mark_dir, f"{sym}.json")
        if not os.path.exists(path):
            continue
        with open(path) as f:
            raw = json.load(f)
        data[sym] = {int(ts): v for ts, v in raw.items()}
    return data


def guard_seen_window(window, allow):
    """İstenen pencere GÖRÜLMÜŞ [14868,15868) aralığıyla çakışıyorsa
    açık onay (--allow-seen-window) ZORUNLU — sessiz geçilmez."""
    a, b = window
    b = b if b is not None else SEEN_WINDOW[1] + 1   # None = grid sonu
    lo, hi = SEEN_WINDOW
    if a < hi and lo < b and not allow:
        print(f"HATA: pencere [{a},{b}) GÖRÜLMÜŞ pencere "
              f"[{lo},{hi}) ile çakışıyor — doğrulama için KULLANILAMAZ "
              "(plan §4). Bilinçli koşu için --allow-seen-window verin.",
              file=sys.stderr)
        sys.exit(2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--validate-lossfix", action="store_true",
                    help="V0+V4+V5, pencere %s, VALIDATION_PARTIAL etiketi"
                    % (VALIDATION_WINDOW,))
    ap.add_argument("--window", nargs=2, type=int, metavar=("A", "B"))
    ap.add_argument("--max-symbols", type=int, default=0)
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--protocol-repo", default=None)
    ap.add_argument("--klines-dir", default=KLINES_DIR)
    ap.add_argument("--mark-dir", default=MARK_DIR)
    ap.add_argument("--variants", default=None,
                    help="virgülle ayrılmış varyant listesi")
    ap.add_argument("--work-dir", default=None)
    ap.add_argument("--demo-label", default=None)
    ap.add_argument("--allow-seen-window", action="store_true")
    args = ap.parse_args()

    repo = os.path.abspath(args.repo)
    protocol_repo = os.path.abspath(args.protocol_repo or repo)
    protocol, protocol_hash = load_protocol(protocol_repo)
    variants = args.variants.split(",") if args.variants else None

    if args.smoke:
        symbols = SMOKE_SYMS
        work = args.work_dir or os.path.join(ROOT, "pipeline_smoke")
        window = (15400, None)
        label = args.demo_label or (
            "REAL_DATA/DEVELOPMENT — SMOKE (8 sembol, kısa pencere)")
    elif args.validate_lossfix:
        symbols = eligible_symbols(args.klines_dir)
        if args.max_symbols:
            symbols = symbols[:args.max_symbols]
        work = args.work_dir or os.path.join(ROOT,
                                             "pipeline_lossfix_validation")
        window = VALIDATION_WINDOW
        variants = variants or ["V0_PROD_L180", "V4_INTRABAR_ONLY",
                                "V5_FILTERS_ONLY"]
        label = args.demo_label or (
            "REAL_DATA/VALIDATION_PARTIAL — K1+K2+K3 düzeltmesi; takvim "
            "8-sembol BLOK32 OOS ile ÇAKIŞIR (amendment A1); K3 mark "
            "kapsamına göre PARTIAL/INSUFFICIENT hüküm raporda ayrıştırılır")
    else:
        symbols = eligible_symbols(args.klines_dir)
        if args.max_symbols:
            symbols = symbols[:args.max_symbols]
        work = args.work_dir or os.path.join(ROOT, "pipeline_full")
        window = tuple(args.window) if args.window else (410, None)
        label = args.demo_label or (
            "REAL_DATA/DEVELOPMENT_EXPLORATORY — Binance USDⓈ-M public "
            f"klines, {len(symbols)} sembol")

    guard_seen_window(window, args.allow_seen_window)

    # repo'yu sys.path'e koy (argümana bağlı — import main içinde)
    sys.path.insert(0, repo)
    sys.dont_write_bytecode = True
    from canary_intelligence.pipeline import run_offline_pipeline

    t0 = time.time()
    # brain_replay.strategy_code_hash relative './<modül>.py' açar —
    # cwd repo olmalı (demo_run ile aynı kısıt)
    os.chdir(repo)
    print(f"repo: {repo}", flush=True)
    print(f"sembol: {len(symbols)} — veri yükleniyor...", flush=True)
    data = load_data(symbols, args.klines_dir)
    n_bars = sum(len(m) for m in data.values())
    mark = load_mark(symbols, args.mark_dir)
    n_mark_bars = sum(len(m) for m in mark.values())
    mark_cov = (len(mark) / len(data) if data else 0.0)
    print(f"yüklendi: {len(data)} sembol, {n_bars} bar; "
          f"mark: {len(mark)} sembol, {n_mark_bars} bar "
          f"(sembol kapsamı %{mark_cov*100:.1f}) — "
          f"{time.time()-t0:.1f}s", flush=True)

    trial = (int(window[0]), window[1])
    kw = {}
    if variants:
        kw["variants"] = tuple(variants)
    print(f"trial_window={trial} variants={variants or 'varsayılan(4)'} "
          f"— pipeline başlıyor...", flush=True)
    res = run_offline_pipeline(
        data, repo_dir=repo, work_dir=work,
        protocol=protocol, protocol_hash=protocol_hash,
        trial_window=trial, mark_data=mark or None,
        demo_label=label, **kw)

    print(f"\n=== SONUÇ (status={res['status']}) ===")
    print(f"artefakt: {res['artifact_path']}")
    print(f"sha256: {res['artifact_sha256'][:16]}...")
    for t in res.get("trials", []):
        print(f"  {t['variant_id']}: n_trades={t['n_trades']} "
              f"lcb_net={t['lcb_net']} status={t['status']}")
    if res.get("romano_wolf"):
        print(f"romano_wolf reject: {res['romano_wolf']['reject']}")
    if res.get("pbo"):
        print(f"pbo: {res['pbo']}")
    if res.get("dsr"):
        print(f"dsr: {res['dsr']}")
    if res.get("ruin"):
        print(f"ruin: {res['ruin']}")
    notes = res.get("artifact", {}).get("notes", {})
    print(f"n_trials_eff: {notes.get('n_trials_eff')}")
    print(f"mark_data: {notes.get('mark_data')}")
    print(f"süre: {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
